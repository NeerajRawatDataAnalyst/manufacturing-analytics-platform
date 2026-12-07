-- Control table + procedure for adf/pipeline/pl_mes_incremental_copy.json (Azure SQL Database, T-SQL).
CREATE SCHEMA etl;
GO
CREATE TABLE etl.watermark (
    plant_id          varchar(10)   NOT NULL,
    source_system     varchar(20)   NOT NULL,   -- MES | CMMS | ERP
    source_schema     sysname       NOT NULL,
    source_table      sysname       NOT NULL,
    target_entity     varchar(100)  NOT NULL,   -- landing folder, e.g. production_shift
    watermark_column  sysname       NOT NULL,   -- e.g. last_modified_utc (must be indexed at source)
    watermark_value   varchar(30)   NOT NULL DEFAULT '1900-01-01 00:00:00.000',
    is_enabled        bit           NOT NULL DEFAULT 1,
    last_rows_copied  bigint        NULL,
    last_run_id       varchar(64)   NULL,
    last_success_utc  datetime2(3)  NULL,
    CONSTRAINT pk_watermark PRIMARY KEY (plant_id, source_table)
);
GO
CREATE OR ALTER PROCEDURE etl.usp_update_watermark
    @plant_id varchar(10), @source_table sysname, @new_watermark varchar(30), @rows_copied bigint, @run_id varchar(64)
AS
BEGIN
    SET NOCOUNT ON;
    -- Never move the watermark backwards and never to NULL (empty source table).
    UPDATE etl.watermark
       SET watermark_value  = CASE WHEN @new_watermark IS NOT NULL AND @new_watermark > watermark_value
                                   THEN @new_watermark ELSE watermark_value END,
           last_rows_copied = @rows_copied,
           last_run_id      = @run_id,
           last_success_utc = SYSUTCDATETIME()
     WHERE plant_id = @plant_id AND source_table = @source_table;
END;
GO
-- Example registrations (Plant 1)
INSERT INTO etl.watermark (plant_id, source_system, source_schema, source_table, target_entity, watermark_column) VALUES
 ('P1', 'MES',  'prod',  'ShiftProduction', 'production_shift',       'last_modified_utc'),
 ('P1', 'MES',  'prod',  'DowntimeEvent',   'downtime_event',         'last_modified_utc'),
 ('P1', 'CMMS', 'maint', 'WorkOrder',       'maintenance_work_order', 'changed_utc'),
 ('P1', 'ERP',  'inv',   'StockSnapshot',   'inventory_snapshot',     'snapshot_utc');
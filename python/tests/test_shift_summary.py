"""Grounding guardrail for the optional NL shift-summary module."""
import shift_summary as ss


def test_template_summary_is_grounded(small_dataset):
    facts = ss.build_shift_facts(small_dataset, "P1", "2025-01-14", "A")
    text = ss.template_summary(facts)
    assert ss.numbers_grounded(text, facts)
    assert facts["plant_id"] in text


def test_hallucinated_number_is_rejected(small_dataset):
    facts = ss.build_shift_facts(small_dataset, "P1", "2025-01-14", "A")
    bad = ss.template_summary(facts) + " Downtime cost was 48213 USD."
    assert not ss.numbers_grounded(bad, facts)


def test_prompt_contains_only_fact_pack(small_dataset):
    facts = ss.build_shift_facts(small_dataset, "P2", "2025-01-15", "B")
    msgs = ss.build_prompt(facts)
    assert msgs[0]["role"] == "system" and "ONLY numbers" in msgs[0]["content"]
    assert str(facts["good_units"]) in msgs[1]["content"]

"""Verifier coverage table: properties the comparison with the reference package relies on."""

from __future__ import annotations

from knotrail.eval.coverage import markdown, run


def test_coverage_table_properties() -> None:
    res = run((0,))
    v = res["variants"]
    assert res["clean"]["reject"] == 0.0
    assert res["clean"]["any_flag"] < 0.08
    for name in (
        "scale",
        "unit_label",
        "period_shift",
        "sign",
        "plausible_deviation",
        "similar_label",
        "sibling_shift",
        "stale_restatement",
        "persistent_silent",
    ):
        assert v[name]["reject"] == 1.0, name
    # the re-read only helps when the fault does not recur
    assert v["similar_label_every_read"]["rule_fires"]["R1"] == 0.0
    assert v["sibling_shift_every_read"]["rule_fires"]["R1"] == 0.0
    # documented blind spots: totals intact (sibling shift) or recomputed (identity-preserving)
    assert v["sibling_shift_every_read"]["harmful_missed_by_any_flag"] > 0.5
    assert v["persistent_silent_identity_preserving"]["harmful_missed_by_any_flag"] > 0.8
    assert "| scale |" in markdown(res)

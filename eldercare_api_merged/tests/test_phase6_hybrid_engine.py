"""Phase 6 AI hybrid engine preservation & R-02 boundary-gap verification tests.

No clinical thresholds are modified. No live OpenAI calls are executed.
"""

from pathlib import Path
import yaml

from engine.hybrid_analysis.rule_engine import classify


RULES_PATH = Path(__file__).resolve().parents[1] / "engine" / "hybrid_analysis" / "rules" / "cholesterol.yaml"


def _row(value: float, sex: str) -> dict:
    return {
        "parameter": "ldl_hdl_ratio",
        "value": value,
        "unit": "Ratio",
        "sex": sex,
        "age_at_collection": 60,
        "specimen": "serum",
        "fasting_status": None,
        "errors": [],
        "eligible": True,
        "reference_ranges": [],
        "source": {},
    }


def test_r02_ldl_hdl_ratio_boundary_gaps_fail_closed_for_review():
    """Verify exact current behavior for R-02: gap values NEVER return a reassuring label."""
    config = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    spec = config["parameters"]["ldl_hdl_ratio"]

    # Male gap values: [2.28, 2.29), (4.90, 4.91), (7.12, 7.13]
    for gap_val in (2.28, 2.285, 4.905, 7.125, 7.13):
        out = classify(_row(gap_val, "male"), spec, config["rule_version"], poc=True)
        assert out["classification"] is None
        assert out["classification_status"] == "classification_requires_review"
        assert out["requires_attention"] is None

    # Male classified values around gaps
    assert classify(_row(2.27, "male"), spec, config["rule_version"], poc=True)["classification"] == "Below Average Risk"
    assert classify(_row(2.29, "male"), spec, config["rule_version"], poc=True)["classification"] == "Average Risk"
    assert classify(_row(4.90, "male"), spec, config["rule_version"], poc=True)["classification"] == "Average Risk"
    assert classify(_row(4.91, "male"), spec, config["rule_version"], poc=True)["classification"] == "Moderate Risk"
    assert classify(_row(7.12, "male"), spec, config["rule_version"], poc=True)["classification"] == "Moderate Risk"
    assert classify(_row(7.14, "male"), spec, config["rule_version"], poc=True)["classification"] == "High Risk"

    # Female gap values: [2.34, 2.35), (4.12, 4.13), (5.56, 5.57]
    for gap_val in (2.34, 2.345, 4.125, 5.565, 5.57):
        out = classify(_row(gap_val, "female"), spec, config["rule_version"], poc=True)
        assert out["classification"] is None
        assert out["classification_status"] == "classification_requires_review"
        assert out["requires_attention"] is None

    # Female classified values around gaps
    assert classify(_row(2.33, "female"), spec, config["rule_version"], poc=True)["classification"] == "Below Average Risk"
    assert classify(_row(2.35, "female"), spec, config["rule_version"], poc=True)["classification"] == "Average Risk"
    assert classify(_row(4.12, "female"), spec, config["rule_version"], poc=True)["classification"] == "Average Risk"
    assert classify(_row(4.13, "female"), spec, config["rule_version"], poc=True)["classification"] == "Moderate Risk"
    assert classify(_row(5.56, "female"), spec, config["rule_version"], poc=True)["classification"] == "Moderate Risk"
    assert classify(_row(5.58, "female"), spec, config["rule_version"], poc=True)["classification"] == "High Risk"


def test_cholesterol_yaml_retains_7_lipid_parameters_and_5_combined_rules():
    config = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    assert config["analysis_type"] == "lipid_profile"
    assert set(config["parameters"].keys()) == {
        "total_cholesterol",
        "ldl_cholesterol",
        "hdl_cholesterol",
        "triglycerides",
        "non_hdl_cholesterol",
        "total_cholesterol_hdl_ratio",
        "ldl_hdl_ratio",
    }
    assert len(config["combined_rules"]) == 5

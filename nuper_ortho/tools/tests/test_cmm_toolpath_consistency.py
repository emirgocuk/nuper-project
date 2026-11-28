import os
import pytest

from tools.extractor.cmm_toolpath_engine import (
    classify_measurement_instrument,
    plan_collision_free_cmm_program_from_step,
    solve_true_ph10_angle,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_solve_true_ph10_angle_never_emits_invalid_a0_b90():
    top_down = solve_true_ph10_angle((0.0, 0.0, -1.0))
    assert top_down["label"] == "A0B0"
    assert top_down["a_deg"] == 0.0
    assert top_down["b_deg"] == 0.0

    side_neg_x = solve_true_ph10_angle((-1.0, 0.0, 0.0))
    assert side_neg_x["a_deg"] == 90.0
    assert side_neg_x["label"] == "A90B0"

    side_pos_y = solve_true_ph10_angle((0.0, 1.0, 0.0))
    assert side_pos_y["a_deg"] == 90.0
    assert side_pos_y["label"] == "A90B-90"

    assert classify_measurement_instrument({"feature_type": "FILLET", "nominal": 0.5}) == "CALIPER_OR_GAUGE"
    assert classify_measurement_instrument({"feature_type": "PLANE", "faceA_center": [0, 0, 0], "faceB_center": [10, 0, 0]}) == "CMM_CONSTRUCTED_MID"


def test_tolun_aski_kancasi_real_step_matches_shop_methodology():
    stp = os.path.join(ROOT, "test_assets", "Tolun Askı Kancası", "10142688_tolun_si_aski_kancasi.stp")
    if not os.path.exists(stp):
        pytest.skip("Tolun STEP asset missing")

    res = plan_collision_free_cmm_program_from_step(stp)
    assert res["success"] is True
    assert res["setup_strategy"]["setup_type"] == "ROTATIONAL_DATUM_PLANE_CIRCLE"
    assert res["setup_strategy"]["alignment_mode"] == "PLANE_CIRCLE"
    assert abs(res["bbox_cmm"]["size"][2] - 60.325) < 0.25

    stages = [b["stage"] for b in res["alignment_blocks"]]
    assert stages == ["MANUAL", "DCC"]
    assert res["collision_count"] == 0
    assert res["total_touch_points"] >= 16
    assert all(ang != "A0B90" for ang in res["ph10_angles_used"])
    assert any(wp["sub_phase"] == "MOVE_CIRCULAR" for wp in res["waypoints"])


def test_aski_kulbu_real_step_rotational_setup_and_gauge_filter():
    stp = os.path.join(ROOT, "test_assets", "Askı Kulbu", "164849_aski_kancasi.stp")
    if not os.path.exists(stp):
        pytest.skip("Aski Kulbu STEP asset missing")

    res = plan_collision_free_cmm_program_from_step(stp)
    assert res["success"] is True
    assert res["setup_strategy"]["setup_type"] == "ROTATIONAL_DATUM_PLANE_CIRCLE"
    assert res["collision_count"] == 0
    assert len(res["manual_gauge_features"]) >= 1
    assert all(ang != "A0B90" for ang in res["ph10_angles_used"])


def test_dacp_007_real_step_prismatic_321_setup():
    stp = os.path.join(ROOT, "test_assets", "BENCH_LAB", "specimens", "02_ELECTRONICS_HEATSINKS_BENCH_007", "model.stp")
    if not os.path.exists(stp):
        pytest.skip("DACP BENCH_007 STEP asset missing")

    res = plan_collision_free_cmm_program_from_step(stp)
    assert res["success"] is True
    assert res["setup_strategy"]["setup_type"] == "PRISMATIC_3_2_1"
    assert res["setup_strategy"]["alignment_mode"] == "3_2_1"
    assert res["collision_count"] == 0
    assert all(ang != "A0B90" for ang in res["ph10_angles_used"])

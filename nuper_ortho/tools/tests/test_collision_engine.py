import os
import sys
import math
import pytest
import trimesh

current_dir = os.path.dirname(os.path.abspath(__file__))
tools_dir = os.path.dirname(current_dir)
root_dir = os.path.dirname(tools_dir)
for p in (tools_dir, root_dir):
    if p not in sys.path:
        sys.path.insert(0, p)

from tools.extractor.collision_engine import (
    CmmCollisionEngine,
    ProbeAssemblySpec,
    build_trimesh_from_step,
    compute_raycast_standoff_supports,
    get_collision_backend_info,
    plan_rrt_star_path,
)
from tools.inspection_planner import compute_verified_standoffs, generate_cmm_waypoints


def test_collision_backend_available():
    info = get_collision_backend_info()
    assert info["trimesh"] is True
    assert info["python_fcl"] is True


def test_trimesh_raycast_standoffs_avoid_center_void_and_holes():
    # Build a 120x10x80 hollow rectangular frame (void in |x| < 35, |z| < 20)
    top_bar = trimesh.creation.box(extents=[120.0, 10.0, 20.0])
    top_bar.apply_translation([0.0, 25.0, 30.0])
    bot_bar = trimesh.creation.box(extents=[120.0, 10.0, 20.0])
    bot_bar.apply_translation([0.0, 25.0, -30.0])
    left_bar = trimesh.creation.box(extents=[25.0, 10.0, 40.0])
    left_bar.apply_translation([-47.5, 25.0, 0.0])
    right_bar = trimesh.creation.box(extents=[25.0, 10.0, 40.0])
    right_bar.apply_translation([47.5, 25.0, 0.0])
    hollow_plate = trimesh.util.concatenate([top_bar, bot_bar, left_bar, right_bar])

    holes = [
        {"center": [45.0, 25.0, 25.0], "normal": [0.0, 1.0, 0.0], "radius": 4.0},
    ]

    supports = compute_raycast_standoff_supports(
        hollow_plate,
        standoff_height=20.0,
        holes=holes,
        up_axis=1,
    )
    assert len(supports) >= 3
    for sup in supports:
        assert sup["verified_solid"] is True
        in_void = abs(sup["x"]) < 35.0 - sup["radius"] and abs(sup["z"]) < 20.0 - sup["radius"]
        assert not in_void, f"Destek ayağı merkez boşluğa düştü: {sup}"
        assert math.hypot(sup["x"] - 45.0, sup["z"] - 25.0) >= 4.0 + sup["radius"] + 1.0


def test_raycast_standoffs_on_real_step_part():
    step_path = os.path.join(root_dir, "test_assets", "Askı Kulbu", "164849_aski_kancasi.stp")
    if not os.path.exists(step_path):
        pytest.skip("Gerçek STEP test dosyası yok")

    mesh = build_trimesh_from_step(step_path)
    supports = compute_raycast_standoff_supports(mesh, standoff_height=20.0, up_axis=1)
    assert len(supports) >= 3
    assert all(s["verified_solid"] is True for s in supports)

    via_planner = compute_verified_standoffs(step_path=step_path, standoff_height=20.0, up_axis=1)
    assert len(via_planner) >= 3


def test_fcl_3part_probe_collision_and_min_distance():
    workpiece = trimesh.creation.box(extents=[40.0, 40.0, 10.0])
    workpiece.apply_translation([0.0, 0.0, 5.0])
    fixtures = [
        {"name": "CLAMP_WALL", "min": [18.0, -15.0, 0.0], "max": [28.0, 15.0, 70.0]},
    ]
    probe = ProbeAssemblySpec(tip_radius=1.0, stem_radius=0.6, stem_length=25.0, head_radius=12.5, head_length=60.0)
    engine = CmmCollisionEngine(part_mesh=workpiece, fixture_obstacles=fixtures, probe=probe)

    clear_res = engine.check_probe_collision([0.0, 0.0, 40.0], ph10_angle="A0B0", safety_margin=0.5)
    assert clear_res["collides"] is False
    assert clear_res["min_distance_mm"] > 5.0

    tip_hit = engine.check_probe_collision([0.0, 0.0, 9.5], ph10_angle="A0B0", safety_margin=0.5)
    assert tip_hit["collides"] is True
    assert tip_hit["colliding_part"] == "tip"
    assert tip_hit["obstacle"] == "WORKPIECE"

    head_hit = engine.check_probe_collision([10.0, 0.0, 20.0], ph10_angle="A0B0", safety_margin=0.5)
    assert head_hit["collides"] is True
    assert head_hit["colliding_part"] == "head"
    assert head_hit["obstacle"] == "CLAMP_WALL"


def test_fcl_ccd_catches_thin_wall_tunneling():
    fixtures = [
        {"name": "THIN_CLAMP", "min": [-2.0, -25.0, 0.0], "max": [2.0, 25.0, 80.0]},
    ]
    engine = CmmCollisionEngine(fixture_obstacles=fixtures)

    p_left = [-25.0, 0.0, 30.0]
    p_right = [25.0, 0.0, 30.0]
    assert engine.check_probe_collision(p_left, safety_margin=0.5)["collides"] is False
    assert engine.check_probe_collision(p_right, safety_margin=0.5)["collides"] is False

    ccd_res = engine.check_segment_ccd(p_left, p_right, safety_margin=0.5)
    assert ccd_res["collides"] is True
    assert ccd_res["obstacle"] == "THIN_CLAMP"


def test_rrt_star_detours_around_tall_fixture_wall():
    fixtures = [
        {"name": "TALL_WALL", "min": [-3.0, -30.0, 0.0], "max": [3.0, 30.0, 120.0]},
    ]
    engine = CmmCollisionEngine(fixture_obstacles=fixtures)
    start = [-30.0, 0.0, 45.0]
    goal = [30.0, 0.0, 45.0]

    res = plan_rrt_star_path(
        engine,
        start_pos=start,
        goal_pos=goal,
        bounds_min=[-70.0, -70.0, 20.0],
        bounds_max=[70.0, 70.0, 140.0],
        safety_margin=1.0,
        max_iterations=400,
    )
    assert res["success"] is True
    assert len(res["path"]) >= 3
    for a, b in zip(res["path"], res["path"][1:]):
        seg_ccd = engine.check_segment_ccd(a, b, safety_margin=1.0)
        assert seg_ccd["collides"] is False

    features = [
        {"feature_type": "PLANE", "center": [-30.0, 0.0, 10.0]},
        {"feature_type": "PLANE", "center": [30.0, 0.0, 10.0]},
    ]
    bbox = {"min": [-45.0, -25.0, 0.0], "max": [45.0, 25.0, 10.0]}
    waypoints = generate_cmm_waypoints(
        features,
        bbox,
        clearance_margin=25.0,
        fixture_obstacles=fixtures,
        safety_margin=1.0,
    )
    assert any(w["sub_phase"] == "RRT_AVOIDANCE" for w in waypoints)
    for idx in range(1, len(waypoints)):
        if waypoints[idx]["sub_phase"] in ("SAFE_TRAVERSE", "RETRACT_TO_SAFE", "RRT_AVOIDANCE"):
            seg_ccd = engine.check_segment_ccd(
                waypoints[idx - 1]["position"],
                waypoints[idx]["position"],
                ph10_angle=waypoints[idx].get("ph10_angle", "A0B0"),
                safety_margin=1.0,
            )
            assert seg_ccd["collides"] is False

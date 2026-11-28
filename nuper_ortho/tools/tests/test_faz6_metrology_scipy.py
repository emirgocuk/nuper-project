import math
import numpy as np

from tools.extractor.bipartite_matcher import match_dimensions_to_cad_hungarian
from tools.extractor.metrology_fitting import (
    compute_spc_capability,
    fit_cone_least_squares,
    fit_cylinder_least_squares,
    fit_plane_chebyshev_minimum_zone,
    fit_plane_least_squares,
    fit_sphere_least_squares,
    propagate_gum_uncertainty_model,
)


def _orthonormal_frame(axis: np.ndarray):
    w = axis / np.linalg.norm(axis)
    ref = np.array([1.0, 0.0, 0.0]) if abs(w[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(w, ref)
    u /= np.linalg.norm(u)
    v = np.cross(w, u)
    v /= np.linalg.norm(v)
    return u, v, w


def test_chebyshev_highs_lp_beats_lsq_on_warped_plane():
    pts = np.array(
        [
            [0.0, 0.0, 0.040],
            [100.0, 0.0, -0.020],
            [100.0, 100.0, 0.050],
            [0.0, 100.0, -0.030],
            [20.0, 30.0, 0.002],
            [50.0, 50.0, -0.001],
            [80.0, 40.0, 0.005],
            [35.0, 75.0, -0.004],
        ],
        dtype=np.float64,
    )
    lsq = fit_plane_least_squares(pts)
    mz = fit_plane_chebyshev_minimum_zone(pts)

    assert mz["success"] is True
    assert mz["solver"] == "scipy_highs_lp"
    assert mz["iso_14405_type"] == "MZ"
    assert mz["flatness"] < lsq["flatness"]


def test_ptb_tilted_cylinder_nonlinear_fit():
    true_axis = np.array([0.3, -0.4, 0.8660254], dtype=np.float64)
    true_axis /= np.linalg.norm(true_axis)
    true_center = np.array([10.0, -5.0, 20.0], dtype=np.float64)
    true_r = 15.0

    u, v, w = _orthonormal_frame(true_axis)
    pts = []
    for h in np.linspace(-15.0, 15.0, 6):
        for theta in np.linspace(0.0, 2.0 * math.pi, 12, endpoint=False):
            p = true_center + h * w + true_r * (math.cos(theta) * u + math.sin(theta) * v)
            pts.append(p)
    pts_arr = np.array(pts, dtype=np.float64)

    perturbed_axis = np.array([0.45, -0.25, 0.85], dtype=np.float64)
    res = fit_cylinder_least_squares(pts_arr, initial_axis=perturbed_axis)

    assert res["success"] is True
    assert res["solver"] == "scipy_least_squares"
    assert abs(res["radius"] - true_r) < 1e-5

    fit_axis = np.array(res["axis"], dtype=np.float64)
    cos_sim = abs(float(np.dot(fit_axis, true_axis)))
    assert cos_sim > 0.99999

    fit_center = np.array(res["center"], dtype=np.float64)
    delta = fit_center - true_center
    radial_offset = np.linalg.norm(delta - np.dot(delta, true_axis) * true_axis)
    assert radial_offset < 1e-5
    assert res["cylindricity"] < 1e-5


def test_ptb_sphere_and_cone_nonlinear_fit():
    true_sphere_c = np.array([-4.0, 12.0, 7.5], dtype=np.float64)
    true_sphere_r = 12.5
    sphere_pts = []
    for phi in np.linspace(0.2, math.pi - 0.2, 6):
        for theta in np.linspace(0.0, 2.0 * math.pi, 10, endpoint=False):
            sphere_pts.append(
                true_sphere_c
                + true_sphere_r
                * np.array([math.sin(phi) * math.cos(theta), math.sin(phi) * math.sin(theta), math.cos(phi)])
            )
    sp_res = fit_sphere_least_squares(np.array(sphere_pts))
    assert sp_res["success"] is True
    assert abs(sp_res["radius"] - true_sphere_r) < 1e-5
    assert np.linalg.norm(np.array(sp_res["center"]) - true_sphere_c) < 1e-5

    cone_axis = np.array([0.2, 0.1, 0.9746794], dtype=np.float64)
    cone_axis /= np.linalg.norm(cone_axis)
    cone_apex = np.array([2.0, 3.0, -5.0], dtype=np.float64)
    half_angle_deg = 30.0
    half_angle_rad = math.radians(half_angle_deg)
    u, v, w = _orthonormal_frame(cone_axis)

    cone_pts = []
    for t in np.linspace(10.0, 35.0, 5):
        r_t = t * math.tan(half_angle_rad)
        for theta in np.linspace(0.0, 2.0 * math.pi, 10, endpoint=False):
            cone_pts.append(cone_apex + t * w + r_t * (math.cos(theta) * u + math.sin(theta) * v))
    cone_res = fit_cone_least_squares(np.array(cone_pts))
    assert cone_res["success"] is True
    assert cone_res["feature_type"] == "CONE"
    assert abs(cone_res["half_angle_deg"] - half_angle_deg) < 1e-4
    assert np.linalg.norm(np.array(cone_res["apex"]) - cone_apex) < 1e-4
    assert cone_res["rms_error"] < 1e-5


def test_gum_uncertainty_propagation_and_spc():
    gum = propagate_gum_uncertainty_model(
        nominal_mm=100.0,
        mpe_a_mm=0.0015,
        mpe_b_ppm=3.0,
        probe_repeatability_mm=0.0005,
        temp_c=22.0,
        cte_ppm_per_c=11.5,
        temp_uncertainty_c=0.5,
    )
    assert gum["method"] == "ISO_GUM_UNCERTAINTIES"
    assert math.isclose(gum["thermal_compensation_mm"], 0.0023, rel_tol=1e-4)
    assert gum["expanded_uncertainty_u95"] > gum["combined_uncertainty_uc"] > 0.0

    capable_spc = compute_spc_capability([10.001, 9.999, 10.002, 9.998, 10.000, 10.001], nominal=10.0, upper_tol=0.02, lower_tol=-0.02)
    assert capable_spc["success"] is True
    assert capable_spc["cpk"] >= 1.33
    assert capable_spc["capable"] is True

    shifted_spc = compute_spc_capability([10.018, 10.019, 10.017, 10.021, 10.018], nominal=10.0, upper_tol=0.02, lower_tol=-0.02)
    assert shifted_spc["cpk"] < 1.0
    assert shifted_spc["capable"] is False


def test_hungarian_2d_3d_matching_beats_greedy():
    drawing_dims = [
        {"id": 1, "balloon": "#1", "type": "DIAMETER", "nominal": 10.00, "cylinder_polarity": "UNKNOWN"},
        {"id": 2, "balloon": "#2", "type": "DIAMETER", "nominal": 10.04, "cylinder_polarity": "INTERNAL_BORE"},
        {"id": 3, "balloon": "#3", "type": "DIAMETER", "nominal": 20.00, "cylinder_polarity": "EXTERNAL_BOSS"},
        {"id": 4, "balloon": "#4", "type": "LINEAR", "nominal": 99.0},
    ]
    cad_feats = [
        {"id": "feat_A", "feature_type": "INTERNAL_CYLINDER", "nominal_dimension": 10.05, "cylinder_polarity": "INTERNAL_BORE"},
        {"id": "feat_B", "feature_type": "EXTERNAL_CYLINDER", "nominal_dimension": 10.30, "cylinder_polarity": "EXTERNAL_BOSS"},
        {"id": "feat_C", "feature_type": "EXTERNAL_CYLINDER", "nominal_dimension": 20.01, "cylinder_polarity": "EXTERNAL_BOSS"},
        {"id": "feat_D", "feature_type": "INTERNAL_CYLINDER", "nominal_dimension": 20.00, "cylinder_polarity": "INTERNAL_BORE"},
    ]

    res = match_dimensions_to_cad_hungarian(drawing_dims, cad_feats, max_cost=2.0, nominal_tol_mm=0.5)
    assert res["solver"] == "scipy_linear_sum_assignment"

    pair_map = {m["dimension_id"]: m["feature_id"] for m in res["matches"]}
    assert pair_map[1] == "feat_B"
    assert pair_map[2] == "feat_A"
    assert pair_map[3] == "feat_C"
    assert 4 in res["unmatched_dimension_ids"]
    assert "feat_D" in res["unmatched_feature_ids"]

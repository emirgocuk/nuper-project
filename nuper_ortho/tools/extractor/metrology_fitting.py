import math
from typing import Any, Dict, Optional, Sequence, Tuple
import numpy as np


def _orthonormal_basis_from_axis(axis: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return an orthonormal triad (u, v, w) where w aligns with the given axis."""
    w = np.asarray(axis, dtype=np.float64)
    norm_w = float(np.linalg.norm(w))
    if norm_w < 1e-12:
        w = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        w = w / norm_w
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(w[0]) < 0.9 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u = np.cross(w, ref)
    u = u / float(np.linalg.norm(u))
    v = np.cross(w, u)
    v = v / float(np.linalg.norm(v))
    return u, v, w


def fit_plane_least_squares(points: np.ndarray) -> Dict[str, Any]:
    """Fit a best-fit least-squares Gaussian plane (ISO 14405 GG) via SVD."""
    if len(points) < 3:
        return {"success": False, "error": "Düzlem uydurma için en az 3 nokta gereklidir."}

    pts = np.asarray(points, dtype=np.float64)
    centroid = np.mean(pts, axis=0)
    shifted = pts - centroid

    _, _, vh = np.linalg.svd(shifted)
    normal = vh[2, :]
    norm_len = np.linalg.norm(normal)
    if norm_len < 1e-12:
        return {"success": False, "error": "Dejenere nokta bulutu (noktalar doğrusal)."}
    normal = normal / norm_len

    distances = np.dot(shifted, normal)
    flatness = float(np.max(distances) - np.min(distances))
    rms_error = float(np.sqrt(np.mean(distances ** 2)))

    return {
        "success": True,
        "feature_type": "PLANE",
        "centroid": [round(float(v), 8) for v in centroid],
        "normal": [round(float(v), 8) for v in normal],
        "d_offset": round(float(np.dot(normal, centroid)), 8),
        "flatness": round(flatness, 8),
        "rms_error": round(rms_error, 8),
        "points_count": len(pts),
        "iso_14405_type": "GG",
    }


def fit_plane_chebyshev_minimum_zone(points: np.ndarray) -> Dict[str, Any]:
    """Fit an ISO 14405 Minimum-Zone (Chebyshev) plane using SciPy HiGHS LP."""
    lsq = fit_plane_least_squares(points)
    if not lsq["success"]:
        return lsq

    from scipy.optimize import linprog

    pts = np.asarray(points, dtype=np.float64)
    centroid = np.array(lsq["centroid"], dtype=np.float64)
    shifted = pts - centroid
    best_normal = np.array(lsq["normal"], dtype=np.float64)
    min_flatness = float(np.max(shifted @ best_normal) - np.min(shifted @ best_normal))
    n_pts = len(pts)

    for _ in range(4):
        u_axis, v_axis, w_axis = _orthonormal_basis_from_axis(best_normal)
        u_coords = shifted @ u_axis
        v_coords = shifted @ v_axis
        w_coords = shifted @ w_axis

        a_upper = np.column_stack([u_coords, v_coords, np.ones(n_pts), -np.ones(n_pts)])
        a_lower = np.column_stack([-u_coords, -v_coords, -np.ones(n_pts), -np.ones(n_pts)])
        a_ub = np.vstack([a_upper, a_lower])
        b_ub = np.concatenate([w_coords, -w_coords])

        res = linprog(
            c=[0.0, 0.0, 0.0, 1.0],
            A_ub=a_ub,
            b_ub=b_ub,
            bounds=[(None, None), (None, None), (None, None), (0.0, None)],
            method="highs",
        )
        if not res.success:
            break

        a_slope, b_slope, _, _ = res.x
        cand_normal = w_axis - a_slope * u_axis - b_slope * v_axis
        cand_norm_len = float(np.linalg.norm(cand_normal))
        if cand_norm_len < 1e-12:
            break
        cand_normal = cand_normal / cand_norm_len
        if float(np.dot(cand_normal, w_axis)) < 0.0:
            cand_normal = -cand_normal

        cand_dists = shifted @ cand_normal
        cand_flatness = float(np.max(cand_dists) - np.min(cand_dists))
        if cand_flatness < min_flatness:
            min_flatness = cand_flatness
            best_normal = cand_normal

        if abs(a_slope) + abs(b_slope) < 1e-11:
            break

    return {
        "success": True,
        "feature_type": "PLANE",
        "centroid": [round(float(v), 8) for v in centroid],
        "normal": [round(float(v), 8) for v in best_normal],
        "d_offset": round(float(np.dot(best_normal, centroid)), 8),
        "flatness": round(min_flatness, 8),
        "points_count": len(pts),
        "iso_14405_type": "MZ",
        "solver": "scipy_highs_lp",
    }


def _kasa_circle_initial(x: np.ndarray, y: np.ndarray) -> Optional[Tuple[float, float, float]]:
    a_mat = np.column_stack([x, y, np.ones_like(x)])
    b_vec = -(x**2 + y**2)
    try:
        sol, _, _, _ = np.linalg.lstsq(a_mat, b_vec, rcond=None)
    except np.linalg.LinAlgError:
        return None
    a, b, c = sol
    cx = float(-a / 2.0)
    cy = float(-b / 2.0)
    rad_sq = cx**2 + cy**2 - float(c)
    if rad_sq <= 0.0:
        return None
    return cx, cy, float(math.sqrt(rad_sq))


def fit_circle_least_squares_2d(points_2d: np.ndarray) -> Dict[str, Any]:
    """Fit a geometric least-squares 2D circle refined with SciPy Levenberg-Marquardt."""
    if len(points_2d) < 3:
        return {"success": False, "error": "Daire uydurma için en az 3 nokta gereklidir."}

    from scipy.optimize import least_squares

    pts = np.asarray(points_2d, dtype=np.float64)
    x = pts[:, 0]
    y = pts[:, 1]

    init = _kasa_circle_initial(x, y)
    if init is None:
        return {"success": False, "error": "Hesaplanan yarıçap negatif veya tanımsız."}

    cx0, cy0, r0 = init
    opt = least_squares(
        lambda params: np.hypot(x - params[0], y - params[1]) - abs(params[2]),
        x0=np.array([cx0, cy0, r0], dtype=np.float64),
        method="lm",
        ftol=1e-12,
        xtol=1e-12,
        gtol=1e-12,
    )
    cx = float(opt.x[0])
    cy = float(opt.x[1])
    radius = abs(float(opt.x[2]))

    dists = np.hypot(x - cx, y - cy)
    devs = dists - radius
    circularity = float(np.max(dists) - np.min(dists))
    rms = float(np.sqrt(np.mean(devs ** 2)))

    return {
        "success": True,
        "feature_type": "CIRCLE",
        "center_2d": [round(cx, 8), round(cy, 8)],
        "radius": round(radius, 8),
        "diameter": round(radius * 2.0, 8),
        "circularity": round(circularity, 8),
        "rms_error": round(rms, 8),
        "points_count": len(pts),
        "iso_14405_type": "GG",
    }


def _optimize_circle_center_2d(points_2d: np.ndarray, objective_fn: Any) -> Optional[np.ndarray]:
    from scipy.optimize import minimize

    lsq = fit_circle_least_squares_2d(points_2d)
    if not lsq["success"]:
        return None
    pts = np.asarray(points_2d, dtype=np.float64)
    x0 = np.array(lsq["center_2d"], dtype=np.float64)
    res = minimize(
        lambda c: float(objective_fn(np.linalg.norm(pts - c, axis=1))),
        x0=x0,
        method="Nelder-Mead",
        options={"xatol": 1e-10, "fatol": 1e-12, "maxiter": 1000},
    )
    return np.asarray(res.x, dtype=np.float64)


def fit_circle_chebyshev_minimum_zone_2d(points_2d: np.ndarray) -> Dict[str, Any]:
    """Fit a Minimum-Zone (ISO 14405 MZ) 2D circle via SciPy optimization."""
    pts = np.asarray(points_2d, dtype=np.float64)
    best_c = _optimize_circle_center_2d(pts, lambda d: np.max(d) - np.min(d))
    if best_c is None:
        return fit_circle_least_squares_2d(pts)

    final_dists = np.linalg.norm(pts - best_c, axis=1)
    r_min = float(np.min(final_dists))
    r_max = float(np.max(final_dists))
    r_mid = (r_min + r_max) / 2.0

    return {
        "success": True,
        "feature_type": "CIRCLE",
        "center_2d": [round(float(best_c[0]), 8), round(float(best_c[1]), 8)],
        "radius": round(r_mid, 8),
        "diameter": round(r_mid * 2.0, 8),
        "circularity": round(r_max - r_min, 8),
        "points_count": len(pts),
        "iso_14405_type": "MZ",
    }


def fit_circle_maximum_inscribed_2d(points_2d: np.ndarray) -> Dict[str, Any]:
    """Fit a Maximum-Inscribed (ISO 14405 MI) 2D circle via SciPy optimization."""
    pts = np.asarray(points_2d, dtype=np.float64)
    best_c = _optimize_circle_center_2d(pts, lambda d: -np.min(d))
    if best_c is None:
        return fit_circle_least_squares_2d(pts)

    max_inscribed_r = float(np.min(np.linalg.norm(pts - best_c, axis=1)))
    return {
        "success": True,
        "feature_type": "CIRCLE",
        "center_2d": [round(float(best_c[0]), 8), round(float(best_c[1]), 8)],
        "radius": round(max_inscribed_r, 8),
        "diameter": round(max_inscribed_r * 2.0, 8),
        "points_count": len(pts),
        "iso_14405_type": "MI",
    }


def fit_circle_minimum_circumscribed_2d(points_2d: np.ndarray) -> Dict[str, Any]:
    """Fit a Minimum-Circumscribed (ISO 14405 MC) 2D circle via SciPy optimization."""
    pts = np.asarray(points_2d, dtype=np.float64)
    best_c = _optimize_circle_center_2d(pts, lambda d: np.max(d))
    if best_c is None:
        return fit_circle_least_squares_2d(pts)

    min_circum_r = float(np.max(np.linalg.norm(pts - best_c, axis=1)))
    return {
        "success": True,
        "feature_type": "CIRCLE",
        "center_2d": [round(float(best_c[0]), 8), round(float(best_c[1]), 8)],
        "radius": round(min_circum_r, 8),
        "diameter": round(min_circum_r * 2.0, 8),
        "points_count": len(pts),
        "iso_14405_type": "MC",
    }


def fit_cylinder_least_squares(
    points: np.ndarray,
    initial_axis: Optional[np.ndarray] = None,
    max_iter: int = 50,
) -> Dict[str, Any]:
    """Fit a 5-DOF nonlinear geometric least-squares 3D cylinder via SciPy TRF."""
    if len(points) < 5:
        return {"success": False, "error": "Silindir uydurma için en az 5 uzaysal nokta gereklidir."}

    from scipy.optimize import least_squares

    pts = np.asarray(points, dtype=np.float64)
    centroid0 = np.mean(pts, axis=0)
    shifted = pts - centroid0

    if initial_axis is not None:
        axis0 = np.asarray(initial_axis, dtype=np.float64)
    else:
        _, _, vh = np.linalg.svd(shifted)
        axis0 = vh[0, :]

    u0, v0, w0 = _orthonormal_basis_from_axis(axis0)
    pts_2d = np.column_stack([shifted @ u0, shifted @ v0])
    circ0 = fit_circle_least_squares_2d(pts_2d)
    if circ0["success"]:
        cu0, cv0 = circ0["center_2d"]
        r0 = float(circ0["radius"])
    else:
        cu0, cv0 = 0.0, 0.0
        r0 = max(1e-3, float(np.mean(np.linalg.norm(pts_2d, axis=1))))

    def _cylinder_residuals(params: np.ndarray) -> np.ndarray:
        alpha, beta, cu, cv, radius = params
        ax = w0 + alpha * u0 + beta * v0
        ax = ax / (float(np.linalg.norm(ax)) + 1e-12)
        ctr = centroid0 + cu * u0 + cv * v0
        diff = pts - ctr
        proj = (diff @ ax)[:, np.newaxis] * ax
        radial = np.linalg.norm(diff - proj, axis=1)
        return radial - abs(radius)

    opt = least_squares(
        _cylinder_residuals,
        x0=np.array([0.0, 0.0, cu0, cv0, r0], dtype=np.float64),
        method="trf",
        ftol=1e-12,
        xtol=1e-12,
        gtol=1e-12,
        max_nfev=max(200, max_iter * 10),
    )

    alpha, beta, cu, cv, r_fit = opt.x
    axis = w0 + alpha * u0 + beta * v0
    axis = axis / float(np.linalg.norm(axis))
    if float(np.dot(axis, w0)) < 0.0:
        axis = -axis

    center_3d = centroid0 + cu * u0 + cv * v0
    # Re-center along the fitted cylinder axis so the anchor lies at the mid-plane of the sample.
    mean_axial = float(np.mean((pts - center_3d) @ axis))
    center_3d = center_3d + mean_axial * axis
    radius = abs(float(r_fit))

    diff = pts - center_3d
    proj = (diff @ axis)[:, np.newaxis] * axis
    radial_dists = np.linalg.norm(diff - proj, axis=1)
    cylindricity = float(np.max(radial_dists) - np.min(radial_dists))
    rms_error = float(np.sqrt(np.mean((radial_dists - radius) ** 2)))

    return {
        "success": True,
        "feature_type": "CYLINDER",
        "center": [round(float(v), 8) for v in center_3d],
        "axis": [round(float(v), 8) for v in axis],
        "radius": round(float(radius), 8),
        "diameter": round(float(radius * 2.0), 8),
        "cylindricity": round(cylindricity, 8),
        "rms_error": round(rms_error, 8),
        "points_count": len(pts),
        "iso_14405_type": "GG",
        "solver": "scipy_least_squares",
    }


def fit_sphere_least_squares(points: np.ndarray) -> Dict[str, Any]:
    """Fit a geometric least-squares 3D sphere via SciPy Levenberg-Marquardt."""
    if len(points) < 4:
        return {"success": False, "error": "Küre uydurma için en az 4 nokta gereklidir."}

    from scipy.optimize import least_squares

    pts = np.asarray(points, dtype=np.float64)
    x = pts[:, 0]
    y = pts[:, 1]
    z = pts[:, 2]

    a_mat = np.column_stack([x, y, z, np.ones_like(x)])
    b_vec = -(x**2 + y**2 + z**2)

    try:
        sol, _, _, _ = np.linalg.lstsq(a_mat, b_vec, rcond=None)
    except np.linalg.LinAlgError as e:
        return {"success": False, "error": f"Küre denklemi çözülemedi: {e}"}

    a, b, c, d = sol
    cx0 = float(-a / 2.0)
    cy0 = float(-b / 2.0)
    cz0 = float(-c / 2.0)
    rad_sq = cx0**2 + cy0**2 + cz0**2 - float(d)
    if rad_sq <= 0:
        return {"success": False, "error": "Hesaplanan küre yarıçapı negatif."}
    r0 = float(math.sqrt(rad_sq))

    opt = least_squares(
        lambda params: np.linalg.norm(pts - params[:3], axis=1) - abs(params[3]),
        x0=np.array([cx0, cy0, cz0, r0], dtype=np.float64),
        method="lm",
        ftol=1e-12,
        xtol=1e-12,
        gtol=1e-12,
    )
    cx, cy, cz = (float(opt.x[0]), float(opt.x[1]), float(opt.x[2]))
    radius = abs(float(opt.x[3]))

    dists = np.linalg.norm(pts - np.array([cx, cy, cz]), axis=1)
    sphericity = float(np.max(dists) - np.min(dists))
    rms = float(np.sqrt(np.mean((dists - radius) ** 2)))

    return {
        "success": True,
        "feature_type": "SPHERE",
        "center": [round(cx, 8), round(cy, 8), round(cz, 8)],
        "radius": round(radius, 8),
        "diameter": round(radius * 2.0, 8),
        "sphericity": round(sphericity, 8),
        "rms_error": round(rms, 8),
        "points_count": len(pts),
    }


def fit_cone_least_squares(
    points: np.ndarray,
    initial_axis: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Fit a 6-DOF geometric least-squares 3D cone via SciPy TRF."""
    if len(points) < 6:
        return {"success": False, "error": "Koni uydurma için en az 6 uzaysal nokta gereklidir."}

    from scipy.optimize import least_squares

    pts = np.asarray(points, dtype=np.float64)
    centroid0 = np.mean(pts, axis=0)
    shifted = pts - centroid0

    if initial_axis is not None:
        candidate_axes = [np.asarray(initial_axis, dtype=np.float64)]
    else:
        _, _, vh = np.linalg.svd(shifted)
        candidate_axes = [vh[0, :], vh[1, :], vh[2, :]]

    best_opt = None
    best_u0 = best_v0 = best_w0 = None

    for raw_axis in candidate_axes:
        norm_a = float(np.linalg.norm(raw_axis))
        if norm_a < 1e-12:
            continue
        axis_init = raw_axis / norm_a
        t_init = shifted @ axis_init
        if np.std(t_init) < 1e-9:
            continue
        r_init = np.linalg.norm(shifted - t_init[:, np.newaxis] * axis_init, axis=1)

        slope = float(np.polyfit(t_init, r_init, 1)[0])
        if slope < 0.0:
            axis_init = -axis_init
            t_init = -t_init
            slope = -slope

        half_angle0 = float(np.clip(math.atan(max(abs(slope), 1e-3)), 1e-3, math.pi / 2.0 - 1e-3))
        r_mean = float(np.mean(r_init))
        t_apex0 = float(np.mean(t_init) - r_mean / max(math.tan(half_angle0), 1e-4))
        u0, v0, w0 = _orthonormal_basis_from_axis(axis_init)

        def _cone_residuals(params: np.ndarray, u=u0, v=v0, w=w0) -> np.ndarray:
            alpha, beta, cu, cv, t_apex, half_angle = params
            ax = w + alpha * u + beta * v
            ax = ax / (float(np.linalg.norm(ax)) + 1e-12)
            ref_pt = centroid0 + cu * u + cv * v + t_apex * ax
            diff = pts - ref_pt
            t_axial = diff @ ax
            radial = np.linalg.norm(diff - t_axial[:, np.newaxis] * ax, axis=1)
            return (radial - t_axial * math.tan(half_angle)) * math.cos(half_angle)

        opt = least_squares(
            _cone_residuals,
            x0=np.array([0.0, 0.0, 0.0, 0.0, t_apex0, half_angle0], dtype=np.float64),
            bounds=(
                [-np.inf, -np.inf, -np.inf, -np.inf, -np.inf, 1e-4],
                [np.inf, np.inf, np.inf, np.inf, np.inf, math.pi / 2.0 - 1e-4],
            ),
            method="trf",
            ftol=1e-12,
            xtol=1e-12,
            gtol=1e-12,
        )
        if best_opt is None or opt.cost < best_opt.cost:
            best_opt = opt
            best_u0, best_v0, best_w0 = u0, v0, w0

    if best_opt is None or best_w0 is None:
        return {"success": False, "error": "Koni noktaları eksen boyunca dağılmamış."}

    alpha, beta, cu, cv, t_apex, half_angle = best_opt.x
    axis = best_w0 + alpha * best_u0 + beta * best_v0
    axis = axis / float(np.linalg.norm(axis))
    apex = centroid0 + cu * best_u0 + cv * best_v0 + t_apex * axis

    ortho_errors = np.abs(best_opt.fun)
    conicity = float(np.max(ortho_errors) - np.min(ortho_errors))
    rms_error = float(np.sqrt(np.mean(ortho_errors ** 2)))

    return {
        "success": True,
        "feature_type": "CONE",
        "apex": [round(float(v), 8) for v in apex],
        "axis": [round(float(v), 8) for v in axis],
        "half_angle_deg": round(float(math.degrees(half_angle)), 8),
        "conicity": round(conicity, 8),
        "rms_error": round(rms_error, 8),
        "points_count": len(pts),
        "iso_14405_type": "GG",
        "solver": "scipy_least_squares",
    }


def evaluate_measurement_uncertainty(
    u_geo: float,
    u_probe: float,
    u_temp: float,
    u_rep: float,
    tolerance_band: float,
    measured_deviation: float,
) -> Dict[str, Any]:
    """Compute ISO 14253-1 conformance decision from quadrature uncertainty components."""
    u_c = math.sqrt(u_geo**2 + u_probe**2 + u_temp**2 + u_rep**2)
    u_95 = 2.0 * u_c
    tur = tolerance_band / (2.0 * u_95) if u_95 > 1e-12 else 999.0

    half_tol = tolerance_band / 2.0
    safe_limit = half_tol - u_95

    abs_dev = abs(measured_deviation)
    if abs_dev <= safe_limit:
        decision = "PASS"
    elif abs_dev <= half_tol + u_95:
        decision = "SUSPECT"
    else:
        decision = "FAIL"

    return {
        "combined_uncertainty_uc": round(u_c, 8),
        "expanded_uncertainty_u95": round(u_95, 8),
        "test_uncertainty_ratio_tur": round(tur, 2),
        "tur_acceptable": tur >= 4.0,
        "conformance_decision": decision,
        "safe_acceptance_limit": round(safe_limit, 8),
    }


def propagate_gum_uncertainty_model(
    nominal_mm: float,
    mpe_a_mm: float = 0.0015,
    mpe_b_ppm: float = 3.0,
    probe_repeatability_mm: float = 0.0005,
    temp_c: float = 20.0,
    cte_ppm_per_c: float = 11.5,
    temp_uncertainty_c: float = 0.5,
    ref_temp_c: float = 20.0,
    coverage_factor: float = 2.0,
) -> Dict[str, Any]:
    """Propagate ISO/GUM thermal, MPE, and probe uncertainties using uncertainties.ufloat."""
    from uncertainties import ufloat

    u_mpe = (abs(mpe_a_mm) + abs(nominal_mm) * abs(mpe_b_ppm) * 1e-6) / math.sqrt(3.0)
    temp_val = ufloat(temp_c, abs(temp_uncertainty_c) / math.sqrt(3.0))
    thermal_delta = float(nominal_mm) * (float(cte_ppm_per_c) * 1e-6) * (temp_val - float(ref_temp_c))
    measured_model = (
        ufloat(float(nominal_mm), u_mpe)
        + ufloat(0.0, abs(probe_repeatability_mm))
        + thermal_delta
    )
    u_c = float(measured_model.std_dev)
    u_exp = float(coverage_factor) * u_c

    return {
        "nominal_mm": round(float(nominal_mm), 6),
        "thermal_compensation_mm": round(float(thermal_delta.nominal_value), 8),
        "combined_uncertainty_uc": round(u_c, 8),
        "expanded_uncertainty_u95": round(u_exp, 8),
        "coverage_factor": float(coverage_factor),
        "method": "ISO_GUM_UNCERTAINTIES",
    }


def compute_spc_capability(
    measurements: Sequence[float],
    nominal: float,
    upper_tol: float,
    lower_tol: float,
) -> Dict[str, Any]:
    """Compute statistical process capability metrics (Cp, Cpk, yield) from sample measurements."""
    vals = np.asarray(list(measurements), dtype=np.float64)
    if len(vals) < 2:
        return {"success": False, "error": "SPC hesabı için en az 2 ölçüm gereklidir."}

    usl = float(nominal) + float(upper_tol)
    lsl = float(nominal) + float(lower_tol)
    if usl <= lsl:
        return {"success": False, "error": "Üst tolerans sınırı alt sınırdan büyük olmalıdır."}

    mean = float(np.mean(vals))
    std_dev = float(np.std(vals, ddof=1))
    if std_dev < 1e-12:
        cp = 999.0
        cpk = 999.0 if lsl <= mean <= usl else 0.0
    else:
        cp = (usl - lsl) / (6.0 * std_dev)
        cpk = min((usl - mean) / (3.0 * std_dev), (mean - lsl) / (3.0 * std_dev))

    out_of_spec = int(np.sum((vals < lsl - 1e-12) | (vals > usl + 1e-12)))
    yield_pct = 100.0 * (len(vals) - out_of_spec) / len(vals)

    return {
        "success": True,
        "sample_count": int(len(vals)),
        "mean": round(mean, 8),
        "std_dev": round(std_dev, 8),
        "usl": round(usl, 6),
        "lsl": round(lsl, 6),
        "cp": round(float(cp), 4),
        "cpk": round(float(cpk), 4),
        "out_of_spec_count": out_of_spec,
        "yield_pct": round(float(yield_pct), 2),
        "capable": bool(cpk >= 1.33 and out_of_spec == 0),
    }


def compensate_probe_radius(
    points: np.ndarray,
    approach_normals: np.ndarray,
    effective_tip_radius: float,
    polarity: str = "INTERNAL_BORE",
) -> np.ndarray:
    """Shift CMM probe center points along approach normals by effective tip radius."""
    pts = np.asarray(points, dtype=np.float64)
    norms = np.asarray(approach_normals, dtype=np.float64)
    if len(pts) == 0:
        return pts
    norm_lens = np.linalg.norm(norms, axis=1, keepdims=True)
    norm_lens = np.where(norm_lens < 1e-12, 1.0, norm_lens)
    unit_norms = norms / norm_lens
    return pts - effective_tip_radius * unit_norms


def compensate_cylinder_diameter(
    center_fit_diameter: float,
    effective_tip_radius: float,
    polarity: str = "INTERNAL_BORE",
) -> float:
    """Adjust probe-center cylinder diameter for bore vs external boss contact."""
    if polarity.upper() in ("INTERNAL_BORE", "INTERNAL_CYLINDER", "HOLE", "BORE"):
        return float(center_fit_diameter + 2.0 * effective_tip_radius)
    return float(max(0.0, center_fit_diameter - 2.0 * effective_tip_radius))

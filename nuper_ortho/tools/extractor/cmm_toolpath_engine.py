import math
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

from tools.extractor.brep_verifier import _load_step_shape_build123d
from tools.extractor.collision_engine import (
    CmmCollisionEngine,
    ProbeAssemblySpec,
    plan_rrt_star_path,
)
from tools.extractor.route_optimizer import optimize_cmm_feature_sequence


def _extract_step_geometry_and_mesh(step_path: str) -> Tuple[Dict[str, Any], Any]:
    """Single-pass build123d B-Rep + trimesh extraction without O(N^2) pairwise checks."""
    import trimesh
    from build123d import GeomType
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    shape = _load_step_shape_build123d(step_path)
    bb = shape.bounding_box()
    bmin = [float(bb.min.X), float(bb.min.Y), float(bb.min.Z)]
    bmax = [float(bb.max.X), float(bb.max.Y), float(bb.max.Z)]
    bbox = {
        "min": bmin,
        "max": bmax,
        "size": [max(0.0, bmax[i] - bmin[i]) for i in range(3)],
    }

    faces = list(shape.faces())
    planes: List[Dict[str, Any]] = []
    cylinders: List[Dict[str, Any]] = []
    toroids: List[Dict[str, Any]] = []

    for idx, f in enumerate(faces, 1):
        gt = f.geom_type
        area = float(f.area)
        if area < 1e-4:
            continue
        try:
            nrm_v = f.normal_at()
            nrm = (float(nrm_v.X), float(nrm_v.Y), float(nrm_v.Z))
        except Exception:
            nrm = (0.0, 0.0, 1.0)
        try:
            ctr_v = f.center()
            ctr = (float(ctr_v.X), float(ctr_v.Y), float(ctr_v.Z))
        except Exception:
            ctr = (0.0, 0.0, 0.0)

        if gt == GeomType.PLANE:
            planes.append(
                {
                    "id": str(idx),
                    "origin": ctr,
                    "axis": nrm,
                    "canon_axis": _normalize(nrm).tolist(),
                    "area": round(area, 4),
                }
            )
        elif gt == GeomType.CYLINDER:
            cyl = BRepAdaptor_Surface(f.wrapped).Cylinder()
            ax_d = cyl.Axis().Direction()
            ax = _normalize((float(ax_d.X()), float(ax_d.Y()), float(ax_d.Z())))
            loc_p = cyl.Location()
            loc = np.array([float(loc_p.X()), float(loc_p.Y()), float(loc_p.Z())], dtype=np.float64)
            radius = float(cyl.Radius())

            fbb = f.bounding_box()
            box_mid = np.array(
                [
                    0.5 * (float(fbb.min.X) + float(fbb.max.X)),
                    0.5 * (float(fbb.min.Y) + float(fbb.max.Y)),
                    0.5 * (float(fbb.min.Z) + float(fbb.max.Z)),
                ],
                dtype=np.float64,
            )
            axis_ctr = loc + float(np.dot(box_mid - loc, ax)) * ax
            radial_vec = np.array(ctr, dtype=np.float64) - (loc + float(np.dot(np.array(ctr) - loc, ax)) * ax)
            is_internal = float(np.dot(radial_vec, np.array(nrm, dtype=np.float64))) < 0.0
            span = max(
                1.0,
                abs(float(fbb.max.X - fbb.min.X) * ax[0])
                + abs(float(fbb.max.Y - fbb.min.Y) * ax[1])
                + abs(float(fbb.max.Z - fbb.min.Z) * ax[2]),
            )
            cylinders.append(
                {
                    "id": str(idx),
                    "radius": round(radius, 5),
                    "diameter": round(radius * 2.0, 5),
                    "center": [round(float(v), 5) for v in axis_ctr.tolist()],
                    "axis": [round(float(v), 6) for v in ax.tolist()],
                    "canon_axis": [round(float(v), 6) for v in ax.tolist()],
                    "is_internal": is_internal,
                    "depth": round(span, 4),
                    "is_blind": False,
                }
            )
        elif gt == GeomType.TORUS:
            tor = BRepAdaptor_Surface(f.wrapped).Torus()
            toroids.append({"id": str(idx), "minor_radius": float(tor.MinorRadius())})

    lin_defl = 1.1 if len(faces) <= 250 else 2.5
    raw_verts, raw_tris = shape.tessellate(lin_defl)
    verts_np = np.array([(float(v.X), float(v.Y), float(v.Z)) for v in raw_verts], dtype=np.float64)
    tris_np = np.asarray(raw_tris, dtype=np.int64)
    mesh = trimesh.Trimesh(vertices=verts_np, faces=tris_np, process=False)

    step_data = {
        "success": True,
        "bbox": bbox,
        "planes": planes,
        "cylinders": cylinders,
        "toroids": toroids,
    }
    return step_data, mesh


def _normalize(vec: Sequence[float], fallback: Sequence[float] = (0.0, 0.0, 1.0)) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float64)
    norm = float(np.linalg.norm(arr))
    if norm < 1e-9:
        return np.asarray(fallback, dtype=np.float64)
    return arr / norm


def _quantize_step(deg: float, step: float = 7.5) -> float:
    return round(deg / step) * step


def solve_true_ph10_angle(approach_dir: Sequence[float]) -> Dict[str, Any]:
    """Compute quantized PH10 A/B angles aligned with collision_engine.parse_ph10_direction.

    `approach_dir` points from probe head toward stylus tip (e.g. [0, 0, -1] for A0B0).
    """
    tip_to_head = -_normalize(approach_dir, fallback=(0.0, 0.0, -1.0))
    raw_a = math.degrees(math.acos(float(np.clip(tip_to_head[2], -1.0, 1.0))))
    a_deg = min(105.0, max(0.0, _quantize_step(raw_a, 7.5)))
    if a_deg == 0.0:
        b_deg = 0.0
    else:
        raw_b = math.degrees(math.atan2(float(tip_to_head[1]), float(tip_to_head[0])))
        b_deg = _quantize_step(raw_b, 7.5)
        while b_deg >= 180.0:
            b_deg -= 360.0
        while b_deg < -180.0:
            b_deg += 360.0

    a_rad = math.radians(a_deg)
    b_rad = math.radians(b_deg)
    app_x = -math.sin(a_rad) * math.cos(b_rad)
    app_y = -math.sin(a_rad) * math.sin(b_rad)
    app_z = -math.cos(a_rad)
    label = f"A{a_deg:g}B{b_deg:g}"
    ui_label = f"A{a_deg:g}° B{b_deg:g}°"
    return {
        "a_deg": a_deg,
        "b_deg": b_deg,
        "label": label,
        "ui_label": ui_label,
        "direction": [round(app_x, 6), round(app_y, 6), round(app_z, 6)],
    }


def _rotation_matrix_to_z(source_axis: Sequence[float]) -> np.ndarray:
    src = _normalize(source_axis, fallback=(0.0, 0.0, 1.0))
    z_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    dot = float(np.clip(np.dot(src, z_axis), -1.0, 1.0))
    if dot > 1.0 - 1e-8:
        return np.eye(3, dtype=np.float64)
    if dot < -1.0 + 1e-8:
        return np.diag([1.0, -1.0, -1.0])
    v = np.cross(src, z_axis)
    s = float(np.linalg.norm(v))
    k = np.array(
        [
            [0.0, -v[2], v[1]],
            [v[2], 0.0, -v[0]],
            [-v[1], v[0], 0.0],
        ],
        dtype=np.float64,
    )
    return np.eye(3, dtype=np.float64) + k + (k @ k) * ((1.0 - dot) / (s * s))


def _dist_point_to_line(pt: np.ndarray, line_origin: np.ndarray, line_dir: np.ndarray) -> float:
    diff = pt - line_origin
    perp = diff - np.dot(diff, line_dir) * line_dir
    return float(np.linalg.norm(perp))


def classify_part_setup_strategy(step_data: Dict[str, Any]) -> Dict[str, Any]:
    """Select ROTATIONAL_DATUM_PLANE_CIRCLE vs PRISMATIC_3_2_1 setup from real B-Rep geometry."""
    bbox = step_data.get("bbox") or {"min": [0, 0, 0], "max": [100, 100, 50], "size": [100, 100, 50]}
    size = [abs(float(v)) for v in (bbox.get("size") or [100.0, 100.0, 50.0])]
    max_span = max(size) if size else 100.0
    min_span = min(size) if size else 10.0
    is_thin_plate = (min_span / max(max_span, 1e-6)) <= 0.25

    cylinders = step_data.get("cylinders") or []
    clusters: List[Dict[str, Any]] = []
    for cyl in cylinders:
        ax = _normalize(cyl.get("canon_axis") or cyl.get("axis") or (0.0, 0.0, 1.0))
        ctr = np.asarray(cyl.get("center") or (0.0, 0.0, 0.0), dtype=np.float64)
        dia = float(cyl.get("diameter") or 0.0)
        matched = None
        for cl in clusters:
            if abs(float(np.dot(ax, cl["axis"]))) > 0.985 and _dist_point_to_line(ctr, cl["origin"], cl["axis"]) < 2.5:
                matched = cl
                break
        if matched is None:
            clusters.append(
                {
                    "axis": ax,
                    "origin": ctr,
                    "diameters": {round(dia, 2)},
                    "count": 1,
                    "max_diameter": dia,
                }
            )
        else:
            matched["count"] += 1
            matched["diameters"].add(round(dia, 2))
            matched["max_diameter"] = max(matched["max_diameter"], dia)

    best_cluster = max(
        clusters,
        key=lambda c: (len(c["diameters"]), c["max_diameter"], c["count"]),
        default=None,
    )

    if (
        best_cluster is not None
        and not is_thin_plate
        and best_cluster["max_diameter"] >= 14.0
        and len(best_cluster["diameters"]) >= 2
    ):
        v_axis = best_cluster["axis"]
        rot = _rotation_matrix_to_z(v_axis)
        return {
            "setup_type": "ROTATIONAL_DATUM_PLANE_CIRCLE",
            "alignment_mode": "PLANE_CIRCLE",
            "vertical_axis": [round(float(v), 6) for v in v_axis.tolist()],
            "rotation_matrix": [[round(float(val), 8) for val in row] for row in rot.tolist()],
            "coaxial_cluster_count": int(best_cluster["count"]),
            "coaxial_max_diameter": round(float(best_cluster["max_diameter"]), 4),
            "reason": "Eş-eksenli ana silindir grubu tespit edildi; mil ekseni dikey (+Z) bağlanıyor.",
        }

    planes = step_data.get("planes") or []
    best_plane = max(planes, key=lambda p: float(p.get("area") or 0.0), default=None)
    if best_plane is not None and (best_plane.get("canon_axis") or best_plane.get("axis")):
        v_axis = _normalize(best_plane.get("canon_axis") or best_plane.get("axis"))
    else:
        min_idx = int(np.argmin(np.asarray(size, dtype=np.float64)))
        v_axis = np.array([1.0 if i == min_idx else 0.0 for i in range(3)], dtype=np.float64)

    rot = _rotation_matrix_to_z(v_axis)
    return {
        "setup_type": "PRISMATIC_3_2_1",
        "alignment_mode": "3_2_1",
        "vertical_axis": [round(float(v), 6) for v in v_axis.tolist()],
        "rotation_matrix": [[round(float(val), 8) for val in row] for row in rot.tolist()],
        "coaxial_cluster_count": int(best_cluster["count"]) if best_cluster else 0,
        "coaxial_max_diameter": round(float(best_cluster["max_diameter"]), 4) if best_cluster else 0.0,
        "reason": "Prizmatik/plaka geometri tespit edildi; en geniş düzlem tabanıyla 3-2-1 bağlanıyor.",
    }


def classify_measurement_instrument(feature: Dict[str, Any]) -> str:
    """Route tiny fillets/chamfers to manual gauges and paired faces to constructed mid-elements."""
    ft = str(feature.get("feature_type") or feature.get("type") or "").upper()
    nom = float(feature.get("nominal_dimension") or feature.get("nominal") or 0.0)
    gdt = str(feature.get("gdt") or "").strip()

    if ft in ("RADIUS", "FILLET", "TORUS") and nom > 0.0 and nom < 1.5 and not gdt:
        return "CALIPER_OR_GAUGE"
    if ft == "CHAMFER" and nom > 0.0 and nom < 2.0 and not gdt:
        return "CALIPER_OR_GAUGE"
    if feature.get("faceA_center") and feature.get("faceB_center"):
        return "CMM_CONSTRUCTED_MID"
    return "CMM"


def _transform_point(pt: Sequence[float], rot: np.ndarray, offset: np.ndarray) -> List[float]:
    arr = np.asarray(pt, dtype=np.float64)
    transformed = (rot @ arr) + offset
    return [round(float(v), 4) for v in transformed.tolist()]


def _transform_dir(vec: Sequence[float], rot: np.ndarray) -> List[float]:
    transformed = _normalize(rot @ np.asarray(vec, dtype=np.float64))
    return [round(float(v), 6) for v in transformed.tolist()]


def _raycast_plane_touch(
    mesh: Any,
    seed_pt: np.ndarray,
    normal: np.ndarray,
    approach_dist: float,
) -> Optional[np.ndarray]:
    if mesh is None:
        return seed_pt
    ray_orig = seed_pt + normal * max(approach_dist, 4.0)
    ray_dir = -normal
    try:
        locs, _, _ = mesh.ray.intersects_location(
            ray_origins=np.asarray([ray_orig], dtype=np.float64),
            ray_directions=np.asarray([ray_dir], dtype=np.float64),
        )
    except Exception:
        return seed_pt
    if len(locs) == 0:
        return None
    dists = np.linalg.norm(locs - ray_orig, axis=1)
    best_idx = int(np.argmin(dists))
    if abs(float(dists[best_idx]) - max(approach_dist, 4.0)) > max(approach_dist * 1.5, 8.0):
        return None
    return np.asarray(locs[best_idx], dtype=np.float64)


def _pick_unobstructed_ph10(
    engine: Optional[CmmCollisionEngine],
    standoff_points: Sequence[np.ndarray],
    preferred_approach: np.ndarray,
    safety_margin: float = 0.25,
) -> Optional[Dict[str, Any]]:
    primary = solve_true_ph10_angle(preferred_approach)
    if engine is None:
        return primary

    candidates: List[Dict[str, Any]] = [primary]
    a_pref = primary["a_deg"]
    b_pref = primary["b_deg"]
    for alt_a in (30.0, 45.0, 60.0, 75.0, 90.0):
        if abs(alt_a - a_pref) > 1.0:
            candidates.append(
                {
                    "a_deg": alt_a,
                    "b_deg": b_pref,
                    "label": f"A{alt_a:g}B{b_pref:g}",
                    "ui_label": f"A{alt_a:g}° B{b_pref:g}°",
                    "direction": [
                        round(-math.sin(math.radians(alt_a)) * math.cos(math.radians(b_pref)), 6),
                        round(-math.sin(math.radians(alt_a)) * math.sin(math.radians(b_pref)), 6),
                        round(-math.cos(math.radians(alt_a)), 6),
                    ],
                }
            )
    candidates.append(solve_true_ph10_angle((0.0, 0.0, -1.0)))

    for cand in candidates:
        ok = True
        for pt in standoff_points:
            if engine.check_probe_collision(pt.tolist(), ph10_angle=cand["label"], safety_margin=safety_margin)["collides"]:
                ok = False
                break
        if ok:
            return cand
    return None


def _orthonormal_frame(axis: Sequence[float]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    w = _normalize(axis, fallback=(0.0, 0.0, 1.0))
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(w[0]) < 0.85 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u = _normalize(np.cross(w, ref))
    v = _normalize(np.cross(w, u))
    return u, v, w


def sample_feature_touch_points(
    mesh: Any,
    feature: Dict[str, Any],
    probe_tip_radius: float = 1.0,
    approach_dist: float = 6.0,
    retract_dist: float = 4.0,
    engine: Optional[CmmCollisionEngine] = None,
    safe_bridge_z: Optional[float] = None,
) -> Dict[str, Any]:
    """Generate B-Rep verified touch points, MOVE_CIRCULAR boss arcs, and true PH10 angles."""
    ftype = str(feature.get("feature_type") or "PLANE").upper()
    center = np.asarray(feature.get("center") or (0.0, 0.0, 20.0), dtype=np.float64)
    normal = _normalize(feature.get("normal") or feature.get("axis") or (0.0, 0.0, 1.0))
    dia = float(feature.get("nominal_dimension") or feature.get("nominal") or 10.0)
    radius = max(0.5, dia * 0.5)
    datum_lbl = str(feature.get("datum_label") or "").strip()
    feat_id = feature.get("id")
    balloon = feature.get("balloon") or datum_lbl or str(feat_id or "FEAT")

    touch_points: List[Dict[str, Any]] = []
    local_wps: List[Dict[str, Any]] = []

    if ftype == "INTERNAL_CYLINDER":
        if radius <= probe_tip_radius + 0.35:
            return {
                "skipped_for_stylus": True,
                "reason": f"Delik yarıçapı ({radius:.2f} mm) prob küre yarıçapından ({probe_tip_radius:.2f} mm) küçük/dar.",
                "ph10_angle": "A0B0",
                "touch_points": [],
                "waypoints": [],
            }
        u_ax, v_ax, ax_dir = _orthonormal_frame(normal)
        if abs(ax_dir[2]) > 0.7 and ax_dir[2] < 0.0:
            ax_dir = -ax_dir
        z_top = float(feature.get("axial_max") or center[2] + 5.0)
        z_bot = float(feature.get("axial_min") or center[2] - 5.0)
        span = max(2.0, z_top - z_bot)
        half_span = span * 0.5

        entry_a = center + ax_dir * (half_span + approach_dist)
        entry_b = center - ax_dir * (half_span + approach_dist)
        ph10 = _pick_unobstructed_ph10(engine, [entry_a], -ax_dir)
        if ph10 is None and abs(ax_dir[2]) <= 0.7:
            ph10_b = _pick_unobstructed_ph10(engine, [entry_b], ax_dir)
            if ph10_b is not None:
                ax_dir = -ax_dir
                ph10 = ph10_b
        if ph10 is None:
            return {
                "skipped_for_stylus": True,
                "reason": "İç delik ağzında prob kafası erişim engeli (alt kesim/flanş).",
                "ph10_angle": "A0B0",
                "touch_points": [],
                "waypoints": [],
            }
        angle_lbl = ph10["label"]
        meas_depth = min(half_span * 0.75, max(2.0, dia * 0.25))
        entry_pt = center + ax_dir * (half_span + approach_dist)
        center_pt = center + ax_dir * max(0.0, half_span - meas_depth)
        if engine is not None and engine.check_probe_collision(center_pt.tolist(), ph10_angle=angle_lbl, safety_margin=0.1)["collides"]:
            return {
                "skipped_for_stylus": True,
                "reason": "Delik içi prob merkez noktasında çarpışma tespit edildi.",
                "ph10_angle": angle_lbl,
                "touch_points": [],
                "waypoints": [],
            }

        local_wps.append({"sub_phase": "PLUNGE_TO_ENTRY", "position": entry_pt.tolist(), "ph10_angle": angle_lbl, "feed_rate": 80.0, "feature_id": feat_id, "balloon": balloon})
        local_wps.append({"sub_phase": "AXIAL_ENTRY", "position": center_pt.tolist(), "ph10_angle": angle_lbl, "feed_rate": 25.0, "feature_id": feat_id, "balloon": balloon})

        tip_r_eff = max(0.15, radius - probe_tip_radius)
        for theta_deg in (0.0, 90.0, 180.0, 270.0):
            rad = math.radians(theta_deg)
            radial = math.cos(rad) * u_ax + math.sin(rad) * v_ax
            touch_pos = center_pt + radial * tip_r_eff
            surf_pos = center_pt + radial * radius
            local_wps.append({"sub_phase": "TOUCH", "position": touch_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 5.0, "feature_id": feat_id, "balloon": balloon})
            local_wps.append({"sub_phase": "RETRACT", "position": center_pt.tolist(), "ph10_angle": angle_lbl, "feed_rate": 50.0, "feature_id": feat_id, "balloon": balloon})
            touch_points.append({"surface_point": surf_pos.tolist(), "tip_center": touch_pos.tolist(), "normal": (-radial).tolist(), "ph10_angle": angle_lbl})

        local_wps.append({"sub_phase": "AXIAL_EXIT", "position": entry_pt.tolist(), "ph10_angle": angle_lbl, "feed_rate": 60.0, "feature_id": feat_id, "balloon": balloon})
        return {"skipped_for_stylus": False, "ph10_angle": angle_lbl, "touch_points": touch_points, "waypoints": local_wps}

    if ftype == "EXTERNAL_CYLINDER":
        u_ax, v_ax, ax_dir = _orthonormal_frame(normal)
        if abs(ax_dir[2]) > 0.7 and ax_dir[2] < 0.0:
            ax_dir = -ax_dir
        stand_r = radius + probe_tip_radius + approach_dist
        touch_r = radius + probe_tip_radius
        quadrant_angles = (0.0, 90.0, 180.0, 270.0)
        stand_ring = [center + (math.cos(math.radians(d)) * u_ax + math.sin(math.radians(d)) * v_ax) * stand_r for d in quadrant_angles]

        cand_angles: List[Dict[str, Any]] = []
        if abs(ax_dir[2]) > 0.7:
            cand_angles.append(solve_true_ph10_angle((0.0, 0.0, -1.0)))
        else:
            cand_angles.append(solve_true_ph10_angle(-u_ax))
            for alt_a in (45.0, 60.0, 90.0):
                b_pref = cand_angles[0]["b_deg"]
                cand_angles.append(
                    {
                        "a_deg": alt_a,
                        "b_deg": b_pref,
                        "label": f"A{alt_a:g}B{b_pref:g}",
                        "ui_label": f"A{alt_a:g}° B{b_pref:g}°",
                        "direction": [
                            round(-math.sin(math.radians(alt_a)) * math.cos(math.radians(b_pref)), 6),
                            round(-math.sin(math.radians(alt_a)) * math.sin(math.radians(b_pref)), 6),
                            round(-math.cos(math.radians(alt_a)), 6),
                        ],
                    }
                )
            cand_angles.append(solve_true_ph10_angle((0.0, 0.0, -1.0)))

        chosen_angle: Optional[str] = None
        valid_quads: List[float] = []
        for cand in cand_angles:
            ok_quads: List[float] = []
            for deg, sp in zip(quadrant_angles, stand_ring):
                if engine is None or not engine.check_probe_collision(sp.tolist(), ph10_angle=cand["label"], safety_margin=0.25)["collides"]:
                    ok_quads.append(deg)
            if len(ok_quads) >= 2:
                chosen_angle = cand["label"]
                valid_quads = ok_quads
                break

        if chosen_angle is None or len(valid_quads) < 2:
            return {
                "skipped_for_stylus": True,
                "reason": "Dış silindir çevresinde prob kafası erişim engeli.",
                "ph10_angle": "A0B0",
                "touch_points": [],
                "waypoints": [],
            }

        angle_lbl = chosen_angle
        q0_rad = math.radians(valid_quads[0])
        first_stand = center + (math.cos(q0_rad) * u_ax + math.sin(q0_rad) * v_ax) * stand_r
        local_wps.append({"sub_phase": "PLUNGE_TO_ENTRY", "position": first_stand.tolist(), "ph10_angle": angle_lbl, "feed_rate": 80.0, "feature_id": feat_id, "balloon": balloon})

        bridge_z = float(safe_bridge_z if safe_bridge_z is not None else center[2] + max(40.0, radius + 25.0))
        for q_idx, deg in enumerate(valid_quads):
            rad = math.radians(deg)
            u_rad = math.cos(rad) * u_ax + math.sin(rad) * v_ax
            stand_pos = center + u_rad * stand_r
            touch_pos = center + u_rad * touch_r
            surf_pos = center + u_rad * radius

            local_wps.append({"sub_phase": "APPROACH", "position": stand_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 40.0, "feature_id": feat_id, "balloon": balloon})
            local_wps.append({"sub_phase": "TOUCH", "position": touch_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 5.0, "feature_id": feat_id, "balloon": balloon})
            local_wps.append({"sub_phase": "RETRACT", "position": stand_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 50.0, "feature_id": feat_id, "balloon": balloon})
            touch_points.append({"surface_point": surf_pos.tolist(), "tip_center": touch_pos.tolist(), "normal": u_rad.tolist(), "ph10_angle": angle_lbl})

            if q_idx < len(valid_quads) - 1:
                next_deg = valid_quads[q_idx + 1]
                next_rad = math.radians(next_deg)
                next_u_rad = math.cos(next_rad) * u_ax + math.sin(next_rad) * v_ax
                next_stand = center + next_u_rad * stand_r
                arc_pts: List[List[float]] = []
                for frac in (1.0 / 3.0, 2.0 / 3.0):
                    sub_rad = math.radians(deg + (next_deg - deg) * frac)
                    arc_dir = math.cos(sub_rad) * u_ax + math.sin(sub_rad) * v_ax
                    arc_p = center + arc_dir * stand_r
                    arc_pts.append([round(float(c), 4) for c in arc_p.tolist()])

                arc_chain = [stand_pos.tolist(), arc_pts[0], arc_pts[1], next_stand.tolist()]
                arc_clear = engine is None or all(
                    not engine.check_segment_ccd(arc_chain[k], arc_chain[k + 1], ph10_angle=angle_lbl, safety_margin=0.2)["collides"]
                    for k in range(len(arc_chain) - 1)
                )
                if arc_clear:
                    for arc_p in arc_pts:
                        local_wps.append({"sub_phase": "MOVE_CIRCULAR", "position": arc_p, "ph10_angle": angle_lbl, "feed_rate": 100.0, "feature_id": feat_id, "balloon": balloon})
                else:
                    local_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": [float(stand_pos[0]), float(stand_pos[1]), bridge_z], "ph10_angle": angle_lbl, "feed_rate": 150.0, "feature_id": feat_id, "balloon": balloon})
                    local_wps.append({"sub_phase": "SAFE_TRAVERSE", "position": [float(next_stand[0]), float(next_stand[1]), bridge_z], "ph10_angle": angle_lbl, "feed_rate": 150.0, "feature_id": feat_id, "balloon": balloon})

        return {"skipped_for_stylus": False, "ph10_angle": angle_lbl, "touch_points": touch_points, "waypoints": local_wps}

    # PLANE or ANGLED FACE: sample 4-point grid on actual solid material using raycast
    ref = np.array([1.0, 0.0, 0.0]) if abs(normal[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    u_vec = _normalize(np.cross(normal, ref))
    v_vec = _normalize(np.cross(normal, u_vec))

    area = float(feature.get("area_or_length") or 40.0)
    span_half = min(10.0, max(2.0, math.sqrt(max(area, 4.0)) * 0.22))
    grid_offsets = [(-span_half, -span_half), (span_half, -span_half), (span_half, span_half), (-span_half, span_half)]
    hit_pairs: List[Tuple[np.ndarray, np.ndarray]] = []
    for du, dv in grid_offsets:
        cand_surf = center + du * u_vec + dv * v_vec
        hit = _raycast_plane_touch(mesh, cand_surf, normal, approach_dist=approach_dist)
        if hit is not None:
            hit_pairs.append((hit, normal))

    if not hit_pairs:
        center_hit = _raycast_plane_touch(mesh, center, normal, approach_dist=approach_dist)
        hit_pairs.append((center_hit if center_hit is not None else center, normal))

    stand_list = [hit_p + nrm * (probe_tip_radius + approach_dist) for hit_p, nrm in hit_pairs]
    ph10 = _pick_unobstructed_ph10(engine, stand_list, -normal)
    if ph10 is None:
        return {
            "skipped_for_stylus": True,
            "reason": "Düzlem/yan yüzey prob kafası erişim sınırında (undercut veya komşu duvar çarpışması).",
            "ph10_angle": "A0B0",
            "touch_points": [],
            "waypoints": [],
        }
    first_stand = stand_list[0]
    angle_lbl = ph10["label"]

    local_wps.append({"sub_phase": "PLUNGE_TO_ENTRY", "position": first_stand.tolist(), "ph10_angle": angle_lbl, "feed_rate": 80.0, "feature_id": feat_id, "balloon": balloon})
    for surf_pt, nrm in hit_pairs:
        stand_pos = surf_pt + nrm * (probe_tip_radius + approach_dist)
        touch_pos = surf_pt + nrm * probe_tip_radius
        ret_pos = surf_pt + nrm * (probe_tip_radius + retract_dist)
        local_wps.append({"sub_phase": "APPROACH", "position": stand_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 60.0, "feature_id": feat_id, "balloon": balloon})
        local_wps.append({"sub_phase": "TOUCH", "position": touch_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 5.0, "feature_id": feat_id, "balloon": balloon})
        local_wps.append({"sub_phase": "RETRACT", "position": ret_pos.tolist(), "ph10_angle": angle_lbl, "feed_rate": 50.0, "feature_id": feat_id, "balloon": balloon})
        touch_points.append({"surface_point": surf_pt.tolist(), "tip_center": touch_pos.tolist(), "normal": nrm.tolist(), "ph10_angle": angle_lbl})

    return {"skipped_for_stylus": False, "ph10_angle": angle_lbl, "touch_points": touch_points, "waypoints": local_wps}


def _build_default_features_from_step(
    step_data: Dict[str, Any],
    rot: np.ndarray,
    offset: np.ndarray,
    setup_strategy: Dict[str, Any],
    max_features: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    cmm_features: List[Dict[str, Any]] = []
    gauge_features: List[Dict[str, Any]] = []

    planes = sorted(step_data.get("planes") or [], key=lambda p: float(p.get("area") or 0.0), reverse=True)
    cylinders = step_data.get("cylinders") or []
    toroids = step_data.get("toroids") or []

    for tor in toroids:
        minor_d = float(tor.get("minor_radius") or 0.0) * 2.0
        if 0.0 < minor_d < 3.0:
            gauge_features.append(
                {
                    "id": tor.get("id", "TOR_FILLET"),
                    "feature_type": "FILLET",
                    "nominal_dimension": round(minor_d * 0.5, 4),
                    "instrument": "CALIPER_OR_GAUGE",
                    "reason": "Küçük radyus/pah ölçüsü kumpas/mastar kapsamına yönlendirildi.",
                }
            )

    datum_plane_added = False
    for pln in planes:
        origin = _transform_point(pln.get("origin") or (0.0, 0.0, 0.0), rot, offset)
        axis = _transform_dir(pln.get("axis") or (0.0, 0.0, 1.0), rot)
        if axis[2] < -0.5 and len(cmm_features) == 0:
            continue
        is_datum_a = (not datum_plane_added) and abs(axis[2]) > 0.85
        feat_entry: Dict[str, Any] = {
            "id": f"PLN_{pln.get('id', len(cmm_features) + 1)}",
            "feature_type": "PLANE",
            "center": origin,
            "normal": axis,
            "area_or_length": float(pln.get("area") or 40.0),
        }
        if is_datum_a:
            feat_entry["datum_label"] = "A"
            feat_entry["is_datum"] = True
            datum_plane_added = True
        cmm_features.append(feat_entry)
        if len([f for f in cmm_features if f["feature_type"] == "PLANE"]) >= 5:
            break

    seen_cyl_keys = set()
    for cyl in cylinders:
        dia = float(cyl.get("diameter") or 0.0)
        is_internal = bool(cyl.get("is_internal"))
        ctr = _transform_point(cyl.get("center") or (0.0, 0.0, 0.0), rot, offset)
        ax = _transform_dir(cyl.get("axis") or (0.0, 0.0, 1.0), rot)
        dedup_key = (is_internal, round(dia, 2), round(ctr[0], 1), round(ctr[1], 1), round(ctr[2], 1))
        if dedup_key in seen_cyl_keys:
            continue
        seen_cyl_keys.add(dedup_key)

        if dia > 0.0 and dia < 1.5 and not is_internal:
            gauge_features.append(
                {
                    "id": f"CYL_{cyl.get('id', len(gauge_features))}",
                    "feature_type": "FILLET",
                    "nominal_dimension": round(dia * 0.5, 4),
                    "instrument": "CALIPER_OR_GAUGE",
                    "reason": "Mikro dış kavis kumpas/master ölçümüne yönlendirildi.",
                }
            )
            continue

        ax_min_raw = cyl.get("axial_min")
        ax_max_raw = cyl.get("axial_max")
        depth = float(cyl.get("depth") or (abs(ax_max_raw - ax_min_raw) if (ax_min_raw is not None and ax_max_raw is not None) else 10.0))
        half_d = max(1.0, depth * 0.5)
        entry = {
            "id": f"CYL_{cyl.get('id', len(cmm_features) + 1)}",
            "feature_type": "INTERNAL_CYLINDER" if is_internal else "EXTERNAL_CYLINDER",
            "center": ctr,
            "normal": ax,
            "nominal_dimension": round(dia, 4),
            "axial_min": round(ctr[2] - half_d, 4),
            "axial_max": round(ctr[2] + half_d, 4),
            "is_blind": bool(cyl.get("is_blind")),
        }
        if setup_strategy["alignment_mode"] == "PLANE_CIRCLE" and abs(ax[2]) > 0.95 and not any(
            f.get("datum_label") == "B" for f in cmm_features
        ):
            entry["datum_label"] = "B"
            entry["is_datum"] = True
        cmm_features.append(entry)
        if len(cmm_features) >= max_features:
            break

    return cmm_features[:max_features], gauge_features


def _corridor_point_outside_cube(pos: Sequence[float], approach_angle: str, cube_min: np.ndarray, cube_max: np.ndarray) -> List[float]:
    from tools.extractor.collision_engine import parse_ph10_direction

    tip_to_head = parse_ph10_direction(approach_angle)
    x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    if abs(tip_to_head[0]) >= abs(tip_to_head[1]) and abs(tip_to_head[0]) > 0.4:
        x = float(cube_max[0] if tip_to_head[0] >= 0 else cube_min[0])
    elif abs(tip_to_head[1]) > 0.4:
        y = float(cube_max[1] if tip_to_head[1] >= 0 else cube_min[1])
    else:
        z = float(cube_max[2])
    return [round(x, 4), round(y, 4), round(z, 4)]


def plan_collision_free_cmm_program_from_step(
    step_path: str,
    features: Optional[List[Dict[str, Any]]] = None,
    standoff_height: float = 20.0,
    probe_tip_radius: float = 1.0,
    clearance_margin: float = 25.0,
    max_features: int = 16,
) -> Dict[str, Any]:
    """Generate a setup-accurate, PH10-true, FCL-CCD & RRT* verified CMM toolpath directly from a STEP B-Rep."""
    try:
        step_data, mesh = _extract_step_geometry_and_mesh(step_path)
    except Exception as exc:
        return {"success": False, "error": f"Unable to parse STEP/trimesh: {exc}"}

    setup_strategy = classify_part_setup_strategy(step_data)
    rot = np.asarray(setup_strategy["rotation_matrix"], dtype=np.float64)

    # Rotate mesh into CMM Z-up setup frame, center in XY, elevate min_z = standoff_height
    rot_4 = np.eye(4, dtype=np.float64)
    rot_4[:3, :3] = rot
    mesh.apply_transform(rot_4)
    b_min_raw, b_max_raw = mesh.bounds
    offset = np.array(
        [
            -0.5 * (float(b_min_raw[0]) + float(b_max_raw[0])),
            -0.5 * (float(b_min_raw[1]) + float(b_max_raw[1])),
            float(standoff_height) - float(b_min_raw[2]),
        ],
        dtype=np.float64,
    )
    trans_4 = np.eye(4, dtype=np.float64)
    trans_4[:3, 3] = offset
    mesh.apply_transform(trans_4)

    b_min, b_max = mesh.bounds
    bbox_cmm = {
        "min": [round(float(v), 4) for v in b_min.tolist()],
        "max": [round(float(v), 4) for v in b_max.tolist()],
        "size": [round(float(b_max[i] - b_min[i]), 4) for i in range(3)],
    }

    if features is None:
        raw_cmm_features, gauge_features = _build_default_features_from_step(
            step_data, rot, offset, setup_strategy, max_features=max_features
        )
    else:
        raw_cmm_features = []
        gauge_features = []
        for f in features:
            if classify_measurement_instrument(f) == "CALIPER_OR_GAUGE":
                gauge_features.append(f)
            else:
                fc = dict(f)
                if fc.get("center"):
                    fc["center"] = _transform_point(fc["center"], rot, offset)
                if fc.get("normal"):
                    fc["normal"] = _transform_dir(fc["normal"], rot)
                raw_cmm_features.append(fc)

    engine = CmmCollisionEngine(
        part_mesh=mesh,
        probe=ProbeAssemblySpec(tip_radius=probe_tip_radius, stem_length=40.0),
    )
    cube_pad = max(115.0, float(clearance_margin) + 80.0)
    cube_min = np.array([float(b_min[0]) - cube_pad, float(b_min[1]) - cube_pad, max(5.0, float(b_min[2]) - 10.0)], dtype=np.float64)
    cube_max = np.array([float(b_max[0]) + cube_pad, float(b_max[1]) + cube_pad, float(b_max[2]) + clearance_margin], dtype=np.float64)
    safe_index_z = float(b_max[2]) + max(115.0, clearance_margin + 80.0)
    rrt_bounds_min = cube_min - np.array([30.0, 30.0, 0.0])
    rrt_bounds_max = np.array([float(cube_max[0]) + 30.0, float(cube_max[1]) + 30.0, safe_index_z + 20.0])

    sampled_blocks: List[Dict[str, Any]] = []
    constructed_features: List[Dict[str, Any]] = []
    for feat in raw_cmm_features:
        if classify_measurement_instrument(feat) == "CMM_CONSTRUCTED_MID":
            constructed_features.append(feat)
        sampled = sample_feature_touch_points(
            mesh,
            feat,
            probe_tip_radius=probe_tip_radius,
            engine=engine,
            safe_bridge_z=float(cube_max[2]),
        )
        if sampled["skipped_for_stylus"]:
            gauge_features.append({"id": feat.get("id"), "instrument": "SMALLER_STYLUS_REQUIRED", "reason": sampled["reason"]})
            continue
        feat_with_angle = dict(feat)
        feat_with_angle["ph10_angle"] = sampled["ph10_angle"]
        sampled_blocks.append({"feature": feat_with_angle, "sampled": sampled})

    ordered_indices = optimize_cmm_feature_sequence(
        [b["feature"] for b in sampled_blocks],
        start_pos=(0.0, 0.0, safe_index_z),
        start_angle="A0B0",
    )["ordered_indices"] if sampled_blocks else []

    alignment_blocks = (
        [
            {"stage": "MANUAL", "mode": "PLANE_CIRCLE", "steps": ["LEVEL Z+ PLANE", "TRANS XY DATUM CIRCLE"]},
            {"stage": "DCC", "mode": "PLANE_CIRCLE", "steps": ["AUTO PLANE Z+", "AUTO CIRCLE XY", "RECALL/PRECISION ALIGN"]},
        ]
        if setup_strategy["alignment_mode"] == "PLANE_CIRCLE"
        else [
            {"stage": "MANUAL", "mode": "3_2_1", "steps": ["PLANE Z+ (3 PTS)", "LINE Y+ (2 PTS)", "POINT X+ (1 PT)"]},
            {"stage": "DCC", "mode": "3_2_1", "steps": ["AUTO PLANE (6 PTS)", "AUTO LINE (4 PTS)", "AUTO POINT (1 PT)"]},
        ]
    )

    raw_wps: List[Dict[str, Any]] = [
        {"sub_phase": "HOME", "position": [0.0, 0.0, safe_index_z], "ph10_angle": "A0B0", "feed_rate": 150.0}
    ]
    current_angle = "A0B0"
    total_touch_points = 0
    ph10_angles_used = ["A0B0"]

    for o_idx in ordered_indices:
        blk = sampled_blocks[o_idx]
        target_angle = blk["sampled"]["ph10_angle"]
        feat_wps = blk["sampled"]["waypoints"]
        total_touch_points += len(blk["sampled"]["touch_points"])
        if not feat_wps:
            continue

        prev_pos = raw_wps[-1]["position"]
        entry_pos = feat_wps[0]["position"]

        if target_angle != current_angle:
            out_prev = _corridor_point_outside_cube(prev_pos, current_angle, cube_min, cube_max)
            out_prev_high = [out_prev[0], out_prev[1], safe_index_z]
            out_next = _corridor_point_outside_cube(entry_pos, target_angle, cube_min, cube_max)
            out_next_high = [out_next[0], out_next[1], safe_index_z]
            raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": out_prev, "ph10_angle": current_angle, "feed_rate": 150.0})
            raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": out_prev_high, "ph10_angle": current_angle, "feed_rate": 150.0})
            raw_wps.append({"sub_phase": "HEAD_ROTATION", "position": out_prev_high, "ph10_angle": target_angle, "feed_rate": 150.0})
            raw_wps.append({"sub_phase": "CORRIDOR_TRAVERSE", "position": out_next_high, "ph10_angle": target_angle, "feed_rate": 150.0})
            raw_wps.append({"sub_phase": "CORRIDOR_TRAVERSE", "position": out_next, "ph10_angle": target_angle, "feed_rate": 150.0})
            current_angle = target_angle
            if target_angle not in ph10_angles_used:
                ph10_angles_used.append(target_angle)
        else:
            if current_angle != "A0B0":
                out_prev = _corridor_point_outside_cube(prev_pos, current_angle, cube_min, cube_max)
                out_next = _corridor_point_outside_cube(entry_pos, current_angle, cube_min, cube_max)
                raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": out_prev, "ph10_angle": current_angle, "feed_rate": 150.0})
                raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": [out_prev[0], out_prev[1], safe_index_z], "ph10_angle": current_angle, "feed_rate": 150.0})
                raw_wps.append({"sub_phase": "CORRIDOR_TRAVERSE", "position": [out_next[0], out_next[1], safe_index_z], "ph10_angle": current_angle, "feed_rate": 150.0})
                raw_wps.append({"sub_phase": "CORRIDOR_TRAVERSE", "position": out_next, "ph10_angle": current_angle, "feed_rate": 150.0})
            else:
                roof_prev = [prev_pos[0], prev_pos[1], float(cube_max[2])]
                roof_next = [entry_pos[0], entry_pos[1], float(cube_max[2])]
                raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": roof_prev, "ph10_angle": current_angle, "feed_rate": 150.0})
                raw_wps.append({"sub_phase": "SAFE_TRAVERSE", "position": roof_next, "ph10_angle": current_angle, "feed_rate": 150.0})

        raw_wps.extend(feat_wps)

    raw_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": [0.0, 0.0, safe_index_z], "ph10_angle": current_angle, "feed_rate": 150.0})
    if current_angle != "A0B0":
        raw_wps.append({"sub_phase": "HEAD_ROTATION", "position": [0.0, 0.0, safe_index_z], "ph10_angle": "A0B0", "feed_rate": 150.0})

    # Verify all non-contact transition segments with FCL CCD and detour collisions with RRT*
    transition_phases = {"SAFE_TRAVERSE", "RETRACT_TO_SAFE", "HEAD_ROTATION", "CORRIDOR_TRAVERSE", "PLUNGE_TO_ENTRY", "MOVE_CIRCULAR", "HOME"}
    verified_wps: List[Dict[str, Any]] = [raw_wps[0]]
    rrt_detour_count = 0

    for wp in raw_wps[1:]:
        prev = verified_wps[-1]
        if wp["sub_phase"] in transition_phases and prev["sub_phase"] != "TOUCH" and prev["sub_phase"] != "AXIAL_ENTRY":
            ang = wp["ph10_angle"]
            ccd = engine.check_segment_ccd(prev["position"], wp["position"], ph10_angle=ang, safety_margin=0.25)
            if ccd["collides"]:
                end_col = engine.check_probe_collision(wp["position"], ph10_angle=ang, safety_margin=0.25)
                if not end_col["collides"]:
                    rrt_res = plan_rrt_star_path(
                        engine,
                        prev["position"],
                        wp["position"],
                        bounds_min=rrt_bounds_min.tolist(),
                        bounds_max=rrt_bounds_max.tolist(),
                        ph10_angle=ang,
                        safety_margin=0.25,
                        max_iterations=80,
                    )
                    if rrt_res["success"] and len(rrt_res["path"]) > 2:
                        rrt_detour_count += 1
                        for pt in rrt_res["path"][1:-1]:
                            verified_wps.append(
                                {
                                    "sub_phase": "RRT_AVOIDANCE",
                                    "position": [round(float(v), 4) for v in pt],
                                    "ph10_angle": ang,
                                    "feed_rate": 120.0,
                                }
                            )
                    else:
                        p_xy_roof = [float(prev["position"][0]), float(prev["position"][1]), safe_index_z]
                        n_xy_roof = [float(wp["position"][0]), float(wp["position"][1]), safe_index_z]
                        if (
                            not engine.check_segment_ccd(prev["position"], p_xy_roof, ph10_angle=ang, safety_margin=0.15)["collides"]
                            and not engine.check_segment_ccd(p_xy_roof, n_xy_roof, ph10_angle=ang, safety_margin=0.15)["collides"]
                            and not engine.check_segment_ccd(n_xy_roof, wp["position"], ph10_angle=ang, safety_margin=0.15)["collides"]
                        ):
                            rrt_detour_count += 1
                            verified_wps.append({"sub_phase": "RETRACT_TO_SAFE", "position": p_xy_roof, "ph10_angle": ang, "feed_rate": 150.0})
                            verified_wps.append({"sub_phase": "SAFE_TRAVERSE", "position": n_xy_roof, "ph10_angle": ang, "feed_rate": 150.0})
        verified_wps.append(wp)

    remaining_collisions = 0
    for idx in range(1, len(verified_wps)):
        prev = verified_wps[idx - 1]
        cur = verified_wps[idx]
        if cur["sub_phase"] in transition_phases and prev["sub_phase"] in transition_phases:
            if engine.check_segment_ccd(prev["position"], cur["position"], ph10_angle=cur["ph10_angle"], safety_margin=0.1)["collides"]:
                remaining_collisions += 1

    return {
        "success": True,
        "step_path": step_path,
        "setup_strategy": setup_strategy,
        "alignment_blocks": alignment_blocks,
        "bbox_cmm": bbox_cmm,
        "safe_index_z": round(safe_index_z, 4),
        "ph10_angles_used": ph10_angles_used,
        "features_planned": len(ordered_indices),
        "manual_gauge_features": gauge_features,
        "constructed_features": constructed_features,
        "total_touch_points": total_touch_points,
        "waypoints": verified_wps,
        "rrt_detour_count": rrt_detour_count,
        "collision_count": remaining_collisions,
    }

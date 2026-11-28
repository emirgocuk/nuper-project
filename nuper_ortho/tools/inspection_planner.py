from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from tools.models.generated_inspection_plan import (
    InferredAxis,
    InspectionPlanPayload,
    Item,
    MatchStatus,
    Priority,
    RiskLevel,
    Status,
    Type,
)

try:
    from tools.extractor.collision_engine import (
        CmmCollisionEngine,
        build_trimesh_from_cad_metadata,
        build_trimesh_from_step,
        compute_raycast_standoff_supports,
        plan_rrt_star_path,
    )
    from tools.extractor.route_optimizer import optimize_cmm_feature_sequence
    from tools.extractor.cmm_toolpath_engine import plan_collision_free_cmm_program_from_step
except ImportError:
    from extractor.collision_engine import (
        CmmCollisionEngine,
        build_trimesh_from_cad_metadata,
        build_trimesh_from_step,
        compute_raycast_standoff_supports,
        plan_rrt_star_path,
    )
    from extractor.route_optimizer import optimize_cmm_feature_sequence
    from extractor.cmm_toolpath_engine import plan_collision_free_cmm_program_from_step


def parse_datums_from_gdt(gdt_str: Optional[str]) -> List[str]:
    if not gdt_str:
        return []
    segments = gdt_str.split("|")
    datums: List[str] = []
    if len(segments) > 1:
        for part in segments[1:]:
            matches = re.findall(r"\b([A-Z])\b", part.strip())
            for m in matches:
                if m not in datums:
                    datums.append(m)
    return datums


def compute_plan_audit_hash(part_number: str, items: List[Item]) -> str:
    content = f"{part_number}:" + ",".join(
        f"{it.order}:{it.item_id}:{it.type.value}:{it.priority.value}:{it.nominal}"
        for it in items
    )
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def classify_dim_phase(dim: Dict[str, Any]) -> str:
    text = f"{dim.get('type', '')} {dim.get('type_label', '')} {dim.get('feature_key', '')}".lower()
    if "kalinlik" in text or "thickness" in text or "yukseklik" in text:
        return "THICKNESS"
    if dim.get("type") == "DIAMETER" or "delik" in text or "hole" in text or "konum" in text:
        return "POSITION"
    return "DISTANCE"


def solve_tsp_nearest_neighbor_items(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if len(entries) <= 1:
        return list(entries)
    remaining = list(entries)
    ordered = [remaining.pop(0)]
    while remaining:
        curr_center = ordered[-1]["dim"].get("cad_center") or ordered[-1]["dim"].get("center") or [0.0, 0.0, 0.0]
        best_idx = 0
        min_sq = float("inf")
        for idx, cand in enumerate(remaining):
            cand_center = cand["dim"].get("cad_center") or cand["dim"].get("center") or [0.0, 0.0, 0.0]
            dx = cand_center[0] - curr_center[0]
            dz = cand_center[2] - curr_center[2] if len(cand_center) > 2 else cand_center[1] - curr_center[1]
            d_sq = dx * dx + dz * dz
            if d_sq < min_sq:
                min_sq = d_sq
                best_idx = idx
        ordered.append(remaining.pop(best_idx))
    return ordered


def compute_verified_standoffs(
    cad_metadata: Optional[Dict[str, Any]] = None,
    step_path: Optional[str] = None,
    standoff_height: float = 20.0,
    holes: Optional[List[Dict[str, Any]]] = None,
    up_axis: int = 1,
) -> List[Dict[str, Any]]:
    mesh = None
    if cad_metadata and (cad_metadata.get("mesh") or {}).get("positions_b64"):
        mesh = build_trimesh_from_cad_metadata(cad_metadata)
    elif step_path:
        mesh = build_trimesh_from_step(step_path)
    if mesh is None:
        return []
    if holes is None and cad_metadata:
        holes = [
            f for f in (cad_metadata.get("features") or [])
            if f.get("feature_type") == "INTERNAL_CYLINDER"
        ]
    return compute_raycast_standoff_supports(
        mesh,
        standoff_height=standoff_height,
        holes=holes,
        up_axis=up_axis,
    )


def generate_cmm_waypoints(
    features: List[Dict[str, Any]],
    bbox: Dict[str, List[float]],
    clearance_margin: float = 25.0,
    cad_mesh: Optional[Any] = None,
    cad_metadata: Optional[Dict[str, Any]] = None,
    fixture_obstacles: Optional[List[Dict[str, Any]]] = None,
    safety_margin: float = 1.0,
    optimize_route: bool = True,
) -> List[Dict[str, Any]]:
    min_pt = bbox.get("min", [0.0, 0.0, 0.0])
    max_pt = bbox.get("max", [100.0, 100.0, 50.0])
    max_z = max_pt[2] if len(max_pt) > 2 else 50.0
    safe_z = max_z + clearance_margin
    safe_index_z = max_z + 50.0
    waypoints: List[Dict[str, Any]] = []
    current_angle = "A0B0"

    valid_features = [
        feat
        for feat in features
        if (feat.get("center") or feat.get("cad_center")) and (feat.get("center") or feat.get("cad_center")) != [0.0, 0.0, 0.0]
    ]
    if optimize_route and len(valid_features) > 1:
        opt_res = optimize_cmm_feature_sequence(
            valid_features,
            start_pos=(float(min_pt[0]), float(min_pt[1]), safe_z),
            start_angle=current_angle,
        )
        valid_features = opt_res["ordered_features"]

    for feat in valid_features:
        center = feat.get("center") or feat.get("cad_center")
        is_hole = feat.get("feature_type") == "INTERNAL_CYLINDER" or feat.get("type") == "DIAMETER"
        dia = float(feat.get("nominal_dimension") or feat.get("nominal") or 10.0)
        radius = dia / 2.0
        target_angle = feat.get("ph10_angle", "A0B0")

        if target_angle != current_angle:
            waypoints.append({
                "sub_phase": "RETRACT_TO_SAFE",
                "position": [center[0], center[1], safe_index_z],
                "ph10_angle": current_angle,
                "feed_rate": 150.0,
            })
            waypoints.append({
                "sub_phase": "HEAD_ROTATION",
                "position": [center[0], center[1], safe_index_z],
                "ph10_angle": target_angle,
                "feed_rate": 150.0,
            })
            current_angle = target_angle

        waypoints.append({
            "sub_phase": "SAFE_TRAVERSE",
            "position": [center[0], center[1], safe_z],
            "ph10_angle": current_angle,
            "feed_rate": 150.0,
        })

        if is_hole:
            z_top = feat.get("z_top", max_z)
            z_meas = z_top - min(dia * 0.5, max(3.0, dia * 0.4))
            p_above = [center[0], center[1], z_top + 12.0]
            p_center = [center[0], center[1], z_meas]

            waypoints.append({
                "sub_phase": "PLUNGE_TO_ENTRY",
                "position": p_above,
                "ph10_angle": current_angle,
                "feed_rate": 80.0,
            })
            waypoints.append({
                "sub_phase": "AXIAL_ENTRY",
                "position": p_center,
                "ph10_angle": current_angle,
                "feed_rate": 20.0,
            })

            for angle_deg in [0.0, 90.0, 180.0, 270.0]:
                rad = math.radians(angle_deg)
                tx = center[0] + radius * math.cos(rad)
                ty = center[1] + radius * math.sin(rad)
                waypoints.append({
                    "sub_phase": "APPROACH",
                    "position": [tx - 1.0 * math.cos(rad), ty - 1.0 * math.sin(rad), z_meas],
                    "ph10_angle": current_angle,
                    "feed_rate": 20.0,
                })
                waypoints.append({
                    "sub_phase": "TOUCH",
                    "position": [tx, ty, z_meas],
                    "ph10_angle": current_angle,
                    "feed_rate": 5.0,
                })
                waypoints.append({
                    "sub_phase": "RETRACT",
                    "position": p_center,
                    "ph10_angle": current_angle,
                    "feed_rate": 50.0,
                })

            waypoints.append({
                "sub_phase": "AXIAL_EXIT",
                "position": p_above,
                "ph10_angle": current_angle,
                "feed_rate": 50.0,
            })
        else:
            p_entry = [center[0], center[1], center[2] + 5.0]
            waypoints.append({
                "sub_phase": "PLUNGE_TO_ENTRY",
                "position": p_entry,
                "ph10_angle": current_angle,
                "feed_rate": 80.0,
            })
            waypoints.append({
                "sub_phase": "TOUCH",
                "position": [center[0], center[1], center[2]],
                "ph10_angle": current_angle,
                "feed_rate": 5.0,
            })

        waypoints.append({
            "sub_phase": "RETRACT_TO_SAFE",
            "position": [center[0], center[1], safe_z],
            "ph10_angle": current_angle,
            "feed_rate": 150.0,
        })

    mesh_obj = cad_mesh
    if mesh_obj is None and cad_metadata and (cad_metadata.get("mesh") or {}).get("positions_b64"):
        mesh_obj = build_trimesh_from_cad_metadata(cad_metadata)

    if (mesh_obj is not None or fixture_obstacles) and len(waypoints) > 1:
        engine = CmmCollisionEngine(part_mesh=mesh_obj, fixture_obstacles=fixture_obstacles)
        obs_max_x, obs_max_y, obs_max_z = max_pt[0], max_pt[1], max_z
        obs_min_x, obs_min_y, obs_min_z = min_pt[0], min_pt[1], min_pt[2] if len(min_pt) > 2 else 0.0
        for obs in fixture_obstacles or []:
            if "min" in obs and "max" in obs:
                obs_min_x = min(obs_min_x, float(obs["min"][0]))
                obs_min_y = min(obs_min_y, float(obs["min"][1]))
                obs_min_z = min(obs_min_z, float(obs["min"][2]))
                obs_max_x = max(obs_max_x, float(obs["max"][0]))
                obs_max_y = max(obs_max_y, float(obs["max"][1]))
                obs_max_z = max(obs_max_z, float(obs["max"][2]))

        bounds_min = [obs_min_x - 60.0, obs_min_y - 60.0, min(obs_min_z, safe_z) - 10.0]
        bounds_max = [obs_max_x + 60.0, obs_max_y + 60.0, max(safe_z, obs_max_z) + 40.0]

        verified: List[Dict[str, Any]] = [waypoints[0]]
        for wp in waypoints[1:]:
            prev = verified[-1]
            if wp["sub_phase"] in ("SAFE_TRAVERSE", "RETRACT_TO_SAFE", "HEAD_ROTATION"):
                angle = wp.get("ph10_angle", "A0B0")
                ccd = engine.check_segment_ccd(
                    prev["position"],
                    wp["position"],
                    ph10_angle=angle,
                    safety_margin=safety_margin,
                )
                if ccd["collides"]:
                    rrt_res = plan_rrt_star_path(
                        engine,
                        prev["position"],
                        wp["position"],
                        bounds_min=bounds_min,
                        bounds_max=bounds_max,
                        ph10_angle=angle,
                        safety_margin=safety_margin,
                    )
                    if rrt_res["success"]:
                        for mid_pt in rrt_res["path"][1:-1]:
                            verified.append({
                                "sub_phase": "RRT_AVOIDANCE",
                                "position": mid_pt,
                                "ph10_angle": angle,
                                "feed_rate": 100.0,
                                "collision_checked": True,
                                "planner": "FCL_CCD_RRT_STAR",
                            })
                        wp["collision_checked"] = True
                    else:
                        wp["collision_checked"] = False
                else:
                    wp["collision_checked"] = True
            verified.append(wp)
        return verified

    return waypoints


def generate_inspection_plan(
    drawing_data: Dict[str, Any],
    cad_reference: Optional[str] = None,
    plan_id: Optional[str] = None,
) -> InspectionPlanPayload:
    title_block = drawing_data.get("title_block", {})
    part_number = (
        title_block.get("part_number")
        or drawing_data.get("filename", "UNKNOWN_PART")
    )
    drawing_ref = drawing_data.get("filename", "")

    items: List[Item] = []
    current_order = 1

    raw_datums = drawing_data.get("datums", ["A", "B", "C"])
    datum_types = [
        ("A", Type.DATUM_PRIMARY, "Taban Düzlemi (3 Temas Noktası, 3 DOF)"),
        ("B", Type.DATUM_SECONDARY, "Referans Kenar/Delik (2 Temas Noktası, 2 DOF)"),
        ("C", Type.DATUM_TERTIARY, "Dayama Yüzeyi/Stop (1 Temas Noktası, 1 DOF)"),
    ]

    for label, d_type, desc in datum_types:
        if label in raw_datums or not raw_datums:
            items.append(
                Item(
                    order=current_order,
                    item_id=f"DATUM_{label}",
                    feature_id=f"DATUM_{label}",
                    balloon_id=None,
                    type=d_type,
                    datum_reference=[label],
                    priority=Priority.MANDATORY,
                    feature_key=f"datum_{label.lower()}",
                    characteristic=f"Datum Reference [{label}] — {desc}",
                    nominal=0.0,
                    nominal_str=f"[{label}]",
                    upper_tol=0.005,
                    lower_tol=-0.005,
                    measured=0.0,
                    status=Status.PASS,
                    op="OP10",
                    op_reason=f"3-2-1 hizalama referansı: {desc}",
                    operator_approved=True,
                    risk_level=RiskLevel.NORMAL,
                    recommended_touch_count=4,
                    recommended_touch_speed_mms=5.0,
                )
            )
            current_order += 1

    raw_dimensions = drawing_data.get("dimensions", [])
    geometric_items: List[Dict[str, Any]] = []
    linear_items: List[Dict[str, Any]] = []
    seen_patterns: set[str] = set()

    for dim in raw_dimensions:
        gdt_str = dim.get("gdt") or ""
        nom_str = dim.get("nominal_str", "")
        feature_key = dim.get("feature_key", "")
        referenced_datums = parse_datums_from_gdt(gdt_str)

        has_fcf = bool(referenced_datums or any(sym in gdt_str for sym in ["⌖", "∥", "⌒", "⟂", "⌯", "◎", "⌓"]))

        is_pattern = bool(re.match(r"^\d+x\s+", nom_str, re.IGNORECASE))
        base_feature = re.sub(r"^\d+x\s+", "", nom_str).strip()

        if is_pattern and base_feature in seen_patterns and not has_fcf:
            continue

        if is_pattern:
            seen_patterns.add(base_feature)

        if has_fcf:
            geometric_items.append({
                "dim": dim,
                "datums": referenced_datums,
                "priority": Priority.MANDATORY,
                "type": Type.GEOMETRIC_TOL,
            })
        else:
            try:
                upper = float(str(dim.get("upper_tol", "0.5")).replace("+", ""))
                lower = float(str(dim.get("lower_tol", "-0.5")).replace("+", ""))
                is_tight = abs(upper - lower) <= 0.4
            except (ValueError, TypeError):
                is_tight = False

            linear_items.append({
                "dim": dim,
                "datums": referenced_datums,
                "priority": Priority.MANDATORY if is_tight else Priority.STANDARD,
                "type": Type.LINEAR_DIM,
            })

    def datum_sort_key(entry: Dict[str, Any]) -> int:
        d_list = entry["datums"]
        if "C" in d_list:
            return 3
        if "B" in d_list:
            return 2
        if "A" in d_list:
            return 1
        return 0

    geometric_items.sort(key=datum_sort_key)

    dist_items = [e for e in geometric_items + linear_items if classify_dim_phase(e["dim"]) == "DISTANCE"]
    pos_items = [e for e in geometric_items + linear_items if classify_dim_phase(e["dim"]) == "POSITION"]
    thick_items = [e for e in geometric_items + linear_items if classify_dim_phase(e["dim"]) == "THICKNESS"]

    all_sorted = (
        solve_tsp_nearest_neighbor_items(dist_items)
        + solve_tsp_nearest_neighbor_items(pos_items)
        + solve_tsp_nearest_neighbor_items(thick_items)
    )

    for entry in all_sorted:
        dim = entry["dim"]
        dim_id = dim.get("id", current_order)
        balloon_id = dim.get("id")

        try:
            nominal_val = float(dim.get("nominal", 0.0))
        except (ValueError, TypeError):
            nominal_val = 0.0

        try:
            upper_tol_val = float(str(dim.get("upper_tol", "0.1")).replace("+", ""))
        except (ValueError, TypeError):
            upper_tol_val = 0.1

        try:
            lower_tol_val = float(str(dim.get("lower_tol", "-0.1")).replace("+", ""))
        except (ValueError, TypeError):
            lower_tol_val = -0.1

        raw_risk = dim.get("risk_level")
        if isinstance(raw_risk, RiskLevel):
            risk_enum = raw_risk
        elif raw_risk == "CRITICAL":
            risk_enum = RiskLevel.CRITICAL
        elif raw_risk == "WARNING":
            risk_enum = RiskLevel.WARNING
        else:
            risk_enum = RiskLevel.NORMAL

        if risk_enum == RiskLevel.CRITICAL:
            recommended_touch_count = int(dim.get("recommended_touch_count") or 8)
            if recommended_touch_count < 8:
                recommended_touch_count = 8
            recommended_touch_speed = 2.0
        elif risk_enum == RiskLevel.WARNING:
            recommended_touch_count = int(dim.get("recommended_touch_count") or 6)
            recommended_touch_speed = 3.5
        else:
            recommended_touch_count = int(dim.get("recommended_touch_count") or 4)
            recommended_touch_speed = 5.0

        raw_match = dim.get("match_status")
        match_status_enum = None
        if isinstance(raw_match, MatchStatus):
            match_status_enum = raw_match
        elif isinstance(raw_match, str) and raw_match in MatchStatus.__members__:
            match_status_enum = MatchStatus(raw_match)

        raw_axis = dim.get("inferred_axis")
        axis_enum = None
        if isinstance(raw_axis, InferredAxis):
            axis_enum = raw_axis
        elif isinstance(raw_axis, str) and raw_axis in InferredAxis.__members__:
            axis_enum = InferredAxis(raw_axis)

        matched_face_ids = dim.get("matched_face_ids")
        if matched_face_ids is not None:
            matched_face_ids = [str(x) for x in matched_face_ids]

        raw_att = dim.get("attachment_points")
        attachment_points = raw_att if isinstance(raw_att, list) else None

        raw_rel = dim.get("rel_position")
        rel_position = [float(x) for x in raw_rel] if isinstance(raw_rel, list) else None

        match_conf = dim.get("match_confidence")
        match_confidence = float(match_conf) if match_conf is not None else None

        tolerance_source = dim.get("tolerance_source")

        risk_reasons = dim.get("risk_reasons")
        if isinstance(risk_reasons, list):
            risk_reasons = [str(r) for r in risk_reasons]
        else:
            risk_reasons = None

        req_manual = (match_status_enum == MatchStatus.UNMATCHED) or (raw_match == "UNMATCHED")

        items.append(
            Item(
                order=current_order,
                item_id=f"ITEM_{dim_id:03d}",
                feature_id=dim.get("feature_key") or f"FEAT_{dim_id:03d}",
                balloon_id=balloon_id,
                type=entry["type"],
                datum_reference=entry["datums"] if entry["datums"] else None,
                priority=entry["priority"],
                feature_key=dim.get("feature_key"),
                characteristic=dim.get("type_label") or dim.get("type", "DIMENSION"),
                nominal=nominal_val,
                nominal_str=dim.get("nominal_str", str(nominal_val)),
                upper_tol=upper_tol_val,
                lower_tol=lower_tol_val,
                measured=nominal_val,
                status=Status.PASS,
                op=dim.get("op", "OP10"),
                op_reason=dim.get("op_reason", "Standart prob bağlaması."),
                operator_approved=False,
                risk_level=risk_enum,
                risk_reasons=risk_reasons,
                match_confidence=match_confidence,
                match_status=match_status_enum,
                matched_face_ids=matched_face_ids,
                tolerance_source=tolerance_source,
                recommended_touch_count=recommended_touch_count,
                recommended_touch_speed_mms=recommended_touch_speed,
                attachment_points=attachment_points,
                rel_position=rel_position,
                inferred_axis=axis_enum,
                requires_manual_3d_binding=req_manual,
            )
        )
        current_order += 1

    generated_id = plan_id or f"PLAN-{part_number}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    audit_hash = compute_plan_audit_hash(part_number, items)

    similar_parts = drawing_data.get("similar_parts") or []
    contract_summary = drawing_data.get("contract_summary") or {}
    thermal_summary = drawing_data.get("thermal_compensation_summary") or {}

    return InspectionPlanPayload(
        plan_id=generated_id,
        created_at=datetime.now(timezone.utc).isoformat(),
        part_number=part_number,
        cad_reference=cad_reference or f"{part_number}.stp",
        drawing_reference=drawing_ref,
        audit_hash=audit_hash,
        items=items,
        similar_parts=similar_parts if similar_parts else None,
        contract_summary=contract_summary if contract_summary else None,
        thermal_compensation_summary=thermal_summary if thermal_summary else None,
    )


def generate_certified_step_toolpath(
    step_path: str,
    features: Optional[List[Dict[str, Any]]] = None,
    standoff_height: float = 20.0,
    probe_tip_radius: float = 1.0,
    clearance_margin: float = 25.0,
) -> Dict[str, Any]:
    return plan_collision_free_cmm_program_from_step(
        step_path=step_path,
        features=features,
        standoff_height=standoff_height,
        probe_tip_radius=probe_tip_radius,
        clearance_margin=clearance_margin,
    )


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--stdin":
        raw_input = sys.stdin.read()
        data = json.loads(raw_input) if raw_input.strip() else {}
        if data.get("mode") == "certified_toolpath" and data.get("step_path"):
            print(
                json.dumps(
                    generate_certified_step_toolpath(
                        step_path=str(data["step_path"]),
                        features=data.get("features"),
                        standoff_height=float(data.get("standoff_height", 20.0)),
                        probe_tip_radius=float(data.get("probe_tip_radius", 1.0)),
                        clearance_margin=float(data.get("clearance_margin", 25.0)),
                    ),
                    ensure_ascii=False,
                )
            )
        else:
            plan = generate_inspection_plan(data)
            print(plan.model_dump_json(indent=2))
    elif len(sys.argv) > 1:
        input_path = sys.argv[1]
        with open(input_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        plan = generate_inspection_plan(data)
        print(plan.model_dump_json(indent=2))
    else:
        sample_data = {
            "filename": "164849_aski_kancasi.pdf",
            "title_block": {"part_number": "164849-001"},
            "datums": ["A", "B", "C"],
            "dimensions": [
                {
                    "id": 1,
                    "nominal": 20.0,
                    "nominal_str": "Ø20.0 H7",
                    "upper_tol": "+0.021",
                    "lower_tol": "0.000",
                    "gdt": "⌖ Ø 0.020 | A | B | C",
                    "type": "DIAMETER",
                    "feature_key": "bore_20",
                }
            ],
        }
        plan = generate_inspection_plan(sample_data)
        print(plan.model_dump_json(indent=2))

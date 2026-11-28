from typing import Any, Dict, List, Sequence, Tuple
import numpy as np

_DIAMETER_DIM_TYPES = {"DIAMETER", "HOLE", "THREAD", "CYLINDER", "BORE"}
_RADIUS_DIM_TYPES = {"RADIUS", "FILLET"}
_LINEAR_DIM_TYPES = {"LINEAR", "LENGTH", "WIDTH", "HEIGHT", "DEPTH", "DISTANCE", "STEP_HEIGHT"}

_CYLINDER_FEAT_TYPES = {"INTERNAL_CYLINDER", "EXTERNAL_CYLINDER", "SPHERE", "CONE"}
_RADIUS_FEAT_TYPES = {"INTERNAL_CYLINDER", "EXTERNAL_CYLINDER", "SPHERE", "TORUS"}
_LINEAR_FEAT_TYPES = {"PLANE", "LINEAR_DISTANCE", "STEP_HEIGHT", "EXTERNAL_WIDTH", "INTERNAL_SLOT", "CYLINDER"}


def _is_compatible_pair(dim_type: str, feat_type: str) -> Tuple[bool, float]:
    """Check 2D dimension to 3D CAD feature type compatibility and return feature nominal scale."""
    dt = (dim_type or "").strip().upper()
    ft = (feat_type or "").strip().upper()
    if dt in _DIAMETER_DIM_TYPES and ft in _CYLINDER_FEAT_TYPES:
        return True, 1.0
    if dt in _RADIUS_DIM_TYPES and ft in _RADIUS_FEAT_TYPES:
        return True, 0.5
    if dt in _LINEAR_DIM_TYPES and ft in _LINEAR_FEAT_TYPES:
        return True, 1.0
    return False, 1.0


def build_2d_3d_cost_matrix(
    drawing_dimensions: Sequence[Dict[str, Any]],
    cad_features: Sequence[Dict[str, Any]],
    nominal_tol_mm: float = 0.5,
    mismatch_cost: float = 1000.0,
) -> np.ndarray:
    """Construct an M x N normalized assignment cost matrix between 2D dimensions and 3D CAD features."""
    m = len(drawing_dimensions)
    n = len(cad_features)
    matrix = np.full((m, n), float(mismatch_cost), dtype=np.float64)
    denom = max(float(nominal_tol_mm), 1e-6)

    for i, dim in enumerate(drawing_dimensions):
        dim_type = str(dim.get("type", ""))
        dim_nom = float(dim.get("nominal", 0.0))
        dim_pol = str(dim.get("cylinder_polarity", "UNKNOWN")).upper()
        dim_axis = str(dim.get("inferred_axis", "")).upper()

        for j, feat in enumerate(cad_features):
            feat_type = str(feat.get("feature_type", ""))
            compatible, scale = _is_compatible_pair(dim_type, feat_type)
            if not compatible:
                continue

            raw_feat_nom = feat.get("nominal_dimension")
            if raw_feat_nom is None:
                raw_feat_nom = feat.get("area_or_length", 0.0)
            feat_nom = float(raw_feat_nom) * scale

            cost = abs(dim_nom - feat_nom) / denom

            feat_pol = str(feat.get("cylinder_polarity", "UNKNOWN")).upper()
            if dim_pol not in ("", "UNKNOWN") and feat_pol not in ("", "UNKNOWN") and dim_pol != feat_pol:
                cost += 5.0

            feat_axis = str(feat.get("axis", "")).upper()
            if dim_axis in ("X", "Y", "Z") and feat_axis in ("X", "Y", "Z") and dim_axis != feat_axis:
                cost += 2.0

            matrix[i, j] = float(cost)

    return matrix


def match_dimensions_to_cad_hungarian(
    drawing_dimensions: Sequence[Dict[str, Any]],
    cad_features: Sequence[Dict[str, Any]],
    max_cost: float = 10.0,
    nominal_tol_mm: float = 0.5,
) -> Dict[str, Any]:
    """Find globally optimal 1-to-1 2D-to-3D matches using SciPy's Hungarian solver."""
    if not drawing_dimensions or not cad_features:
        return {
            "matches": [],
            "unmatched_dimension_ids": [d.get("id", idx) for idx, d in enumerate(drawing_dimensions)],
            "unmatched_feature_ids": [f.get("id", f"feat_{idx}") for idx, f in enumerate(cad_features)],
            "total_cost": 0.0,
            "solver": "scipy_linear_sum_assignment",
        }

    from scipy.optimize import linear_sum_assignment

    cost_matrix = build_2d_3d_cost_matrix(
        drawing_dimensions, cad_features, nominal_tol_mm=nominal_tol_mm
    )
    row_ind, col_ind = linear_sum_assignment(cost_matrix)

    matches: List[Dict[str, Any]] = []
    matched_dims = set()
    matched_feats = set()
    total_cost = 0.0

    for r, c in zip(row_ind.tolist(), col_ind.tolist()):
        cost = float(cost_matrix[r, c])
        if cost > float(max_cost):
            continue
        dim = drawing_dimensions[r]
        feat = cad_features[c]
        dim_id = dim.get("id", r)
        feat_id = feat.get("id", f"feat_{c}")
        confidence = round(max(0.0, 1.0 - cost / max(float(max_cost), 1e-6)), 4)

        matched_dims.add(r)
        matched_feats.add(c)
        total_cost += cost
        matches.append(
            {
                "dimension_id": dim_id,
                "balloon": dim.get("balloon", ""),
                "feature_id": feat_id,
                "cost": round(cost, 6),
                "confidence": confidence,
            }
        )

    unmatched_dim_ids = [
        drawing_dimensions[i].get("id", i)
        for i in range(len(drawing_dimensions))
        if i not in matched_dims
    ]
    unmatched_feat_ids = [
        cad_features[j].get("id", f"feat_{j}")
        for j in range(len(cad_features))
        if j not in matched_feats
    ]

    return {
        "matches": matches,
        "unmatched_dimension_ids": unmatched_dim_ids,
        "unmatched_feature_ids": unmatched_feat_ids,
        "total_cost": round(total_cost, 6),
        "solver": "scipy_linear_sum_assignment",
    }

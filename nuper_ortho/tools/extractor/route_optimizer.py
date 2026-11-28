from dataclasses import dataclass
import importlib.util
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

ORTOOLS_AVAILABLE: bool = importlib.util.find_spec("ortools") is not None

_ANGLE_RE = re.compile(r"A\s*([+-]?\d+(?:\.\d+)?)\s*B\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)


@dataclass
class CmmCostModel:
    rapid_speed_mm_s: float = 150.0
    ph10_index_penalty_s: float = 4.5
    ph10_deg_per_s: float = 60.0
    stylus_change_penalty_s: float = 18.0


def parse_ph10_angles(angle_str: str) -> Tuple[float, float]:
    """Parse a PH10 indexing string such as 'A90B-180' into (A_deg, B_deg)."""
    match = _ANGLE_RE.search(angle_str or "")
    if not match:
        return (0.0, 0.0)
    return (float(match.group(1)), float(match.group(2)))


def _angular_step_deg(angle_a: str, angle_b: str) -> float:
    a1, b1 = parse_ph10_angles(angle_a)
    a2, b2 = parse_ph10_angles(angle_b)
    db = abs(b1 - b2) % 360.0
    db_short = min(db, 360.0 - db)
    return abs(a1 - a2) + db_short


def _feature_position(feat: Dict[str, Any]) -> Tuple[float, float, float]:
    raw = feat.get("center") or feat.get("cad_center") or [0.0, 0.0, 0.0]
    return (float(raw[0]), float(raw[1]), float(raw[2]) if len(raw) > 2 else 0.0)


def _feature_angle(feat: Dict[str, Any]) -> str:
    return str(feat.get("ph10_angle") or "A0B0").strip().upper()


def _feature_stylus(feat: Dict[str, Any]) -> str:
    return str(feat.get("recommended_stylus") or feat.get("stylus") or "DEFAULT").strip()


def _datum_tier(feat: Dict[str, Any]) -> int:
    """Return datum precedence tier: A=0, B=1, C=2, other datum=3, regular feature=4."""
    label = str(feat.get("datum_label") or feat.get("datum") or "").strip().upper()
    if label == "A":
        return 0
    if label == "B":
        return 1
    if label == "C":
        return 2
    if feat.get("is_datum") or label:
        return 3
    return 4


def compute_cmm_transition_cost_ms(
    pos_a: Sequence[float],
    angle_a: str,
    stylus_a: str,
    pos_b: Sequence[float],
    angle_b: str,
    stylus_b: str,
    cost_model: Optional[CmmCostModel] = None,
) -> int:
    """Compute asymmetric CMM transition cost (milliseconds) including rapid travel, PH10 index, and probe swap."""
    model = cost_model or CmmCostModel()
    dx = float(pos_b[0]) - float(pos_a[0])
    dy = float(pos_b[1]) - float(pos_a[1])
    dz = (float(pos_b[2]) if len(pos_b) > 2 else 0.0) - (float(pos_a[2]) if len(pos_a) > 2 else 0.0)
    dist = math.sqrt(dx * dx + dy * dy + dz * dz)

    total_s = dist / max(model.rapid_speed_mm_s, 1e-6)
    if angle_a != angle_b:
        total_s += model.ph10_index_penalty_s + _angular_step_deg(angle_a, angle_b) / max(model.ph10_deg_per_s, 1e-6)
    if stylus_a != stylus_b:
        total_s += model.stylus_change_penalty_s
    return max(1, int(round(total_s * 1000.0)))


def _evaluate_sequence_stats(
    features: Sequence[Dict[str, Any]],
    indices: Sequence[int],
    start_pos: Sequence[float],
    start_angle: str,
    start_stylus: str,
    cost_model: CmmCostModel,
) -> Tuple[float, int, int]:
    total_ms = 0
    angle_changes = 0
    stylus_changes = 0
    cur_pos = tuple(float(v) for v in start_pos)
    cur_angle = str(start_angle).strip().upper()
    cur_stylus = str(start_stylus).strip()

    for idx in indices:
        feat = features[idx]
        nxt_pos = _feature_position(feat)
        nxt_angle = _feature_angle(feat)
        nxt_stylus = _feature_stylus(feat)
        total_ms += compute_cmm_transition_cost_ms(
            cur_pos, cur_angle, cur_stylus, nxt_pos, nxt_angle, nxt_stylus, cost_model
        )
        if nxt_angle != cur_angle:
            angle_changes += 1
        if nxt_stylus != cur_stylus:
            stylus_changes += 1
        cur_pos, cur_angle, cur_stylus = nxt_pos, nxt_angle, nxt_stylus

    return (round(total_ms / 1000.0, 4), angle_changes, stylus_changes)


def _solve_open_atsp_block(
    states: Sequence[Tuple[Tuple[float, float, float], str, str]],
    cost_model: CmmCostModel,
    time_limit_s: int,
    tiers: Optional[Sequence[int]] = None,
) -> Optional[List[int]]:
    """Solve open-path ATSP over states[1..n] starting from depot state states[0], ending at virtual sink."""
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    n_items = len(states) - 1
    if n_items <= 0:
        return []
    if n_items == 1:
        return [0]

    end_node = n_items + 1
    manager = pywrapcp.RoutingIndexManager(n_items + 2, 1, [0], [end_node])
    routing = pywrapcp.RoutingModel(manager)

    def _arc_cost(from_index: int, to_index: int) -> int:
        u = manager.IndexToNode(from_index)
        v = manager.IndexToNode(to_index)
        if u == v or v == end_node or u == end_node:
            return 0
        pos_u, ang_u, sty_u = states[u]
        pos_v, ang_v, sty_v = states[v]
        return compute_cmm_transition_cost_ms(pos_u, ang_u, sty_u, pos_v, ang_v, sty_v, cost_model)

    transit_idx = routing.RegisterTransitCallback(_arc_cost)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_idx)

    if tiers is not None:
        routing.AddConstantDimension(1, n_items + 3, True, "Step")
        step_dim = routing.GetDimensionOrDie("Step")
        tier_buckets: Dict[int, List[int]] = {}
        for feat_idx, tier_val in enumerate(tiers):
            tier_buckets.setdefault(tier_val, []).append(feat_idx + 1)
        sorted_tiers = sorted(tier_buckets.keys())
        for t_idx in range(len(sorted_tiers) - 1):
            lo_nodes = tier_buckets[sorted_tiers[t_idx]]
            hi_nodes = tier_buckets[sorted_tiers[t_idx + 1]]
            for u_node in lo_nodes:
                for v_node in hi_nodes:
                    routing.solver().Add(
                        step_dim.CumulVar(manager.NodeToIndex(u_node))
                        < step_dim.CumulVar(manager.NodeToIndex(v_node))
                    )

    search_params = pywrapcp.DefaultRoutingSearchParameters()
    search_params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    search_params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search_params.time_limit.seconds = max(1, int(time_limit_s))

    assignment = routing.SolveWithParameters(search_params)
    if assignment is None:
        return None

    ordered: List[int] = []
    index = routing.Start(0)
    while not routing.IsEnd(index):
        node = manager.IndexToNode(index)
        if 1 <= node <= n_items:
            ordered.append(node - 1)
        index = assignment.Value(routing.NextVar(index))
    return ordered


def optimize_cmm_feature_sequence(
    features: Sequence[Dict[str, Any]],
    start_pos: Sequence[float] = (0.0, 0.0, 100.0),
    start_angle: str = "A0B0",
    start_stylus: str = "DEFAULT",
    cost_model: Optional[CmmCostModel] = None,
    time_limit_s: int = 2,
) -> Dict[str, Any]:
    """Optimize CMM measurement order using OR-Tools with PH10 rotation, stylus swap, and Datum A->B->C rules."""
    n = len(features)
    model = cost_model or CmmCostModel()
    naive_indices = list(range(n))
    naive_cost_s, naive_angles, naive_styli = _evaluate_sequence_stats(
        features, naive_indices, start_pos, start_angle, start_stylus, model
    )

    if n <= 1 or not ORTOOLS_AVAILABLE:
        return {
            "ordered_indices": naive_indices,
            "ordered_features": list(features),
            "naive_cost_s": naive_cost_s,
            "optimized_cost_s": naive_cost_s,
            "time_saved_s": 0.0,
            "naive_angle_changes": naive_angles,
            "optimized_angle_changes": naive_angles,
            "naive_stylus_changes": naive_styli,
            "optimized_stylus_changes": naive_styli,
            "solver": "passthru",
        }

    depot_state = (
        (float(start_pos[0]), float(start_pos[1]), float(start_pos[2]) if len(start_pos) > 2 else 100.0),
        str(start_angle).strip().upper(),
        str(start_stylus).strip(),
    )
    feat_states = [(_feature_position(f), _feature_angle(f), _feature_stylus(f)) for f in features]
    tiers = [_datum_tier(f) for f in features]

    ordered = _solve_open_atsp_block([depot_state] + feat_states, model, time_limit_s, tiers=tiers)

    if ordered is None or len(ordered) != n:
        # Tier-by-tier solve guarantees feasible Datum A -> B -> C ordering even on constrained instances.
        tier_groups: Dict[int, List[int]] = {}
        for i, t_val in enumerate(tiers):
            tier_groups.setdefault(t_val, []).append(i)
        ordered = []
        cur_depot = depot_state
        for t_val in sorted(tier_groups.keys()):
            grp = tier_groups[t_val]
            sub_states = [cur_depot] + [feat_states[i] for i in grp]
            sub_order = _solve_open_atsp_block(sub_states, model, time_limit_s, tiers=None)
            if sub_order is None or len(sub_order) != len(grp):
                sub_order = list(range(len(grp)))
            for sub_idx in sub_order:
                orig_idx = grp[sub_idx]
                ordered.append(orig_idx)
                cur_depot = feat_states[orig_idx]

    opt_cost_s, opt_angles, opt_styli = _evaluate_sequence_stats(
        features, ordered, start_pos, start_angle, start_stylus, model
    )

    return {
        "ordered_indices": ordered,
        "ordered_features": [features[i] for i in ordered],
        "naive_cost_s": naive_cost_s,
        "optimized_cost_s": opt_cost_s,
        "time_saved_s": round(max(0.0, naive_cost_s - opt_cost_s), 4),
        "naive_angle_changes": naive_angles,
        "optimized_angle_changes": opt_angles,
        "naive_stylus_changes": naive_styli,
        "optimized_stylus_changes": opt_styli,
        "solver": "ortools_routing",
    }

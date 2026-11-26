from __future__ import annotations

import base64
import importlib.util
import math
import random
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

TRIMESH_AVAILABLE = importlib.util.find_spec("trimesh") is not None
FCL_AVAILABLE = importlib.util.find_spec("fcl") is not None
COAL_AVAILABLE = importlib.util.find_spec("coal") is not None


def get_collision_backend_info() -> Dict[str, Any]:
    return {
        "trimesh": TRIMESH_AVAILABLE,
        "python_fcl": FCL_AVAILABLE,
        "coal": COAL_AVAILABLE,
        "active_backend": "coal" if COAL_AVAILABLE else ("python-fcl" if FCL_AVAILABLE else "none"),
    }


def build_trimesh_from_cad_metadata(cad_metadata: Dict[str, Any]) -> Any:
    if not TRIMESH_AVAILABLE:
        raise RuntimeError("trimesh modülü kurulu değil.")
    import trimesh

    mesh_data = cad_metadata.get("mesh") or {}
    pos_b64 = mesh_data.get("positions_b64")
    idx_b64 = mesh_data.get("indices_b64")
    if not pos_b64 or not idx_b64:
        raise ValueError("CadMetadata geçerli positions_b64/indices_b64 mesh tamponu içermiyor.")

    positions = np.frombuffer(base64.b64decode(pos_b64), dtype=np.float32).reshape(-1, 3).astype(np.float64)
    indices = np.frombuffer(base64.b64decode(idx_b64), dtype=np.uint32).reshape(-1, 3).astype(np.int32)
    return trimesh.Trimesh(vertices=positions, faces=indices, process=False)


def build_trimesh_from_step(step_path: str) -> Any:
    from tools.extractor.brep_verifier import extract_cad_metadata_ocp

    meta = extract_cad_metadata_ocp(step_path)
    if not meta.get("success"):
        raise RuntimeError(meta.get("error") or f"STEP mesh üretilemedi: {step_path}")
    return build_trimesh_from_cad_metadata(meta)


def _batch_verify_standoff_pads(
    mesh: Any,
    candidates: List[Tuple[float, float]],
    pillar_r: float,
    min_up: float,
    up_axis: int,
    bottom_band_mm: float,
) -> List[Tuple[bool, float]]:
    if not candidates:
        return []

    u_idx, v_idx = (0, 2) if up_axis == 1 else (0, 1)
    offsets = [
        (0.0, 0.0),
        (0.7 * pillar_r, 0.0),
        (-0.7 * pillar_r, 0.0),
        (0.0, 0.7 * pillar_r),
        (0.0, -0.7 * pillar_r),
    ]
    ray_start_up = min_up - 5.0
    n_cands = len(candidates)
    n_rays_per = len(offsets)
    origins = np.zeros((n_cands * n_rays_per, 3), dtype=np.float64)
    dirs = np.zeros((n_cands * n_rays_per, 3), dtype=np.float64)
    dirs[:, up_axis] = 1.0

    for c_i, (cu, cv) in enumerate(candidates):
        for o_i, (du, dv) in enumerate(offsets):
            row = c_i * n_rays_per + o_i
            origins[row, u_idx] = cu + du
            origins[row, v_idx] = cv + dv
            origins[row, up_axis] = ray_start_up

    locs, idx_ray, _ = mesh.ray.intersects_location(origins, dirs, multiple_hits=False)
    hit_up_map: Dict[int, float] = {}
    for hit_pt, r_idx in zip(locs, idx_ray):
        h_val = float(hit_pt[up_axis])
        if h_val <= min_up + bottom_band_mm:
            hit_up_map[int(r_idx)] = h_val

    results: List[Tuple[bool, float]] = []
    for c_i in range(n_cands):
        base = c_i * n_rays_per
        center_hit = hit_up_map.get(base)
        if center_hit is None:
            results.append((False, min_up))
            continue
        ring_hits = sum(1 for o_i in range(1, n_rays_per) if (base + o_i) in hit_up_map)
        results.append((ring_hits >= 3, center_hit))
    return results


def compute_raycast_standoff_supports(
    mesh: Any,
    standoff_height: float = 20.0,
    holes: Optional[List[Dict[str, Any]]] = None,
    up_axis: int = 1,
    bottom_band_mm: float = 2.5,
    min_supports: int = 3,
) -> List[Dict[str, Any]]:
    if mesh is None or len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        return []

    bounds = np.asarray(mesh.bounds, dtype=np.float64)
    min_pt, max_pt = bounds[0], bounds[1]
    u_idx, v_idx = (0, 2) if up_axis == 1 else (0, 1)
    min_u, max_u = float(min_pt[u_idx]), float(max_pt[u_idx])
    min_v, max_v = float(min_pt[v_idx]), float(max_pt[v_idx])
    min_up = float(min_pt[up_axis])
    max_up = float(max_pt[up_axis])
    span_u = max(1.0, max_u - min_u)
    span_v = max(1.0, max_v - min_v)
    span_up = max(1.0, max_up - min_up)
    center_u = (min_u + max_u) * 0.5
    center_v = (min_v + max_v) * 0.5
    half_u = span_u * 0.5
    half_v = span_v * 0.5

    pillar_r = round(max(2.0, min(3.5, min(span_u, span_v) * 0.055)), 2)

    hole_list = holes or []

    def is_safe_from_holes(cu: float, cv: float) -> bool:
        for h in hole_list:
            norm = h.get("normal") or [0.0, 1.0, 0.0]
            if abs(float(norm[up_axis])) <= 0.5:
                continue
            hc = h.get("center") or [0.0, 0.0, 0.0]
            if float(hc[up_axis]) > min_up + span_up * 0.75:
                continue
            hr = float(h.get("radius") or (float(h.get("nominal_dimension") or 0.0) * 0.5))
            if math.hypot(cu - float(hc[u_idx]), cv - float(hc[v_idx])) < hr + pillar_r + 1.4:
                return False
        return True

    verts = np.asarray(mesh.vertices, dtype=np.float64)
    bot_mask = verts[:, up_axis] <= min_up + max(bottom_band_mm, 1.8)
    bot_verts = verts[bot_mask] if np.any(bot_mask) else verts

    aspect_diff = abs(span_u - span_v) / max(span_u, span_v, 1.0)
    corner_hits = [False, False, False, False]
    for pt in bot_verts:
        du = float(pt[u_idx]) - center_u
        dv = float(pt[v_idx]) - center_v
        if abs(du) > half_u * 0.58 and abs(dv) > half_v * 0.58:
            if du > 0 and dv > 0:
                corner_hits[0] = True
            elif du < 0 and dv > 0:
                corner_hits[1] = True
            elif du < 0 and dv < 0:
                corner_hits[2] = True
            elif du > 0 and dv < 0:
                corner_hits[3] = True

    is_rectangular = sum(corner_hits) >= 3 or aspect_diff > 0.14
    raw_targets: List[Tuple[float, float]] = []
    if is_rectangular:
        tu = max(pillar_r + 1.5, half_u * 0.55)
        tv = max(pillar_r + 1.5, half_v * 0.55)
        raw_targets = [
            (center_u + tu, center_v + tv),
            (center_u - tu, center_v + tv),
            (center_u - tu, center_v - tv),
            (center_u + tu, center_v - tv),
        ]
        if max(span_u, span_v) > 135.0:
            if span_u >= span_v:
                raw_targets.extend([(center_u, center_v + tv), (center_u, center_v - tv)])
            else:
                raw_targets.extend([(center_u + tu, center_v), (center_u - tu, center_v)])
    else:
        radii = np.hypot(bot_verts[:, u_idx] - center_u, bot_verts[:, v_idx] - center_v)
        max_r = float(np.max(radii)) if len(radii) > 0 else min(half_u, half_v) * 0.85
        ring_r = max(pillar_r + 2.0, max_r * 0.66)
        for ang in (math.pi / 3.0, math.pi, 5.0 * math.pi / 3.0):
            raw_targets.append((center_u + math.cos(ang) * ring_r, center_v + math.sin(ang) * ring_r))

    target_checks = _batch_verify_standoff_pads(mesh, raw_targets, pillar_r, min_up, up_axis, bottom_band_mm)

    solid_pool: Optional[List[Tuple[float, float, float]]] = None

    def get_solid_pool() -> List[Tuple[float, float, float]]:
        nonlocal solid_pool
        if solid_pool is not None:
            return solid_pool
        tri_centers = np.asarray(mesh.triangles_center, dtype=np.float64)
        bot_tris = tri_centers[tri_centers[:, up_axis] <= min_up + bottom_band_mm]
        pool_pts: List[Tuple[float, float]] = []
        for tc in bot_tris:
            cu, cv = float(tc[u_idx]), float(tc[v_idx])
            if is_safe_from_holes(cu, cv):
                pool_pts.append((cu, cv))

        grid_n = 9
        for iu in range(grid_n):
            fu = min_u + pillar_r + (span_u - 2.0 * pillar_r) * (iu / max(1, grid_n - 1))
            for iv in range(grid_n):
                fv = min_v + pillar_r + (span_v - 2.0 * pillar_r) * (iv / max(1, grid_n - 1))
                if is_safe_from_holes(fu, fv):
                    pool_pts.append((fu, fv))

        dedup: List[Tuple[float, float]] = []
        seen_cells = set()
        for pu, pv in pool_pts:
            cell = (round(pu / max(1.0, pillar_r)), round(pv / max(1.0, pillar_r)))
            if cell not in seen_cells:
                seen_cells.add(cell)
                dedup.append((pu, pv))
        dedup = dedup[:160]
        checks = _batch_verify_standoff_pads(mesh, dedup, pillar_r, min_up, up_axis, bottom_band_mm)
        solid_pool = [(pu, pv, hit_h) for (pu, pv), (ok, hit_h) in zip(dedup, checks) if ok]
        return solid_pool

    chosen: List[Tuple[float, float, float]] = []
    min_spacing = pillar_r * 2.5

    for (tu, tv), (ok, hit_h) in zip(raw_targets, target_checks):
        if ok and is_safe_from_holes(tu, tv):
            if all(math.hypot(tu - eu, tv - ev) >= min_spacing for eu, ev, _ in chosen):
                chosen.append((tu, tv, hit_h))
                continue

        pool = get_solid_pool()
        best_cand: Optional[Tuple[float, float, float]] = None
        best_dist = float("inf")
        for pu, pv, ph in pool:
            if any(math.hypot(pu - eu, pv - ev) < min_spacing for eu, ev, _ in chosen):
                continue
            d = math.hypot(pu - tu, pv - tv)
            if d < best_dist:
                best_dist = d
                best_cand = (pu, pv, ph)
        if best_cand is not None:
            chosen.append(best_cand)

    if len(chosen) < min_supports:
        pool = get_solid_pool()
        for pu, pv, ph in pool:
            if len(chosen) >= min_supports:
                break
            if all(math.hypot(pu - eu, pv - ev) >= min_spacing for eu, ev, _ in chosen):
                chosen.append((pu, pv, ph))

    supports: List[Dict[str, Any]] = []
    for su, sv, sh in chosen:
        if up_axis == 1:
            supports.append({
                "x": round(su, 2),
                "z": round(sv, 2),
                "radius": pillar_r,
                "height": standoff_height,
                "hit_height": round(sh, 4),
                "verified_solid": True,
            })
        else:
            supports.append({
                "x": round(su, 2),
                "y": round(sv, 2),
                "radius": pillar_r,
                "height": standoff_height,
                "hit_height": round(sh, 4),
                "verified_solid": True,
            })
    return supports


@dataclass
class ProbeAssemblySpec:
    tip_radius: float = 1.0
    stem_radius: float = 0.6
    stem_length: float = 25.0
    head_radius: float = 12.5
    head_length: float = 60.0


def parse_ph10_direction(ph10_angle: str) -> np.ndarray:
    m = re.match(r"^\s*A([-+]?\d+(?:\.\d+)?)\s*B([-+]?\d+(?:\.\d+)?)\s*$", ph10_angle or "", re.IGNORECASE)
    if not m:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    a_rad = math.radians(float(m.group(1)))
    b_rad = math.radians(float(m.group(2)))
    vec = np.array([
        math.sin(a_rad) * math.cos(b_rad),
        math.sin(a_rad) * math.sin(b_rad),
        math.cos(a_rad),
    ], dtype=np.float64)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-9 else np.array([0.0, 0.0, 1.0], dtype=np.float64)


def _rotation_from_z_to(axis: np.ndarray) -> np.ndarray:
    z_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    target = np.asarray(axis, dtype=np.float64)
    norm = float(np.linalg.norm(target))
    if norm < 1e-9:
        return np.eye(3, dtype=np.float64)
    target = target / norm
    dot = float(np.clip(np.dot(z_axis, target), -1.0, 1.0))
    if dot > 1.0 - 1e-8:
        return np.eye(3, dtype=np.float64)
    if dot < -1.0 + 1e-8:
        return np.diag([1.0, -1.0, -1.0])
    v = np.cross(z_axis, target)
    s = float(np.linalg.norm(v))
    k = np.array([
        [0.0, -v[2], v[1]],
        [v[2], 0.0, -v[0]],
        [-v[1], v[0], 0.0],
    ], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + k + (k @ k) * ((1.0 - dot) / (s * s))


class CmmCollisionEngine:
    def __init__(
        self,
        part_mesh: Optional[Any] = None,
        fixture_obstacles: Optional[List[Dict[str, Any]]] = None,
        probe: Optional[ProbeAssemblySpec] = None,
    ) -> None:
        if not FCL_AVAILABLE:
            raise RuntimeError("python-fcl modülü kurulu değil.")
        import fcl

        self._fcl = fcl
        self.probe = probe or ProbeAssemblySpec()
        self.obstacles: List[Tuple[str, Any]] = []

        if part_mesh is not None and len(part_mesh.vertices) > 0 and len(part_mesh.faces) > 0:
            verts = np.asarray(part_mesh.vertices, dtype=np.float64)
            faces = np.asarray(part_mesh.faces, dtype=np.int32)
            bvh = fcl.BVHModel()
            bvh.beginModel(len(faces), len(verts))
            bvh.addSubModel(verts, faces)
            bvh.endModel()
            self.obstacles.append(("WORKPIECE", fcl.CollisionObject(bvh, fcl.Transform())))

        for idx, obs in enumerate(fixture_obstacles or []):
            name = str(obs.get("name") or f"FIXTURE_{idx + 1}")
            obs_type = str(obs.get("type") or "box").lower()
            if obs_type == "cylinder" and "center" in obs and "radius" in obs:
                c = np.asarray(obs["center"], dtype=np.float64)
                r = float(obs["radius"])
                h = float(obs.get("height", 20.0))
                geom = fcl.Cylinder(r, h)
                self.obstacles.append((name, fcl.CollisionObject(geom, fcl.Transform(c))))
            else:
                bmin = np.asarray(obs.get("min", [0.0, 0.0, 0.0]), dtype=np.float64)
                bmax = np.asarray(obs.get("max", [10.0, 10.0, 10.0]), dtype=np.float64)
                ext = np.maximum(0.01, bmax - bmin)
                center = (bmin + bmax) * 0.5
                geom = fcl.Box(float(ext[0]), float(ext[1]), float(ext[2]))
                self.obstacles.append((name, fcl.CollisionObject(geom, fcl.Transform(center))))

        self._tip_geom = fcl.Sphere(float(self.probe.tip_radius))
        self._stem_geom = fcl.Cylinder(float(self.probe.stem_radius), float(self.probe.stem_length))
        self._head_geom = fcl.Cylinder(float(self.probe.head_radius), float(self.probe.head_length))

    def _probe_parts(
        self,
        tip_pos: Sequence[float],
        ph10_angle: str = "A0B0",
        include_tip: bool = True,
    ) -> List[Tuple[str, Any]]:
        fcl = self._fcl
        tip = np.asarray(tip_pos, dtype=np.float64)
        axis = parse_ph10_direction(ph10_angle)
        rot = _rotation_from_z_to(axis)

        stem_center = tip + axis * (self.probe.tip_radius + self.probe.stem_length * 0.5)
        head_center = tip + axis * (self.probe.tip_radius + self.probe.stem_length + self.probe.head_length * 0.5)

        parts: List[Tuple[str, Any]] = []
        if include_tip:
            parts.append(("tip", fcl.CollisionObject(self._tip_geom, fcl.Transform(tip))))
        parts.append(("stem", fcl.CollisionObject(self._stem_geom, fcl.Transform(rot, stem_center))))
        parts.append(("head", fcl.CollisionObject(self._head_geom, fcl.Transform(rot, head_center))))
        return parts

    def check_probe_collision(
        self,
        tip_pos: Sequence[float],
        ph10_angle: str = "A0B0",
        safety_margin: float = 0.5,
        include_tip: bool = True,
    ) -> Dict[str, Any]:
        if not self.obstacles:
            return {
                "collides": False,
                "min_distance_mm": float("inf"),
                "colliding_part": None,
                "obstacle": None,
            }

        fcl = self._fcl
        parts = self._probe_parts(tip_pos, ph10_angle=ph10_angle, include_tip=include_tip)
        min_dist = float("inf")
        closest_part: Optional[str] = None
        closest_obs: Optional[str] = None

        dist_req = fcl.DistanceRequest()
        col_req = fcl.CollisionRequest()

        for part_name, part_obj in parts:
            for obs_name, obs_obj in self.obstacles:
                d = float(fcl.distance(part_obj, obs_obj, dist_req))
                if d <= 0.0:
                    if fcl.collide(part_obj, obs_obj, col_req) > 0:
                        return {
                            "collides": True,
                            "min_distance_mm": 0.0,
                            "colliding_part": part_name,
                            "obstacle": obs_name,
                        }
                if d < min_dist:
                    min_dist = d
                    closest_part = part_name
                    closest_obs = obs_name

        collides = min_dist <= safety_margin
        return {
            "collides": collides,
            "min_distance_mm": round(min_dist, 4),
            "colliding_part": closest_part if collides else None,
            "obstacle": closest_obs if collides else None,
        }

    def check_segment_ccd(
        self,
        start_pos: Sequence[float],
        end_pos: Sequence[float],
        ph10_angle: str = "A0B0",
        safety_margin: float = 0.5,
        min_subdiv_mm: float = 0.25,
        include_tip: bool = True,
    ) -> Dict[str, Any]:
        if not self.obstacles:
            return {
                "collides": False,
                "min_distance_mm": float("inf"),
                "colliding_part": None,
                "obstacle": None,
                "hit_point": None,
            }

        p_start = np.asarray(start_pos, dtype=np.float64)
        p_end = np.asarray(end_pos, dtype=np.float64)

        for ep in (p_start, p_end):
            res = self.check_probe_collision(ep, ph10_angle=ph10_angle, safety_margin=safety_margin, include_tip=include_tip)
            if res["collides"]:
                return {
                    "collides": True,
                    "min_distance_mm": res["min_distance_mm"],
                    "colliding_part": res["colliding_part"],
                    "obstacle": res["obstacle"],
                    "hit_point": [round(float(x), 4) for x in ep],
                }

        min_dist_seen = float("inf")
        stack: List[Tuple[np.ndarray, np.ndarray]] = [(p_start, p_end)]
        while stack:
            a, b = stack.pop()
            seg_len = float(np.linalg.norm(b - a))
            mid = 0.5 * (a + b)
            res = self.check_probe_collision(mid, ph10_angle=ph10_angle, safety_margin=safety_margin, include_tip=include_tip)
            d = float(res["min_distance_mm"])
            if d < min_dist_seen:
                min_dist_seen = d
            if res["collides"]:
                return {
                    "collides": True,
                    "min_distance_mm": d,
                    "colliding_part": res["colliding_part"],
                    "obstacle": res["obstacle"],
                    "hit_point": [round(float(x), 4) for x in mid],
                }
            if d > 0.5 * seg_len + safety_margin:
                continue
            if seg_len > min_subdiv_mm:
                stack.append((a, mid))
                stack.append((mid, b))

        return {
            "collides": False,
            "min_distance_mm": round(min_dist_seen, 4),
            "colliding_part": None,
            "obstacle": None,
            "hit_point": None,
        }


def plan_rrt_star_path(
    engine: CmmCollisionEngine,
    start_pos: Sequence[float],
    goal_pos: Sequence[float],
    bounds_min: Sequence[float],
    bounds_max: Sequence[float],
    ph10_angle: str = "A0B0",
    safety_margin: float = 1.0,
    max_iterations: int = 350,
    step_size: float = 18.0,
    seed: int = 42,
) -> Dict[str, Any]:
    start = np.asarray(start_pos, dtype=np.float64)
    goal = np.asarray(goal_pos, dtype=np.float64)
    bmin = np.asarray(bounds_min, dtype=np.float64)
    bmax = np.asarray(bounds_max, dtype=np.float64)

    direct = engine.check_segment_ccd(start, goal, ph10_angle=ph10_angle, safety_margin=safety_margin)
    if not direct["collides"]:
        return {
            "success": True,
            "method": "DIRECT",
            "path": [start.tolist(), goal.tolist()],
        }

    roof_z = float(bmax[2])
    bridge_a = np.array([start[0], start[1], roof_z], dtype=np.float64)
    bridge_b = np.array([goal[0], goal[1], roof_z], dtype=np.float64)
    if (
        not engine.check_segment_ccd(start, bridge_a, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]
        and not engine.check_segment_ccd(bridge_a, bridge_b, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]
        and not engine.check_segment_ccd(bridge_b, goal, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]
    ):
        return {
            "success": True,
            "method": "SAFE_BRIDGE",
            "path": [start.tolist(), bridge_a.tolist(), bridge_b.tolist(), goal.tolist()],
        }

    rng = random.Random(seed)
    nodes: List[np.ndarray] = [start]
    parents: List[int] = [-1]
    costs: List[float] = [0.0]

    rewire_radius = step_size * 1.8
    best_goal_parent: Optional[int] = None
    best_goal_cost = float("inf")

    for _ in range(max_iterations):
        if rng.random() < 0.20:
            sample = goal.copy()
        else:
            sample = np.array([
                rng.uniform(float(bmin[0]), float(bmax[0])),
                rng.uniform(float(bmin[1]), float(bmax[1])),
                rng.uniform(float(bmin[2]), float(bmax[2])),
            ], dtype=np.float64)

        dists = [float(np.linalg.norm(n - sample)) for n in nodes]
        nearest_idx = int(np.argmin(dists))
        nearest_pt = nodes[nearest_idx]
        diff = sample - nearest_pt
        d_norm = float(np.linalg.norm(diff))
        if d_norm < 1e-6:
            continue
        new_pt = sample if d_norm <= step_size else nearest_pt + (diff / d_norm) * step_size

        if engine.check_segment_ccd(nearest_pt, new_pt, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]:
            continue

        near_indices = [idx for idx, n in enumerate(nodes) if float(np.linalg.norm(n - new_pt)) <= rewire_radius]
        best_parent = nearest_idx
        best_cost = costs[nearest_idx] + float(np.linalg.norm(new_pt - nearest_pt))

        for n_idx in near_indices:
            cand_cost = costs[n_idx] + float(np.linalg.norm(new_pt - nodes[n_idx]))
            if cand_cost < best_cost:
                if not engine.check_segment_ccd(nodes[n_idx], new_pt, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]:
                    best_parent = n_idx
                    best_cost = cand_cost

        new_idx = len(nodes)
        nodes.append(new_pt)
        parents.append(best_parent)
        costs.append(best_cost)

        for n_idx in near_indices:
            if n_idx == best_parent:
                continue
            rewire_cost = best_cost + float(np.linalg.norm(nodes[n_idx] - new_pt))
            if rewire_cost < costs[n_idx]:
                if not engine.check_segment_ccd(new_pt, nodes[n_idx], ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]:
                    parents[n_idx] = new_idx
                    costs[n_idx] = rewire_cost

        d_goal = float(np.linalg.norm(goal - new_pt))
        if d_goal <= step_size * 2.5:
            cand_goal_cost = best_cost + d_goal
            if cand_goal_cost < best_goal_cost:
                if not engine.check_segment_ccd(new_pt, goal, ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]:
                    best_goal_parent = new_idx
                    best_goal_cost = cand_goal_cost

    if best_goal_parent is None:
        return {"success": False, "method": "FAILED", "path": []}

    raw_path: List[np.ndarray] = [goal]
    cur = best_goal_parent
    while cur != -1:
        raw_path.append(nodes[cur])
        cur = parents[cur]
    raw_path.reverse()

    smoothed: List[np.ndarray] = [raw_path[0]]
    i = 0
    while i < len(raw_path) - 1:
        furthest = i + 1
        for j in range(len(raw_path) - 1, i + 1, -1):
            if not engine.check_segment_ccd(raw_path[i], raw_path[j], ph10_angle=ph10_angle, safety_margin=safety_margin)["collides"]:
                furthest = j
                break
        smoothed.append(raw_path[furthest])
        i = furthest

    return {
        "success": True,
        "method": "RRT_STAR",
        "path": [[round(float(v), 4) for v in pt] for pt in smoothed],
    }

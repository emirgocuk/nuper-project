from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from tools.extractor.brep_verifier import _load_step_shape_build123d

SURFACE_TYPE_IDS = {
    "PLANE": 1,
    "CYLINDER": 2,
    "CONE": 3,
    "SPHERE": 4,
    "TORUS": 5,
    "BSPLINE": 6,
    "BEZIER": 7,
    "OTHER": 8,
}

EDGE_TYPE_IDS = {
    "LINE": 1,
    "CIRCLE": 2,
    "ELLIPSE": 3,
    "BSPLINE": 4,
    "OTHER": 5,
}

CONVEXITY_IDS = {
    "CONVEX": 1,
    "CONCAVE": -1,
    "SMOOTH": 0,
}


def detect_analysis_situs_cli() -> Optional[str]:
    env_cli = os.environ.get("ANALYSIS_SITUS_CLI")
    if env_cli and os.path.exists(env_cli):
        return env_cli
    for cand in ("asiExe", "asiExe.exe"):
        found = shutil.which(cand)
        if found:
            return found
    return None


def _dot(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _classify_edge_convexity(
    face_a: Any,
    face_b: Any,
    edge: Any,
    centroid_a: Tuple[float, float, float],
    centroid_b: Tuple[float, float, float],
) -> Tuple[str, float]:
    try:
        mid_pt = edge.position_at(0.5)
        na_vec = face_a.normal_at(mid_pt)
        nb_vec = face_b.normal_at(mid_pt)
        na = (float(na_vec.X), float(na_vec.Y), float(na_vec.Z))
        nb = (float(nb_vec.X), float(nb_vec.Y), float(nb_vec.Z))

        dot_n = max(-1.0, min(1.0, _dot(na, nb)))
        angle_deg = round(math.degrees(math.acos(dot_n)), 3)
        if angle_deg < 3.0:
            return "SMOOTH", angle_deg

        v_ab = (
            centroid_b[0] - centroid_a[0],
            centroid_b[1] - centroid_a[1],
            centroid_b[2] - centroid_a[2],
        )
        sign = _dot(na, v_ab)
        if sign < -1e-4:
            return "CONVEX", angle_deg
        if sign > 1e-4:
            return "CONCAVE", angle_deg
        return "SMOOTH", angle_deg
    except Exception:
        return "SMOOTH", 0.0


def extract_aag_from_step(step_path: str) -> Dict[str, Any]:
    if not os.path.exists(step_path):
        return {"success": False, "error": f"STEP dosyası bulunamadı: {step_path}"}

    from build123d import CenterOf, GeomType

    shape = _load_step_shape_build123d(step_path)
    faces = list(shape.faces())
    if not faces:
        return {"success": False, "error": "STEP dosyası B-Rep yüzeyi içermiyor."}

    nodes: List[Dict[str, Any]] = []
    centroids: List[Tuple[float, float, float]] = []
    edge_map: Dict[Any, List[Tuple[int, Any]]] = defaultdict(list)

    for idx, face in enumerate(faces):
        g_name = str(face.geom_type.name if hasattr(face.geom_type, "name") else face.geom_type).upper()
        try:
            c_pt = face.center(CenterOf.MASS)
        except Exception:
            c_pt = face.center()
        centroid = (round(float(c_pt.X), 4), round(float(c_pt.Y), 4), round(float(c_pt.Z), 4))
        centroids.append(centroid)

        try:
            n_pt = face.normal_at(c_pt)
            normal = (round(float(n_pt.X), 4), round(float(n_pt.Y), 4), round(float(n_pt.Z), 4))
        except Exception:
            normal = (0.0, 0.0, 1.0)

        radius = 0.0
        is_internal = False
        if face.geom_type == GeomType.CYLINDER:
            adaptor = BRepAdaptor_Surface(face.wrapped, True)
            cyl = adaptor.Cylinder()
            radius = round(float(cyl.Radius()), 4)
            loc_p = cyl.Location()
            ax_d = cyl.Axis().Direction()
            try:
                sp = face.position_at(0.5, 0.5)
                sn = face.normal_at(sp)
                dv = (float(sp.X) - float(loc_p.X()), float(sp.Y) - float(loc_p.Y()), float(sp.Z) - float(loc_p.Z()))
                ax_u = (float(ax_d.X()), float(ax_d.Y()), float(ax_d.Z()))
                proj = _dot(dv, ax_u)
                r_vec = (dv[0] - proj * ax_u[0], dv[1] - proj * ax_u[1], dv[2] - proj * ax_u[2])
                is_internal = _dot((float(sn.X), float(sn.Y), float(sn.Z)), r_vec) < 0.0
            except Exception:
                is_internal = face.wrapped.Orientation() == TopAbs_REVERSED
        elif face.geom_type == GeomType.SPHERE:
            radius = round(float(BRepAdaptor_Surface(face.wrapped, True).Sphere().Radius()), 4)
        elif face.geom_type == GeomType.TORUS:
            radius = round(float(BRepAdaptor_Surface(face.wrapped, True).Torus().MinorRadius()), 4)

        bb = face.bounding_box()
        face_bbox = [
            round(float(bb.min.X), 4), round(float(bb.min.Y), 4), round(float(bb.min.Z), 4),
            round(float(bb.max.X), 4), round(float(bb.max.Y), 4), round(float(bb.max.Z), 4),
        ]
        nodes.append({
            "face_id": idx,
            "surface_type": g_name if g_name in SURFACE_TYPE_IDS else "OTHER",
            "area": round(float(face.area), 4),
            "centroid": list(centroid),
            "normal": list(normal),
            "radius": radius,
            "is_internal": is_internal,
            "face_bbox": face_bbox,
        })

        for edge in face.edges():
            edge_map[edge.wrapped.TShape()].append((idx, edge))

    edges: List[Dict[str, Any]] = []
    seen_pairs = set()
    for incident in edge_map.values():
        if len(incident) < 2:
            continue
        for i in range(len(incident)):
            for j in range(i + 1, len(incident)):
                fa_idx, edge_obj = incident[i]
                fb_idx, _ = incident[j]
                if fa_idx == fb_idx:
                    continue
                pair_key = (min(fa_idx, fb_idx), max(fa_idx, fb_idx), edge_obj.wrapped.TShape())
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)

                etype = str(edge_obj.geom_type.name if hasattr(edge_obj.geom_type, "name") else edge_obj.geom_type).upper()
                convexity, dihedral = _classify_edge_convexity(
                    faces[fa_idx], faces[fb_idx], edge_obj, centroids[fa_idx], centroids[fb_idx]
                )
                edges.append({
                    "source": fa_idx,
                    "target": fb_idx,
                    "edge_type": etype if etype in EDGE_TYPE_IDS else "OTHER",
                    "edge_length": round(float(edge_obj.length), 4),
                    "convexity": convexity,
                    "dihedral_angle_deg": dihedral,
                })

    summary = {
        "face_count": len(nodes),
        "edge_count": len(edges),
        "plane_count": sum(1 for n in nodes if n["surface_type"] == "PLANE"),
        "hole_count": sum(1 for n in nodes if n["surface_type"] == "CYLINDER" and n["is_internal"]),
        "boss_count": sum(1 for n in nodes if n["surface_type"] == "CYLINDER" and not n["is_internal"]),
        "convex_edge_count": sum(1 for e in edges if e["convexity"] == "CONVEX"),
        "concave_edge_count": sum(1 for e in edges if e["convexity"] == "CONCAVE"),
    }

    return {
        "success": True,
        "backend": "build123d_aag",
        "file_path": os.path.abspath(step_path),
        "nodes": nodes,
        "edges": edges,
        "feature_summary": summary,
    }


def export_aagnet_graph_tensors(aag: Dict[str, Any]) -> Dict[str, Any]:
    nodes = aag.get("nodes", [])
    edges = aag.get("edges", [])
    degrees = [0] * len(nodes)
    for e in edges:
        degrees[e["source"]] += 1
        degrees[e["target"]] += 1

    node_features: List[List[float]] = []
    for n in nodes:
        bb = n.get("face_bbox", [0.0] * 6)
        diag = math.sqrt(
            (bb[3] - bb[0]) ** 2 + (bb[4] - bb[1]) ** 2 + (bb[5] - bb[2]) ** 2
        )
        norm = n.get("normal", [0.0, 0.0, 1.0])
        node_features.append([
            float(SURFACE_TYPE_IDS.get(n.get("surface_type", "OTHER"), 8)),
            float(n.get("area", 0.0)),
            float(norm[0]),
            float(norm[1]),
            float(norm[2]),
            float(n.get("radius", 0.0)),
            1.0 if n.get("is_internal") else 0.0,
            round(diag, 4),
            float(degrees[n["face_id"]]),
        ])

    src_list: List[int] = []
    dst_list: List[int] = []
    edge_attrs: List[List[float]] = []
    for e in edges:
        et_id = float(EDGE_TYPE_IDS.get(e.get("edge_type", "OTHER"), 5))
        el = float(e.get("edge_length", 0.0))
        cv = float(CONVEXITY_IDS.get(e.get("convexity", "SMOOTH"), 0))
        src_list.extend([e["source"], e["target"]])
        dst_list.extend([e["target"], e["source"]])
        edge_attrs.append([et_id, el, cv])
        edge_attrs.append([et_id, el, cv])

    return {
        "node_features": node_features,
        "edge_index": [src_list, dst_list],
        "edge_attributes": edge_attrs,
        "num_nodes": len(node_features),
        "num_directed_edges": len(src_list),
    }


def run_analysis_situs_recognition(
    step_path: str,
    output_json_path: Optional[str] = None,
) -> Dict[str, Any]:
    cli = detect_analysis_situs_cli()
    if cli and os.path.exists(step_path):
        try:
            target_json = output_json_path or f"{step_path}.aag.json"
            proc = subprocess.run(
                [cli, "-step", step_path, "-json", target_json],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0 and os.path.exists(target_json):
                with open(target_json, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return {"success": True, "backend": "analysis_situs_cli", "data": data}
        except Exception:
            pass

    aag = extract_aag_from_step(step_path)
    if output_json_path and aag.get("success"):
        with open(output_json_path, "w", encoding="utf-8") as f:
            json.dump(aag, f, ensure_ascii=False, indent=2)
    return aag

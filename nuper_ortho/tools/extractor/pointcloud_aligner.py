import importlib.util
import os
import shutil
import tempfile
from typing import Any, Dict, List
import numpy as np

OPEN3D_AVAILABLE: bool = importlib.util.find_spec("open3d") is not None


def _ensure_open3d() -> Any:
    if not OPEN3D_AVAILABLE:
        raise ImportError("open3d is not installed")
    import open3d as o3d

    return o3d


def load_point_cloud(file_path: str) -> np.ndarray:
    """Load a .ply/.pcd/.xyz/.pts point cloud into an (N, 3) float64 array."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Point cloud file not found: {file_path}")
    o3d = _ensure_open3d()

    is_ascii = all(ord(ch) < 128 for ch in file_path)
    if is_ascii:
        pcd = o3d.io.read_point_cloud(file_path)
    else:
        ext = os.path.splitext(file_path)[1] or ".ply"
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = os.path.join(tmp_dir, f"scan_input{ext}")
            shutil.copy2(file_path, tmp_path)
            pcd = o3d.io.read_point_cloud(tmp_path)

    pts = np.asarray(pcd.points, dtype=np.float64)
    if pts.size == 0:
        raise ValueError(f"Point cloud is empty or unreadable: {file_path}")
    return pts


def preprocess_point_cloud(
    points: np.ndarray,
    voxel_size: float = 0.5,
    nb_neighbors: int = 20,
    std_ratio: float = 2.0,
) -> Dict[str, Any]:
    """Voxel-downsample, denoise statistical outliers, and estimate point cloud normals."""
    o3d = _ensure_open3d()
    pts_in = np.asarray(points, dtype=np.float64)
    input_count = int(len(pts_in))
    if input_count == 0:
        return {
            "points": np.empty((0, 3), dtype=np.float64),
            "normals": np.empty((0, 3), dtype=np.float64),
            "input_count": 0,
            "output_count": 0,
            "removed_outliers": 0,
        }

    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(pts_in)

    if voxel_size > 0.0:
        pcd = pcd.voxel_down_sample(float(voxel_size))

    before_denoise = len(pcd.points)
    if before_denoise > max(nb_neighbors, 3):
        pcd, _ = pcd.remove_statistical_outlier(nb_neighbors=int(nb_neighbors), std_ratio=float(std_ratio))
    after_denoise = len(pcd.points)

    normal_radius = max(float(voxel_size) * 2.5, 1.0)
    pcd.estimate_normals(
        search_param=o3d.geometry.KDTreeSearchParamHybrid(radius=normal_radius, max_nn=30)
    )

    return {
        "points": np.asarray(pcd.points, dtype=np.float64),
        "normals": np.asarray(pcd.normals, dtype=np.float64),
        "input_count": input_count,
        "output_count": int(after_denoise),
        "removed_outliers": int(before_denoise - after_denoise),
    }


def _build_fpfh_downsampled(o3d: Any, points: np.ndarray, voxel_size: float) -> Any:
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(points)
    if voxel_size > 0.0:
        pcd = pcd.voxel_down_sample(float(voxel_size))
    normal_radius = max(float(voxel_size) * 2.5, 1.0)
    pcd.estimate_normals(
        o3d.geometry.KDTreeSearchParamHybrid(radius=normal_radius, max_nn=30)
    )
    fpfh_radius = max(float(voxel_size) * 5.0, 2.0)
    fpfh = o3d.pipelines.registration.compute_fpfh_feature(
        pcd,
        o3d.geometry.KDTreeSearchParamHybrid(radius=fpfh_radius, max_nn=100),
    )
    return pcd, fpfh


def align_scan_to_cad_icp(
    scan_points: np.ndarray,
    cad_points: np.ndarray,
    voxel_size: float = 1.0,
    max_correspondence_distance: float = 2.5,
    use_fpfh_global_init: bool = True,
) -> Dict[str, Any]:
    """Align a raw 3D scan to nominal CAD surface samples using FPFH RANSAC + Point-to-Plane ICP."""
    o3d = _ensure_open3d()
    src_pts = np.asarray(scan_points, dtype=np.float64)
    dst_pts = np.asarray(cad_points, dtype=np.float64)
    if len(src_pts) < 3 or len(dst_pts) < 3:
        return {"success": False, "error": "ICP hizalama için en az 3 nokta gereklidir."}

    src_pcd = o3d.geometry.PointCloud()
    src_pcd.points = o3d.utility.Vector3dVector(src_pts)
    dst_pcd = o3d.geometry.PointCloud()
    dst_pcd.points = o3d.utility.Vector3dVector(dst_pts)

    normal_radius = max(float(voxel_size) * 2.5, 1.0)
    src_pcd.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=normal_radius, max_nn=30))
    dst_pcd.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=normal_radius, max_nn=30))

    init_transform = np.eye(4, dtype=np.float64)
    if use_fpfh_global_init:
        src_down, src_fpfh = _build_fpfh_downsampled(o3d, src_pts, voxel_size)
        dst_down, dst_fpfh = _build_fpfh_downsampled(o3d, dst_pts, voxel_size)
        dist_thresh = max(float(voxel_size) * 1.5, 0.5)
        ransac_res = o3d.pipelines.registration.registration_ransac_based_on_feature_matching(
            src_down,
            dst_down,
            src_fpfh,
            dst_fpfh,
            mutual_filter=True,
            max_correspondence_distance=dist_thresh,
            estimation_method=o3d.pipelines.registration.TransformationEstimationPointToPoint(False),
            ransac_n=3,
            checkers=[
                o3d.pipelines.registration.CorrespondenceCheckerBasedOnEdgeLength(0.9),
                o3d.pipelines.registration.CorrespondenceCheckerBasedOnDistance(dist_thresh),
            ],
            criteria=o3d.pipelines.registration.RANSACConvergenceCriteria(100000, 0.999),
        )
        if float(ransac_res.fitness) > 0.0:
            init_transform = np.asarray(ransac_res.transformation, dtype=np.float64)

    reg = o3d.pipelines.registration.registration_icp(
        src_pcd,
        dst_pcd,
        float(max_correspondence_distance),
        init_transform,
        o3d.pipelines.registration.TransformationEstimationPointToPlane(),
    )

    transform = np.asarray(reg.transformation, dtype=np.float64)
    aligned = (src_pts @ transform[:3, :3].T) + transform[:3, 3]

    return {
        "success": True,
        "transformation": [[round(float(v), 8) for v in row] for row in transform.tolist()],
        "fitness": round(float(reg.fitness), 6),
        "inlier_rmse": round(float(reg.inlier_rmse), 6),
        "aligned_points": aligned,
        "method": "OPEN3D_FPFH_ICP" if use_fpfh_global_init else "OPEN3D_ICP",
    }


def compute_scan_to_mesh_deviations(
    scan_points: np.ndarray,
    mesh_vertices: np.ndarray,
    mesh_faces: np.ndarray,
    tolerance_band: float = 0.05,
) -> Dict[str, Any]:
    """Compute signed closest-surface deviations from 3D scan points to a triangle mesh via Open3D BVH."""
    o3d = _ensure_open3d()
    pts = np.asarray(scan_points, dtype=np.float32)
    verts = np.asarray(mesh_vertices, dtype=np.float32)
    faces = np.asarray(mesh_faces, dtype=np.uint32)

    if len(pts) == 0 or len(verts) == 0 or len(faces) == 0:
        return {
            "point_count": 0,
            "min_deviation": 0.0,
            "max_deviation": 0.0,
            "mean_deviation": 0.0,
            "rms_deviation": 0.0,
            "in_tolerance_pct": 100.0,
            "deviations": [],
        }

    t_mesh = o3d.t.geometry.TriangleMesh()
    t_mesh.vertex.positions = o3d.core.Tensor(verts)
    t_mesh.triangle.indices = o3d.core.Tensor(faces)

    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(t_mesh)

    ans = scene.compute_closest_points(o3d.core.Tensor(pts))
    closest_pts = ans["points"].numpy()
    prim_ids = ans["primitive_ids"].numpy()

    v0 = verts[faces[prim_ids, 0]]
    v1 = verts[faces[prim_ids, 1]]
    v2 = verts[faces[prim_ids, 2]]
    face_normals = np.cross(v1 - v0, v2 - v0).astype(np.float64)
    normal_lens = np.linalg.norm(face_normals, axis=1, keepdims=True)
    valid_norm = normal_lens[:, 0] > 1e-12
    safe_lens = np.where(normal_lens > 1e-12, normal_lens, 1.0)
    unit_normals = face_normals / safe_lens

    deltas = pts.astype(np.float64) - closest_pts.astype(np.float64)
    raw_dists = np.linalg.norm(deltas, axis=1)
    dots = np.sum(deltas * unit_normals, axis=1)
    signed_devs = np.where(valid_norm & (np.abs(dots) > 1e-12), dots, raw_dists)

    tol = abs(float(tolerance_band))
    in_tol_pct = 100.0 * float(np.sum(np.abs(signed_devs) <= tol + 1e-9)) / len(signed_devs)
    rms_dev = float(np.sqrt(np.mean(signed_devs ** 2)))

    return {
        "point_count": int(len(signed_devs)),
        "min_deviation": round(float(np.min(signed_devs)), 6),
        "max_deviation": round(float(np.max(signed_devs)), 6),
        "mean_deviation": round(float(np.mean(signed_devs)), 6),
        "rms_deviation": round(rms_dev, 6),
        "in_tolerance_pct": round(in_tol_pct, 2),
        "deviations": [round(float(d), 6) for d in signed_devs.tolist()],
    }

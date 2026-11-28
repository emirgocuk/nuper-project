import math
import numpy as np
import pytest

from tools.extractor.pointcloud_aligner import (
    OPEN3D_AVAILABLE,
    align_scan_to_cad_icp,
    compute_scan_to_mesh_deviations,
    load_point_cloud,
    preprocess_point_cloud,
)


def _sample_l_bracket_points() -> np.ndarray:
    pts = []
    for x in np.linspace(0.0, 40.0, 14):
        for y in np.linspace(0.0, 20.0, 8):
            pts.append([x, y, 0.0])
    for x in np.linspace(0.0, 10.0, 6):
        for y in np.linspace(0.0, 20.0, 8):
            for z in np.linspace(1.0, 30.0, 10):
                pts.append([x, y, z])
    return np.array(pts, dtype=np.float64)


def test_open3d_load_and_preprocess_point_cloud(tmp_path):
    assert OPEN3D_AVAILABLE is True
    import open3d as o3d

    rng = np.random.default_rng(42)
    x = rng.uniform(0.0, 20.0, 250)
    y = rng.uniform(0.0, 20.0, 250)
    z = rng.normal(0.0, 0.01, 250)
    inliers = np.column_stack([x, y, z])
    outliers = np.array(
        [
            [100.0, 100.0, 80.0],
            [-60.0, -50.0, 45.0],
            [70.0, -40.0, -60.0],
            [10.0, 10.0, 120.0],
            [-90.0, 80.0, -90.0],
        ],
        dtype=np.float64,
    )
    all_pts = np.vstack([inliers, outliers])

    ply_path = tmp_path / "tarama_bulutu_öç.ply"
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(all_pts)
    o3d.io.write_point_cloud(str(ply_path), pcd)

    loaded = load_point_cloud(str(ply_path))
    assert loaded.shape == all_pts.shape

    clean = preprocess_point_cloud(loaded, voxel_size=0.0, nb_neighbors=15, std_ratio=2.0)
    assert clean["removed_outliers"] >= 5
    assert clean["normals"].shape == clean["points"].shape
    assert np.max(np.abs(clean["points"][:, 2])) < 1.0


def test_open3d_icp_recovers_rigid_transform():
    cad_pts = _sample_l_bracket_points()

    rz = math.radians(10.0)
    rx = math.radians(5.0)
    rot_z = np.array([[math.cos(rz), -math.sin(rz), 0.0], [math.sin(rz), math.cos(rz), 0.0], [0.0, 0.0, 1.0]])
    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(rx), -math.sin(rx)], [0.0, math.sin(rx), math.cos(rx)]])
    rot = rot_z @ rot_x
    trans = np.array([3.5, -2.0, 1.5])
    scan_pts = (cad_pts @ rot.T) + trans

    res = align_scan_to_cad_icp(
        scan_pts,
        cad_pts,
        voxel_size=2.0,
        max_correspondence_distance=8.0,
        use_fpfh_global_init=True,
    )
    assert res["success"] is True
    assert res["method"] == "OPEN3D_FPFH_ICP"
    assert res["inlier_rmse"] < 0.05
    assert res["fitness"] > 0.9

    aligned = res["aligned_points"]
    mean_err = float(np.mean(np.linalg.norm(aligned - cad_pts, axis=1)))
    assert mean_err < 0.05


def test_open3d_scan_to_mesh_signed_deviations():
    import trimesh

    box = trimesh.creation.box(extents=[20.0, 20.0, 20.0])
    scan_pts = np.array(
        [
            [0.0, 0.0, 10.03],
            [2.0, -3.0, 10.02],
            [0.0, 0.0, -9.98],
            [-4.0, 4.0, -10.00],
        ],
        dtype=np.float64,
    )

    res = compute_scan_to_mesh_deviations(
        scan_pts,
        np.asarray(box.vertices, dtype=np.float32),
        np.asarray(box.faces, dtype=np.uint32),
        tolerance_band=0.05,
    )
    assert res["point_count"] == 4
    assert math.isclose(res["max_deviation"], 0.03, abs_tol=1e-4)
    assert math.isclose(res["min_deviation"], -0.02, abs_tol=1e-4)
    assert math.isclose(res["in_tolerance_pct"], 100.0, abs_tol=1e-3)

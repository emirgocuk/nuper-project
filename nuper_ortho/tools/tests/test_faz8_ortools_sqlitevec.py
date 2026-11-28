from tools.extractor.route_optimizer import ORTOOLS_AVAILABLE, optimize_cmm_feature_sequence
from tools.extractor.similarity_engine import (
    SQLITE_VEC_AVAILABLE,
    PartSetupDatabase,
    extract_aag_embedding_vector,
)
from tools.inspection_planner import generate_cmm_waypoints


def test_ortools_minimizes_ph10_angle_and_stylus_changes():
    assert ORTOOLS_AVAILABLE is True
    features = [
        {"id": "f1", "center": [10.0, 10.0, 20.0], "ph10_angle": "A0B0", "recommended_stylus": "D3_L50"},
        {"id": "f2", "center": [15.0, 12.0, 20.0], "ph10_angle": "A90B0", "recommended_stylus": "D2_L30"},
        {"id": "f3", "center": [80.0, 10.0, 20.0], "ph10_angle": "A0B0", "recommended_stylus": "D3_L50"},
        {"id": "f4", "center": [85.0, 15.0, 20.0], "ph10_angle": "A90B180", "recommended_stylus": "D2_L30"},
        {"id": "f5", "center": [20.0, 80.0, 20.0], "ph10_angle": "A90B0", "recommended_stylus": "D2_L30"},
        {"id": "f6", "center": [75.0, 80.0, 20.0], "ph10_angle": "A90B180", "recommended_stylus": "D2_L30"},
    ]

    res = optimize_cmm_feature_sequence(
        features,
        start_pos=(0.0, 0.0, 80.0),
        start_angle="A0B0",
        start_stylus="D3_L50",
    )
    assert res["solver"] == "ortools_routing"
    assert len(res["ordered_indices"]) == len(features)
    assert res["optimized_angle_changes"] < res["naive_angle_changes"]
    assert res["optimized_stylus_changes"] <= res["naive_stylus_changes"]
    assert res["optimized_cost_s"] < res["naive_cost_s"]
    assert res["time_saved_s"] > 5.0


def test_ortools_enforces_datum_abc_precedence():
    features = [
        {"id": "feat_reg_1", "center": [1.0, 1.0, 20.0], "ph10_angle": "A0B0"},
        {"id": "datum_c", "center": [90.0, 90.0, 20.0], "ph10_angle": "A90B90", "datum_label": "C"},
        {"id": "feat_reg_2", "center": [2.0, 2.0, 20.0], "ph10_angle": "A0B0"},
        {"id": "datum_b", "center": [50.0, 10.0, 20.0], "ph10_angle": "A90B0", "datum_label": "B"},
        {"id": "datum_a", "center": [10.0, 50.0, 20.0], "ph10_angle": "A0B0", "datum_label": "A"},
    ]

    res = optimize_cmm_feature_sequence(features, start_pos=(0.0, 0.0, 80.0), start_angle="A0B0")
    ordered_ids = [f["id"] for f in res["ordered_features"]]
    idx_a = ordered_ids.index("datum_a")
    idx_b = ordered_ids.index("datum_b")
    idx_c = ordered_ids.index("datum_c")
    idx_r1 = ordered_ids.index("feat_reg_1")
    idx_r2 = ordered_ids.index("feat_reg_2")

    assert idx_a < idx_b < idx_c < idx_r1
    assert idx_c < idx_r2


def test_inspection_planner_uses_ortools_route_optimization():
    features = [
        {"id": "h1", "feature_type": "PLANE", "center": [10.0, 10.0, 20.0], "ph10_angle": "A0B0"},
        {"id": "h2", "feature_type": "PLANE", "center": [12.0, 10.0, 20.0], "ph10_angle": "A90B0"},
        {"id": "h3", "feature_type": "PLANE", "center": [80.0, 10.0, 20.0], "ph10_angle": "A0B0"},
        {"id": "h4", "feature_type": "PLANE", "center": [82.0, 10.0, 20.0], "ph10_angle": "A90B0"},
    ]
    bbox = {"min": [0.0, 0.0, 0.0], "max": [100.0, 100.0, 30.0]}

    naive_wps = generate_cmm_waypoints(features, bbox, optimize_route=False)
    opt_wps = generate_cmm_waypoints(features, bbox, optimize_route=True)

    naive_rotations = sum(1 for wp in naive_wps if wp["sub_phase"] == "HEAD_ROTATION")
    opt_rotations = sum(1 for wp in opt_wps if wp["sub_phase"] == "HEAD_ROTATION")
    assert opt_rotations < naive_rotations
    assert opt_rotations == 1


def test_sqlite_vec_knn_embedding_search():
    assert SQLITE_VEC_AVAILABLE is True

    plate_aag = {
        "nodes": [
            {"surface_type": "PLANE", "area": 1000.0},
            {"surface_type": "PLANE", "area": 1000.0},
            {"surface_type": "CYLINDER", "area": 150.0},
            {"surface_type": "CYLINDER", "area": 150.0},
        ],
        "edges": [
            {"convexity": "CONVEX", "dihedral_angle_deg": 90.0},
            {"convexity": "CONCAVE", "dihedral_angle_deg": 90.0},
        ],
    }
    shaft_aag = {
        "nodes": [
            {"surface_type": "CYLINDER", "area": 800.0},
            {"surface_type": "CYLINDER", "area": 400.0},
            {"surface_type": "CONE", "area": 120.0},
            {"surface_type": "PLANE", "area": 200.0},
        ],
        "edges": [
            {"convexity": "SMOOTH", "dihedral_angle_deg": 180.0},
            {"convexity": "CONVEX", "dihedral_angle_deg": 45.0},
        ],
    }
    bracket_aag = {
        "nodes": [
            {"surface_type": "PLANE", "area": 600.0},
            {"surface_type": "TORUS", "area": 80.0},
            {"surface_type": "BSPLINE", "area": 300.0},
        ],
        "edges": [
            {"convexity": "CONCAVE", "dihedral_angle_deg": 60.0},
        ],
    }

    vec_plate = extract_aag_embedding_vector(plate_aag, dim=16)
    vec_shaft = extract_aag_embedding_vector(shaft_aag, dim=16)
    vec_bracket = extract_aag_embedding_vector(bracket_aag, dim=16)

    db = PartSetupDatabase(":memory:")
    db.register_part_embedding("P01", "Flange Plate", vec_plate, {"op10": "A0B0"})
    db.register_part_embedding("P02", "Stepped Shaft", vec_shaft, {"op10": "A90B0"})
    db.register_part_embedding("P03", "Aero Bracket", vec_bracket, {"op10": "A45B0"})

    perturbed_shaft = [v + (0.01 if idx % 2 == 0 else -0.01) for idx, v in enumerate(vec_shaft)]
    hits = db.query_similar_embeddings(perturbed_shaft, top_k=3, min_similarity=0.5)
    db.close()

    assert len(hits) >= 1
    assert hits[0]["backend"] == "sqlite_vec"
    assert hits[0]["part_id"] == "P02"
    assert hits[0]["similarity"] > 0.99
    assert hits[0]["metadata"]["op10"] == "A90B0"

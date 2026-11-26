import json
import os
import sys

import pymupdf

current_dir = os.path.dirname(os.path.abspath(__file__))
tools_dir = os.path.dirname(current_dir)
root_dir = os.path.dirname(tools_dir)
for p in (tools_dir, root_dir):
    if p not in sys.path:
        sys.path.insert(0, p)

from extractor.aag_exporter import (
    export_aagnet_graph_tensors,
    extract_aag_from_step,
    run_analysis_situs_recognition,
)
from extractor.brep_verifier import parse_step_file
from extractor.synthetic_drawing_generator import generate_synthetic_drawing_sample
from extractor.vector_extractor import extract_vector_dimensions_from_page


def test_synthetic_drawing_generator_creates_step_pdf_png_and_yolo_labels(tmp_path):
    res = generate_synthetic_drawing_sample(
        output_dir=str(tmp_path),
        part_spec={"length": 80.0, "width": 50.0, "thickness": 12.0, "hole_dia": 8.0, "boss_dia": 14.0},
        seed=77,
    )
    assert res["success"] is True
    assert os.path.exists(res["step_path"])
    assert os.path.exists(res["pdf_path"])
    assert os.path.exists(res["png_path"])
    assert os.path.exists(res["labels_path"])

    with open(res["labels_path"], "r", encoding="utf-8") as f:
        labels = json.load(f)
    classes = {a["class"] for a in labels["annotations"]}
    assert {"dimension", "reference_dimension", "fcf_box", "datum_flag", "title_block", "standard_note"} <= classes

    step_data = parse_step_file(res["step_path"])
    assert step_data["success"] is True
    assert any(abs(c["diameter"] - 8.0) < 0.05 and c["is_internal"] for c in step_data["cylinders"])
    assert any(abs(c["diameter"] - 14.0) < 0.05 and not c["is_internal"] for c in step_data["cylinders"])

    doc = pymupdf.open(res["pdf_path"])
    try:
        vec = extract_vector_dimensions_from_page(doc[0], page_num=1)
    finally:
        doc.close()

    nominals = [d["nominal"] for d in vec["dimensions"]]
    assert 80.0 in nominals
    assert 8.0 in nominals
    assert 12.0 in nominals


def test_aag_exporter_on_synthetic_and_real_step(tmp_path):
    from build123d import Align, Box, Cylinder, Pos, export_step

    base = Box(60.0, 40.0, 12.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    boss = Pos(15.0, 0.0, 12.0) * Cylinder(4.0, 6.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    hole = Pos(-15.0, 0.0, 5.0) * Cylinder(5.0, 8.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part = (base + boss) - hole
    stp_path = str(tmp_path / "aag_part.stp")
    export_step(part, stp_path)

    aag = run_analysis_situs_recognition(stp_path, output_json_path=str(tmp_path / "aag.json"))
    assert aag["success"] is True
    assert os.path.exists(tmp_path / "aag.json")
    summary = aag["feature_summary"]
    assert summary["hole_count"] >= 1
    assert summary["boss_count"] >= 1
    assert summary["convex_edge_count"] >= 1
    assert summary["concave_edge_count"] >= 1

    tensors = export_aagnet_graph_tensors(aag)
    assert tensors["num_nodes"] == len(aag["nodes"])
    assert tensors["num_directed_edges"] == 2 * len(aag["edges"])
    assert len(tensors["edge_index"][0]) == tensors["num_directed_edges"]
    assert len(tensors["node_features"][0]) == 9

    real_step = os.path.join(root_dir, "test_assets", "Askı Kulbu", "164849_aski_kancasi.stp")
    if os.path.exists(real_step):
        real_aag = extract_aag_from_step(real_step)
        assert real_aag["success"] is True
        assert real_aag["feature_summary"]["face_count"] > 20
        assert real_aag["feature_summary"]["edge_count"] > 40

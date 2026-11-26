import io
import os
import sys
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageDraw

current_dir = os.path.dirname(os.path.abspath(__file__))
tools_dir = os.path.dirname(current_dir)
root_dir = os.path.dirname(tools_dir)
for p in (tools_dir, root_dir):
    if p not in sys.path:
        sys.path.insert(0, p)

from extractor.spatial import (
    DOCLING_AVAILABLE,
    convert_docling_bbox_to_top_left,
    detect_table_regions,
    is_bbox_in_table_region,
)
from extractor.vector_extractor import segment_engineering_drawing_zones
from extractor.vision_ai_extractor import (
    get_ocr_vlm_backend_status,
    parse_engineering_crop_context,
    render_pdf_crop_to_base64,
    run_crop_ocr_with_fallback,
    verify_cropped_regions_with_vlm,
)


def test_docling_available_and_bbox_origin_conversion():
    assert DOCLING_AVAILABLE is True

    top_left = convert_docling_bbox_to_top_left(
        l=50.0, t=700.0, r=250.0, b=600.0, coord_origin="BOTTOMLEFT", page_height=800.0
    )
    assert top_left == [50.0, 100.0, 250.0, 200.0]

    already_top = convert_docling_bbox_to_top_left(
        l=10.0, t=20.0, r=110.0, b=90.0, coord_origin="TOPLEFT", page_height=800.0
    )
    assert already_top == [10.0, 20.0, 110.0, 90.0]


@patch("extractor.spatial.detect_table_regions_docling")
def test_detect_table_regions_merges_docling_bboxes(mock_docling):
    mock_docling.return_value = [[500.0, 50.0, 780.0, 210.0]]
    regions = detect_table_regions(
        drawings=[],
        text_spans=[],
        page_w=842.0,
        page_h=595.0,
        pdf_path="dummy.pdf",
        page_num=1,
        use_docling=True,
    )
    assert len(regions) == 1
    assert regions[0] == [500.0, 50.0, 780.0, 210.0]
    assert is_bbox_in_table_region([540.0, 80.0, 620.0, 100.0], regions) is True
    assert is_bbox_in_table_region([120.0, 120.0, 160.0, 140.0], regions) is False


def test_segment_engineering_drawing_zones_on_real_pdf():
    pdf_path = os.path.join(root_dir, "test_assets", "Askı Kulbu", "050-164849-000.pdf")
    if not os.path.exists(pdf_path):
        return

    doc = pymupdf.open(pdf_path)
    try:
        zones = segment_engineering_drawing_zones(doc[1], page_num=2)
    finally:
        doc.close()

    assert set(zones.keys()) >= {"page", "backend", "title_block", "tables", "fcf_boxes", "dimension_crops"}
    assert len(zones["title_block"]) == 2
    assert len(zones["dimension_crops"]) > 5


def test_render_pdf_crop_300dpi_and_context_parsing():
    pdf_path = os.path.join(root_dir, "test_assets", "Askı Kulbu", "050-164849-000.pdf")
    if os.path.exists(pdf_path):
        cropped = render_pdf_crop_to_base64(pdf_path, [100.0, 100.0, 260.0, 180.0], page_num=2, dpi=300)
        assert cropped is not None
        b64, w, h = cropped
        assert len(b64) > 200
        assert w > 300 and h > 150

    ref_ctx = parse_engineering_crop_context("(53,9)")
    assert ref_ctx["is_reference"] is True
    assert ref_ctx["type"] == "REFERENCE"
    assert ref_ctx["nominal"] == 53.9

    tol_ctx = parse_engineering_crop_context("59,2±0,1")
    assert tol_ctx["is_reference"] is False
    assert tol_ctx["nominal"] == 59.2
    assert tol_ctx["upper_tol"] == "+0.1"
    assert tol_ctx["lower_tol"] == "-0.1"

    std_ctx = parse_engineering_crop_context("ASME B1.13M")
    assert std_ctx["is_standard_note"] is True
    assert std_ctx["type"] == "STANDARD_NOTE"


@patch("extractor.vision_ai_extractor.call_ollama_crop_vision")
@patch("extractor.vision_ai_extractor.query_ollama_tags")
def test_verify_cropped_regions_with_mocked_qwen25vl_7b(mock_tags, mock_crop_call, tmp_path):
    mock_tags.return_value = ["qwen2.5vl:7b", "llama3.2:3b"]
    mock_crop_call.side_effect = [
        {"part_number": "164849-000", "drawing_number": "050-164849-000", "material": "4340"},
        {"raw_text": "(53,9)", "type": "REFERENCE", "nominal": 53.9, "is_reference": True},
        {"raw_text": "59,2±0,1", "type": "LINEAR", "nominal": 59.2, "upper_tol": "+0.1", "lower_tol": "-0.1"},
        {"raw_text": "ASME B1.13M", "type": "STANDARD_NOTE", "is_standard_note": True},
    ]

    pdf_file = tmp_path / "sample_crops.pdf"
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    doc.save(str(pdf_file))
    doc.close()

    res = verify_cropped_regions_with_vlm(
        pdf_path=str(pdf_file),
        crop_bboxes=[
            [50.0, 50.0, 120.0, 80.0],
            [150.0, 50.0, 240.0, 80.0],
            [260.0, 50.0, 380.0, 80.0],
        ],
        title_block_bbox=[350.0, 300.0, 590.0, 390.0],
        page_num=1,
        dpi=300,
    )

    assert res["success"] is True
    assert res["engine"] == "ollama_qwen2.5vl:7b"
    assert res["title_block"]["part_number"] == "164849-000"
    assert len(res["reference_dimensions"]) == 1
    assert res["reference_dimensions"][0]["nominal"] == 53.9
    assert len(res["verified_crops"]) == 1
    assert res["verified_crops"][0]["nominal"] == 59.2
    assert res["verified_crops"][0]["upper_tol"] == "+0.1"
    assert len(res["standard_notes"]) == 1


def test_crop_ocr_paddleocr_vl_fallback_to_rapidocr():
    status = get_ocr_vlm_backend_status()
    assert status["docling"] is True
    assert status["torch_cuda"] is True

    img = Image.new("RGB", (320, 90), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "25.4 +-0.1", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    res = run_crop_ocr_with_fallback(buf.getvalue(), allow_download=False)
    assert res["engine"] in ("paddleocr_vl", "rapidocr")
    assert "25.4" in res["text"]

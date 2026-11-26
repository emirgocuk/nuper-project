from __future__ import annotations

import importlib.util
import json
import os
import random
from typing import Any, Dict, List, Optional

BUILD123D_TECHDRAW_AVAILABLE = importlib.util.find_spec("build123d_techdraw") is not None


def _resolve_unicode_font() -> Optional[str]:
    candidates = [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def _to_yolo_box(bbox: List[float], page_w: float, page_h: float) -> List[float]:
    x0, y0, x1, y1 = bbox
    cx = ((x0 + x1) * 0.5) / page_w
    cy = ((y0 + y1) * 0.5) / page_h
    bw = abs(x1 - x0) / page_w
    bh = abs(y1 - y0) / page_h
    return [round(cx, 5), round(cy, 5), round(bw, 5), round(bh, 5)]


def generate_synthetic_drawing_sample(
    output_dir: str,
    part_spec: Optional[Dict[str, Any]] = None,
    seed: int = 42,
) -> Dict[str, Any]:
    os.makedirs(output_dir, exist_ok=True)
    rng = random.Random(seed)
    spec = part_spec or {}

    length = round(float(spec.get("length", rng.uniform(70.0, 120.0))), 1)
    width = round(float(spec.get("width", rng.uniform(45.0, 75.0))), 1)
    thickness = round(float(spec.get("thickness", rng.uniform(10.0, 18.0))), 1)
    hole_dia = round(float(spec.get("hole_dia", rng.choice([6.0, 8.0, 10.0, 12.0]))), 1)
    hole_offset_x = round(length * 0.25, 1)
    boss_dia = round(float(spec.get("boss_dia", rng.choice([12.0, 14.0, 16.0]))), 1)
    boss_height = round(float(spec.get("boss_height", 6.0)), 1)

    from build123d import Align, Box, Cylinder, Pos, export_step

    base = Box(length, width, thickness, align=(Align.CENTER, Align.CENTER, Align.MIN))
    boss = Pos(0.0, 0.0, thickness) * Cylinder(
        boss_dia * 0.5, boss_height, align=(Align.CENTER, Align.CENTER, Align.MIN)
    )
    part = base + boss
    for sx in (-hole_offset_x, hole_offset_x):
        hole = Pos(sx, 0.0, -1.0) * Cylinder(
            hole_dia * 0.5, thickness + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        part = part - hole

    stem = f"synth_part_{seed}"
    step_path = os.path.abspath(os.path.join(output_dir, f"{stem}.stp"))
    pdf_path = os.path.abspath(os.path.join(output_dir, f"{stem}.pdf"))
    png_path = os.path.abspath(os.path.join(output_dir, f"{stem}.png"))
    labels_path = os.path.abspath(os.path.join(output_dir, f"{stem}_labels.json"))

    export_step(part, step_path)

    import pymupdf

    page_w = 842.0
    page_h = 595.0
    doc = pymupdf.open()
    page = doc.new_page(width=page_w, height=page_h)

    fontfile = _resolve_unicode_font()
    fontname = "synth_ui" if fontfile else "helv"
    if fontfile:
        page.insert_font(fontname=fontname, fontfile=fontfile)

    page.draw_rect(pymupdf.Rect(30.0, 30.0, page_w - 30.0, page_h - 30.0), width=1.4)

    scale = min(200.0 / length, 130.0 / width, 1.8)
    top_cx, top_cy = 230.0, 195.0
    w_pt = length * scale
    h_pt = width * scale
    top_rect = pymupdf.Rect(
        top_cx - w_pt * 0.5,
        top_cy - h_pt * 0.5,
        top_cx + w_pt * 0.5,
        top_cy + h_pt * 0.5,
    )
    page.draw_rect(top_rect, width=1.2)
    page.draw_circle(pymupdf.Point(top_cx, top_cy), boss_dia * 0.5 * scale, width=1.0)
    for sx in (-hole_offset_x, hole_offset_x):
        page.draw_circle(pymupdf.Point(top_cx + sx * scale, top_cy), hole_dia * 0.5 * scale, width=1.0)

    front_cx, front_y_bot = 230.0, 410.0
    thk_pt = thickness * scale
    front_rect = pymupdf.Rect(
        front_cx - w_pt * 0.5,
        front_y_bot - thk_pt,
        front_cx + w_pt * 0.5,
        front_y_bot,
    )
    page.draw_rect(front_rect, width=1.2)
    boss_rect = pymupdf.Rect(
        front_cx - boss_dia * 0.5 * scale,
        front_y_bot - thk_pt - boss_height * scale,
        front_cx + boss_dia * 0.5 * scale,
        front_y_bot - thk_pt,
    )
    page.draw_rect(boss_rect, width=1.0)

    annotations: List[Dict[str, Any]] = []

    def add_text_annotation(
        cls_name: str,
        x: float,
        y: float,
        text: str,
        fontsize: float = 11.0,
        nominal: Optional[float] = None,
        tol: Optional[str] = None,
    ) -> None:
        page.insert_text(
            pymupdf.Point(x, y),
            text,
            fontsize=fontsize,
            fontname=fontname,
        )
        est_w = max(24.0, len(text) * fontsize * 0.56)
        bbox = [round(x - 2.0, 2), round(y - fontsize - 1.0, 2), round(x + est_w + 2.0, 2), round(y + 3.0, 2)]
        annotations.append({
            "class": cls_name,
            "text": text,
            "bbox": bbox,
            "yolo_bbox": _to_yolo_box(bbox, page_w, page_h),
            "nominal": nominal,
            "tolerance": tol,
        })

    dim_len_y = top_rect.y0 - 22.0
    page.draw_line(pymupdf.Point(top_rect.x0, top_rect.y0), pymupdf.Point(top_rect.x0, dim_len_y - 4.0), width=0.6)
    page.draw_line(pymupdf.Point(top_rect.x1, top_rect.y0), pymupdf.Point(top_rect.x1, dim_len_y - 4.0), width=0.6)
    page.draw_line(pymupdf.Point(top_rect.x0, dim_len_y), pymupdf.Point(top_rect.x1, dim_len_y), width=0.7)
    add_text_annotation("dimension", top_cx - 24.0, dim_len_y - 4.0, f"{length:.1f} ±0.1", 11.0, length, "±0.1")

    hole_x_pt = top_cx + hole_offset_x * scale
    page.draw_line(pymupdf.Point(hole_x_pt, top_cy), pymupdf.Point(hole_x_pt + 42.0, top_cy - 34.0), width=0.7)
    page.draw_line(pymupdf.Point(hole_x_pt + 42.0, top_cy - 34.0), pymupdf.Point(hole_x_pt + 130.0, top_cy - 34.0), width=0.7)
    page.insert_text(pymupdf.Point(hole_x_pt + 44.0, top_cy - 38.0), "2x", fontsize=11.0, fontname=fontname)
    add_text_annotation("dimension", hole_x_pt + 60.0, top_cy - 38.0, f"Ø{hole_dia:.1f} H7", 11.0, hole_dia, "+0.015/0")

    add_text_annotation("dimension", front_rect.x1 + 18.0, front_y_bot - thk_pt * 0.4, f"{thickness:.1f} ±0.05", 11.0, thickness, "±0.05")
    add_text_annotation("reference_dimension", top_rect.x0 - 52.0, top_cy, f"({width:.1f})", 10.5, width, None)
    add_text_annotation("standard_note", 420.0, 120.0, "ASME B1.13M", 10.0, None, None)

    fcf_x0, fcf_y0, fcf_x1, fcf_y1 = 420.0, 155.0, 585.0, 178.0
    page.draw_rect(pymupdf.Rect(fcf_x0, fcf_y0, fcf_x1, fcf_y1), width=0.9)
    for div_x in (446.0, 515.0, 538.0, 561.0):
        page.draw_line(pymupdf.Point(div_x, fcf_y0), pymupdf.Point(div_x, fcf_y1), width=0.8)
    page.insert_text(pymupdf.Point(427.0, 171.0), "⌖", fontsize=11.0, fontname=fontname)
    page.insert_text(pymupdf.Point(451.0, 171.0), "Ø0.05 Ⓜ", fontsize=10.0, fontname=fontname)
    page.insert_text(pymupdf.Point(522.0, 171.0), "A", fontsize=10.5, fontname=fontname)
    page.insert_text(pymupdf.Point(545.0, 171.0), "B", fontsize=10.5, fontname=fontname)
    page.insert_text(pymupdf.Point(568.0, 171.0), "C", fontsize=10.5, fontname=fontname)
    fcf_bbox = [fcf_x0, fcf_y0, fcf_x1, fcf_y1]
    annotations.append({
        "class": "fcf_box",
        "text": "| ⌖ | Ø0.05 Ⓜ | A | B | C |",
        "bbox": fcf_bbox,
        "yolo_bbox": _to_yolo_box(fcf_bbox, page_w, page_h),
        "nominal": 0.05,
        "tolerance": "0.05",
    })

    for idx_d, lbl in enumerate(("A", "B", "C")):
        dx = 420.0 + idx_d * 48.0
        dy = 210.0
        dbox = [dx, dy, dx + 22.0, dy + 22.0]
        page.draw_rect(pymupdf.Rect(*dbox), width=0.9)
        page.insert_text(pymupdf.Point(dx + 7.0, dy + 16.0), lbl, fontsize=11.0, fontname=fontname)
        annotations.append({
            "class": "datum_flag",
            "text": lbl,
            "bbox": dbox,
            "yolo_bbox": _to_yolo_box(dbox, page_w, page_h),
            "nominal": None,
            "tolerance": None,
        })

    tb_box = [480.0, 465.0, page_w - 30.0, page_h - 30.0]
    page.draw_rect(pymupdf.Rect(*tb_box), width=1.1)
    page.insert_text(pymupdf.Point(492.0, 488.0), f"PARÇA NO: SYNTH-{seed:04d}", fontsize=10.0, fontname=fontname)
    page.insert_text(pymupdf.Point(492.0, 508.0), "MALZEME: Al 7075-T6", fontsize=10.0, fontname=fontname)
    page.insert_text(pymupdf.Point(492.0, 528.0), "GENEL TOLERANS: ISO 2768-mK", fontsize=10.0, fontname=fontname)
    page.insert_text(pymupdf.Point(492.0, 548.0), "ÖLÇEK: 1:1   REV: A", fontsize=10.0, fontname=fontname)
    annotations.append({
        "class": "title_block",
        "text": f"SYNTH-{seed:04d}",
        "bbox": tb_box,
        "yolo_bbox": _to_yolo_box(tb_box, page_w, page_h),
        "nominal": None,
        "tolerance": None,
    })

    pix = page.get_pixmap(dpi=150)
    pix.save(png_path)
    doc.save(pdf_path)
    doc.close()

    label_payload = {
        "seed": seed,
        "part_number": f"SYNTH-{seed:04d}",
        "page_width": page_w,
        "page_height": page_h,
        "step_path": step_path,
        "pdf_path": pdf_path,
        "png_path": png_path,
        "spec": {
            "length": length,
            "width": width,
            "thickness": thickness,
            "hole_dia": hole_dia,
            "boss_dia": boss_dia,
        },
        "annotations": annotations,
    }
    with open(labels_path, "w", encoding="utf-8") as f:
        json.dump(label_payload, f, ensure_ascii=False, indent=2)

    return {
        "success": True,
        "seed": seed,
        "techdraw_backend": "build123d_techdraw" if BUILD123D_TECHDRAW_AVAILABLE else "build123d_pymupdf_iso7200",
        "step_path": step_path,
        "pdf_path": pdf_path,
        "png_path": png_path,
        "labels_path": labels_path,
        "annotations": annotations,
    }


def generate_synthetic_dataset(
    output_dir: str,
    count: int = 3,
    base_seed: int = 100,
) -> List[Dict[str, Any]]:
    samples: List[Dict[str, Any]] = []
    for i in range(max(1, count)):
        samples.append(generate_synthetic_drawing_sample(output_dir, seed=base_seed + i))
    return samples

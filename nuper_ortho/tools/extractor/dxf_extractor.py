import hashlib
import importlib.util
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from tools.extractor.parse.tolerance import apply_iso2768_tolerance, parse_symmetric_tolerance, resolve_iso_fit
from tools.extractor.parse.units import DXF_INSUNITS_MAP, convert_angle, normalize_dimension_to_mm

EZDXF_AVAILABLE: bool = importlib.util.find_spec("ezdxf") is not None

_GDT_GLYPH_MAP: Dict[str, str] = {
    "a": "ANGULARITY",
    "b": "PERPENDICULARITY",
    "c": "FLATNESS",
    "d": "SURFACE_PROFILE",
    "e": "CIRCULARITY",
    "f": "PARALLELISM",
    "g": "CYLINDRICITY",
    "h": "CIRCULAR_RUNOUT",
    "i": "SYMMETRY",
    "j": "POSITION",
    "k": "LINE_PROFILE",
    "r": "CONCENTRICITY",
    "t": "TOTAL_RUNOUT",
    "u": "STRAIGHTNESS",
}

_GDT_FONT_GLYPH_RE = re.compile(r"\{\\F[^;]*;([a-zA-Z])\}")
_TOL_VALUE_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)")
_ISO_FIT_RE = re.compile(r"\b([Hh][78])\b")
_BILATERAL_RE = re.compile(r"([+-]\d+(?:[.,]\d+)?)\s*/\s*([+-]?\d+(?:[.,]\d+)?)")
_DATUM_TOKEN_RE = re.compile(r"^[A-HJ-NP-Z](?:-[A-HJ-NP-Z])?$")


def _compute_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_dxf_fcf_content(content: str) -> Dict[str, Any]:
    """Decode an AutoCAD TOLERANCE entity feature control frame string."""
    raw = content or ""
    rows = [r for r in raw.split("%%v") if r.strip()]
    cells: List[str] = []
    for row in raw.splitlines():
        cells.extend(part for part in row.split("%%v") if part.strip())
    if not cells:
        cells = rows

    gdt_type = "GEOMETRIC_TOLERANCE"
    has_diameter_mod = False
    modifiers: List[str] = []
    tol_value = 0.0
    datums: List[str] = []

    for idx, cell in enumerate(cells):
        glyphs = _GDT_FONT_GLYPH_RE.findall(cell)
        cleaned = _GDT_FONT_GLYPH_RE.sub("", cell).strip()
        cleaned = re.sub(r"\{\\[^;]*;|[{}]", "", cleaned).strip()

        if idx == 0 and glyphs:
            code = glyphs[0].lower()
            gdt_type = _GDT_GLYPH_MAP.get(code, "GEOMETRIC_TOLERANCE")
            continue

        for g in glyphs:
            gl = g.lower()
            if gl == "n" or "Ø" in cell or "%%c" in cell.lower():
                has_diameter_mod = True
            elif gl == "m":
                modifiers.append("MMC")
            elif gl == "l":
                modifiers.append("LMC")
            elif gl == "s":
                modifiers.append("RFS")
            elif gdt_type == "GEOMETRIC_TOLERANCE" and gl in _GDT_GLYPH_MAP:
                gdt_type = _GDT_GLYPH_MAP[gl]

        if "Ø" in cleaned or "%%c" in cleaned.lower():
            has_diameter_mod = True
            cleaned = cleaned.replace("%%c", "").replace("%%C", "").replace("Ø", "").strip()

        val_match = _TOL_VALUE_RE.search(cleaned)
        if val_match and tol_value == 0.0:
            tol_value = float(val_match.group(1).replace(",", "."))
            continue

        cand = cleaned.strip()
        if _DATUM_TOKEN_RE.match(cand):
            datums.append(cand)

    prefix = "Ø" if has_diameter_mod else ""
    mod_suffix = f" ({', '.join(modifiers)})" if modifiers else ""
    datum_str = "|".join(datums)
    formatted_fcf = f"{gdt_type} {prefix}{tol_value:g}{mod_suffix}" + (f" [{datum_str}]" if datum_str else "")
    return {
        "gdt_type": gdt_type,
        "tolerance_value": tol_value,
        "has_diameter_modifier": has_diameter_mod,
        "modifiers": modifiers,
        "datums": datums,
        "datum_reference": datum_str,
        "formatted": formatted_fcf,
    }


def extract_dxf_title_block(doc: Any) -> Dict[str, str]:
    """Extract standard title block fields from DXF INSERT ATTRIBs and TEXT/MTEXT entities."""
    title_block: Dict[str, str] = {
        "part_number": "",
        "material": "",
        "hardness": "",
        "roughness": "",
        "general_tolerance": "ISO 2768-m",
        "drawing_number": "",
    }
    tag_map = {
        "PART_NO": "part_number",
        "PART_NUMBER": "part_number",
        "PARTNAME": "part_number",
        "PART_NAME": "part_number",
        "PARCA_NO": "part_number",
        "MATERIAL": "material",
        "MALZEME": "material",
        "MAT": "material",
        "HARDNESS": "hardness",
        "SERTLIK": "hardness",
        "ROUGHNESS": "roughness",
        "PURUZLULUK": "roughness",
        "RA": "roughness",
        "GENERAL_TOLERANCE": "general_tolerance",
        "GEN_TOL": "general_tolerance",
        "ISO_2768": "general_tolerance",
        "DRAWING_NO": "drawing_number",
        "DRAWING_NUMBER": "drawing_number",
        "DWG_NO": "drawing_number",
        "RESIM_NO": "drawing_number",
    }

    msp = doc.modelspace()
    for ins in msp.query("INSERT"):
        for attrib in ins.attribs:
            tag = (attrib.dxf.tag or "").strip().upper().replace(" ", "_")
            val = (attrib.dxf.text or "").strip()
            if tag in tag_map and val and not (tag_map[tag] != "general_tolerance" and title_block[tag_map[tag]]):
                title_block[tag_map[tag]] = val

    for txt_ent in msp.query("TEXT MTEXT"):
        content = txt_ent.plain_text() if txt_ent.dxftype() == "MTEXT" else (txt_ent.dxf.text or "")
        upper = content.upper()
        if not title_block["part_number"] and ("PART NO" in upper or "PART_NO" in upper):
            title_block["part_number"] = content.split(":")[-1].strip()
        elif not title_block["drawing_number"] and ("DWG" in upper or "DRAWING NO" in upper):
            title_block["drawing_number"] = content.split(":")[-1].strip()
        elif not title_block["material"] and ("MATERIAL" in upper or "MALZEME" in upper):
            title_block["material"] = content.split(":")[-1].strip()
        elif "ISO 2768" in upper:
            title_block["general_tolerance"] = content.strip()

    return title_block


def _entity_bbox_from_point(point: Any, half_w: float = 12.0, half_h: float = 5.0) -> List[float]:
    try:
        x = float(point[0])
        y = float(point[1])
    except Exception:
        x, y = 0.0, 0.0
    return [round(x - half_w, 2), round(y - half_h, 2), round(x + half_w, 2), round(y + half_h, 2)]


def _normalize_dim_override_text(raw_text: str) -> str:
    return (
        (raw_text or "")
        .replace("%%c", "Ø")
        .replace("%%C", "Ø")
        .replace("%%p", "±")
        .replace("%%P", "±")
        .replace("%%d", "°")
        .replace("%%D", "°")
        .strip()
    )


def _infer_general_tol_class(general_tolerance: str) -> str:
    match = re.search(r"2768\s*[-–]?\s*([fmcv])\b", general_tolerance or "", re.IGNORECASE)
    if match:
        return match.group(1).lower()
    return "m"


def _parse_override_tolerances(
    override_text: str,
    nominal_native: float,
    dim_type: str,
    unit_name: str,
    general_tol_class: str,
) -> Tuple[float, float, str, bool]:
    """Extract tolerances in native drawing unit and identify reference dimensions."""
    cleaned = _normalize_dim_override_text(override_text)
    is_ref = bool(re.match(r"^\(.*\)$", cleaned))

    fit_m = _ISO_FIT_RE.search(cleaned)
    if fit_m and dim_type in ("LINEAR", "DIAMETER", "RADIUS"):
        nom_mm = normalize_dimension_to_mm(nominal_native, 0.0, 0.0, unit_name)["nominal_mm"]
        up_s, low_s = resolve_iso_fit(fit_m.group(1), nom_mm)
        if up_s and low_s:
            return (float(up_s), float(low_s), f"ISO_FIT_{fit_m.group(1).upper()}", is_ref)

    sym = parse_symmetric_tolerance(cleaned)
    if sym:
        up_nat = float(sym[0])
        low_nat = float(sym[1])
        norm = normalize_dimension_to_mm(nominal_native, up_nat, low_nat, unit_name)
        return (norm["upper_tol_mm"], norm["lower_tol_mm"], "EXPLICIT_DXF", is_ref)

    bi = _BILATERAL_RE.search(cleaned)
    if bi:
        up_nat = float(bi.group(1).replace(",", "."))
        low_nat = float(bi.group(2).replace(",", "."))
        norm = normalize_dimension_to_mm(nominal_native, up_nat, low_nat, unit_name)
        return (norm["upper_tol_mm"], norm["lower_tol_mm"], "EXPLICIT_DXF", is_ref)

    if dim_type == "ANGLE":
        return (0.5, -0.5, "ISO_2768_ANGLE", is_ref)

    nom_mm = normalize_dimension_to_mm(nominal_native, 0.0, 0.0, unit_name)["nominal_mm"]
    up_s, low_s, src_tag = apply_iso2768_tolerance(nom_mm, general_tol_class)
    return (float(up_s), float(low_s), src_tag, is_ref)


def _format_signed_tol(val: float) -> str:
    if abs(val) < 1e-9:
        return "0.000"
    sign = "+" if val > 0 else "-"
    return f"{sign}{abs(val):.4f}".rstrip("0").rstrip(".")


def extract_dxf_drawing(dxf_path: str) -> Dict[str, Any]:
    """Extract dimensions, GD&T FCFs, datums, and title block from a DXF file into DrawingExtractionResult."""
    filename = os.path.basename(dxf_path)
    empty_tb = {
        "part_number": "",
        "material": "",
        "hardness": "",
        "roughness": "",
        "general_tolerance": "ISO 2768-m",
        "drawing_number": "",
    }
    if not EZDXF_AVAILABLE:
        return {
            "success": False,
            "error": "ezdxf is not installed",
            "filename": filename,
            "title_block": empty_tb,
            "datums": [],
            "dimensions": [],
        }
    if not os.path.exists(dxf_path):
        return {
            "success": False,
            "error": f"DXF file not found: {dxf_path}",
            "filename": filename,
            "title_block": empty_tb,
            "datums": [],
            "dimensions": [],
        }

    import ezdxf

    try:
        doc = ezdxf.readfile(dxf_path)
    except Exception as exc:
        return {
            "success": False,
            "error": f"Failed to parse DXF: {exc}",
            "filename": filename,
            "title_block": empty_tb,
            "datums": [],
            "dimensions": [],
        }

    insunits = int(doc.header.get("$INSUNITS", 4))
    unit_name = DXF_INSUNITS_MAP.get(insunits, "millimeter")
    source_sha256 = _compute_sha256(dxf_path)
    title_block = extract_dxf_title_block(doc)
    gen_tol_class = _infer_general_tol_class(title_block.get("general_tolerance", ""))

    msp = doc.modelspace()
    dimensions: List[Dict[str, Any]] = []
    datums_set: List[str] = []
    idx = 1

    dim_type_lookup = {0: "LINEAR", 1: "LINEAR", 2: "ANGLE", 3: "DIAMETER", 4: "RADIUS", 5: "ANGLE", 6: "LINEAR"}
    dim_label_lookup = {
        "LINEAR": "Doğrusal Ölçü (DXF)",
        "DIAMETER": "Çap (DXF)",
        "RADIUS": "Radyus (DXF)",
        "ANGLE": "Açı (DXF)",
    }

    for ent in msp.query("DIMENSION"):
        dim_kind_code = int(getattr(ent, "dimtype", 0)) & 0x0F
        dim_type = dim_type_lookup.get(dim_kind_code, "LINEAR")
        try:
            raw_meas = float(ent.get_measurement())
        except Exception:
            raw_meas = 0.0

        override = getattr(ent.dxf, "text", "") or ""
        if dim_type == "ANGLE":
            nom_val = round(convert_angle(raw_meas, "degree", "degree"), 6)
            unit_suffix = "°"
        else:
            nom_val = normalize_dimension_to_mm(raw_meas, 0.0, 0.0, unit_name)["nominal_mm"]
            unit_suffix = ""

        up_mm, low_mm, tol_src, is_ref = _parse_override_tolerances(
            override, raw_meas, dim_type, unit_name, gen_tol_class
        )
        prefix = "Ø" if dim_type == "DIAMETER" else ("R" if dim_type == "RADIUS" else "")
        nom_str = f"{prefix}{nom_val:g}{unit_suffix}"
        if is_ref:
            nom_str = f"({nom_str})"

        pt = getattr(ent.dxf, "text_midpoint", None) or getattr(ent.dxf, "defpoint", (0.0, 0.0, 0.0))
        bbox = _entity_bbox_from_point(pt)

        dimensions.append(
            {
                "id": idx,
                "balloon": f"#{idx}",
                "page": 1,
                "page_number": 1,
                "type": dim_type,
                "type_label": dim_label_lookup.get(dim_type, dim_type),
                "nominal": round(nom_val, 4),
                "nominal_str": nom_str,
                "upper_tol": _format_signed_tol(up_mm),
                "lower_tol": _format_signed_tol(low_mm),
                "measured": "",
                "deviation": "",
                "status": "UNMEASURED",
                "verification": "PARSED",
                "tolerance_source": tol_src,
                "is_reference_dimension": is_ref,
                "bbox": bbox,
                "provenance": {
                    "source_sha256": source_sha256,
                    "page": 1,
                    "bbox": bbox,
                    "method": "ezdxf_vector",
                    "extractor_version": "5.0",
                },
            }
        )
        idx += 1

    for ent in msp.query("TOLERANCE"):
        fcf = parse_dxf_fcf_content(getattr(ent.dxf, "content", "") or "")
        for d_lbl in fcf["datums"]:
            if d_lbl not in datums_set:
                datums_set.append(d_lbl)
        tol_mm = normalize_dimension_to_mm(fcf["tolerance_value"], fcf["tolerance_value"], 0.0, unit_name)[
            "nominal_mm"
        ]
        pt = getattr(ent.dxf, "insert", (0.0, 0.0, 0.0))
        bbox = _entity_bbox_from_point(pt)

        dimensions.append(
            {
                "id": idx,
                "balloon": f"#{idx}",
                "page": 1,
                "page_number": 1,
                "type": fcf["gdt_type"],
                "type_label": f"GD&T {fcf['gdt_type']} (DXF)",
                "gdt": fcf["formatted"],
                "datum_reference": fcf["datum_reference"],
                "nominal": round(tol_mm, 4),
                "nominal_str": f"{'Ø' if fcf['has_diameter_modifier'] else ''}{tol_mm:g}",
                "upper_tol": _format_signed_tol(tol_mm),
                "lower_tol": "0.000",
                "measured": "",
                "deviation": "",
                "status": "UNMEASURED",
                "verification": "PARSED",
                "tolerance_source": "DXF_FCF",
                "bbox": bbox,
                "provenance": {
                    "source_sha256": source_sha256,
                    "page": 1,
                    "bbox": bbox,
                    "method": "ezdxf_vector",
                    "extractor_version": "5.0",
                },
            }
        )
        idx += 1

    return {
        "success": True,
        "filename": filename,
        "page_count": 1,
        "raw_text_length": 0,
        "source_unit": unit_name,
        "title_block": title_block,
        "datums": datums_set,
        "dimensions": dimensions,
    }

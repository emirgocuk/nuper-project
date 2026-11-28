import json
import math
import os
import shutil
import pytest

from tools.extractor.dxf_extractor import EZDXF_AVAILABLE, extract_dxf_drawing, parse_dxf_fcf_content
from tools.extractor.parse.units import convert_angle, convert_length, normalize_dimension_to_mm, parse_value_with_unit
from tools.extractor.pmi_extractor import parse_step_pmi


def test_pint_unit_conversions_and_rejections():
    assert math.isclose(convert_length(1.0, "in", "mm"), 25.4, rel_tol=1e-6)
    assert math.isclose(convert_length(10.0, "mil", "mm"), 0.254, rel_tol=1e-6)
    assert math.isclose(convert_length(25.0, "µm", "mm"), 0.025, rel_tol=1e-6)
    assert math.isclose(convert_angle(math.pi / 2.0, "rad", "deg"), 90.0, rel_tol=1e-5)

    val_in, unit_in = parse_value_with_unit('2.000"')
    assert math.isclose(val_in, 50.8, rel_tol=1e-6)
    assert unit_in == "inch"

    val_um, unit_um = parse_value_with_unit("50 µm")
    assert math.isclose(val_um, 0.05, rel_tol=1e-6)
    assert unit_um == "micrometer"

    val_deg, unit_deg = parse_value_with_unit("45°")
    assert math.isclose(val_deg, 45.0, rel_tol=1e-6)
    assert unit_deg == "degree"

    norm = normalize_dimension_to_mm(1.0, 0.002, -0.001, unit="inch")
    assert norm["converted"] is True
    assert math.isclose(norm["nominal_mm"], 25.4, rel_tol=1e-6)
    assert math.isclose(norm["upper_tol_mm"], 0.0508, rel_tol=1e-6)
    assert math.isclose(norm["lower_tol_mm"], -0.0254, rel_tol=1e-6)

    with pytest.raises(ValueError):
        convert_length(10.0, "deg", "mm")
    with pytest.raises(ValueError):
        convert_angle(10.0, "mm", "deg")


def test_parse_dxf_fcf_content_gdt_glyphs():
    fcf = parse_dxf_fcf_content(r"{\Fgdt;j}%%v{\Fgdt;n}0.002{\Fgdt;m}%%vA%%vB")
    assert fcf["gdt_type"] == "POSITION"
    assert fcf["has_diameter_modifier"] is True
    assert "MMC" in fcf["modifiers"]
    assert math.isclose(fcf["tolerance_value"], 0.002, rel_tol=1e-6)
    assert fcf["datums"] == ["A", "B"]


def test_extract_dxf_drawing_inch_to_mm_and_schema_compliance(tmp_path):
    assert EZDXF_AVAILABLE is True
    import ezdxf
    import jsonschema

    dxf_path = tmp_path / "inch_flange.dxf"
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 1
    msp = doc.modelspace()

    blk = doc.blocks.new(name="TITLE_BLOCK")
    blk.add_attdef("PART_NO", insert=(0, 0))
    blk.add_attdef("MATERIAL", insert=(0, -5))
    blk.add_attdef("DRAWING_NO", insert=(0, -10))
    blk.add_attdef("GENERAL_TOLERANCE", insert=(0, -15))
    msp.add_blockref(
        "TITLE_BLOCK",
        insert=(100, 10),
        dxfattribs={},
    ).add_auto_attribs(
        {
            "PART_NO": "PN-505-INCH",
            "MATERIAL": "6061-T6",
            "DRAWING_NO": "DWG-DXF-05",
            "GENERAL_TOLERANCE": "ISO 2768-f",
        }
    )

    lin_ov = msp.add_linear_dim(base=(0, 3), p1=(0, 0), p2=(2, 0))
    lin_ov.render()

    diam_ov = msp.add_diameter_dim(center=(5, 5), radius=0.5, angle=45, text="<> %%p0.002")
    diam_ov.render()

    msp.new_entity(
        "TOLERANCE",
        {"insert": (10, 10, 0), "content": r"{\Fgdt;j}%%v{\Fgdt;n}0.002%%vA%%vB"},
    )
    doc.saveas(str(dxf_path))

    result = extract_dxf_drawing(str(dxf_path))

    assert result["success"] is True
    assert result["source_unit"] == "inch"
    assert result["title_block"]["part_number"] == "PN-505-INCH"
    assert result["title_block"]["material"] == "6061-T6"
    assert result["title_block"]["drawing_number"] == "DWG-DXF-05"
    assert result["datums"] == ["A", "B"]
    assert len(result["dimensions"]) == 3

    lin_dim = next(d for d in result["dimensions"] if d["type"] == "LINEAR")
    assert math.isclose(lin_dim["nominal"], 50.8, rel_tol=1e-4)

    diam_dim = next(d for d in result["dimensions"] if d["type"] == "DIAMETER")
    assert math.isclose(diam_dim["nominal"], 25.4, rel_tol=1e-4)
    assert diam_dim["upper_tol"] == "+0.0508"
    assert diam_dim["lower_tol"] == "-0.0508"

    pos_dim = next(d for d in result["dimensions"] if d["type"] == "POSITION")
    assert math.isclose(pos_dim["nominal"], 0.0508, rel_tol=1e-4)
    assert pos_dim["datum_reference"] == "A|B"

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    schema_path = os.path.join(root, "schemas", "drawing_data.schema.json")
    with open(schema_path, "r", encoding="utf-8") as handle:
        schema = json.load(handle)
    jsonschema.validate(instance=result, schema=schema)


def test_parse_step_pmi_unicode_path(tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    src_step = os.path.join(
        root, "test_assets", "BENCH_LAB", "specimens", "01_STRUCTURAL_HOOKS_CASES_BENCH_004", "model.stp"
    )
    if not os.path.exists(src_step):
        pytest.skip("Test asset missing")

    unicode_step = tmp_path / "parça_ölçüm_ğüş.stp"
    shutil.copy2(src_step, unicode_step)
    res = parse_step_pmi(str(unicode_step))
    assert res["success"] is True
    assert res["extraction_engine"] == "OCP_XCAF"

import os
import pytest
from tools.extractor.pmi_extractor import extract_pmi_from_xcaf_document, extract_pmi_schema_payload, parse_step_pmi


def test_extract_pmi_from_xcaf_document_live():
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.collections import Sequence_TDF_Label
    from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDimTolObjects import (
        XCAFDimTolObjects_DatumObject,
        XCAFDimTolObjects_DimensionObject,
        XCAFDimTolObjects_DimensionType,
        XCAFDimTolObjects_GeomToleranceObject,
        XCAFDimTolObjects_GeomToleranceType,
    )
    from OCP.XCAFDoc import (
        XCAFDoc_Datum,
        XCAFDoc_Dimension,
        XCAFDoc_DocumentTool,
        XCAFDoc_GeomTolerance,
        XCAFDoc_View,
    )
    from OCP.XCAFView import XCAFView_Object

    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    dimtol_tool = XCAFDoc_DocumentTool.DimTolTool_s(doc.Main())
    view_tool = XCAFDoc_DocumentTool.ViewTool_s(doc.Main())

    box = BRepPrimAPI_MakeBox(50.0, 40.0, 20.0).Shape()
    shape_lbl = shape_tool.AddShape(box, False)
    exp = TopExp_Explorer(box, TopAbs_FACE)
    face1_lbl = shape_tool.AddSubShape(shape_lbl, exp.Current())
    exp.Next()
    face2_lbl = shape_tool.AddSubShape(shape_lbl, exp.Current())

    seq_f1 = Sequence_TDF_Label()
    seq_f1.Append(face1_lbl)
    seq_f2 = Sequence_TDF_Label()
    seq_f2.Append(face2_lbl)

    datum_a_lbl = dimtol_tool.AddDatum()
    datum_a_attr = XCAFDoc_Datum.Set_s(datum_a_lbl)
    datum_a_obj = XCAFDimTolObjects_DatumObject()
    datum_a_obj.SetName(TCollection_HAsciiString("A"))
    datum_a_obj.SetPosition(1)
    datum_a_attr.SetObject(datum_a_obj)
    dimtol_tool.SetDatum(seq_f1, datum_a_lbl)

    datum_b_lbl = dimtol_tool.AddDatum()
    datum_b_attr = XCAFDoc_Datum.Set_s(datum_b_lbl)
    datum_b_obj = XCAFDimTolObjects_DatumObject()
    datum_b_obj.SetName(TCollection_HAsciiString("B"))
    datum_b_obj.SetPosition(2)
    datum_b_attr.SetObject(datum_b_obj)
    dimtol_tool.SetDatum(seq_f2, datum_b_lbl)

    flat_lbl = dimtol_tool.AddGeomTolerance()
    flat_attr = XCAFDoc_GeomTolerance.Set_s(flat_lbl)
    flat_obj = XCAFDimTolObjects_GeomToleranceObject()
    flat_obj.SetType(XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Flatness)
    flat_obj.SetValue(0.015)
    flat_obj.SetSemanticName(TCollection_HAsciiString("FLATNESS_01"))
    flat_attr.SetObject(flat_obj)
    dimtol_tool.SetGeomTolerance(seq_f1, flat_lbl)

    pos_lbl = dimtol_tool.AddGeomTolerance()
    pos_attr = XCAFDoc_GeomTolerance.Set_s(pos_lbl)
    pos_obj = XCAFDimTolObjects_GeomToleranceObject()
    pos_obj.SetType(XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Position)
    pos_obj.SetValue(0.050)
    pos_obj.SetSemanticName(TCollection_HAsciiString("POS_HOLES"))
    pos_attr.SetObject(pos_obj)
    dimtol_tool.SetGeomTolerance(seq_f2, pos_lbl)
    dimtol_tool.SetDatumToGeomTol(datum_a_lbl, pos_lbl)

    dim_lbl = dimtol_tool.AddDimension()
    dim_attr = XCAFDoc_Dimension.Set_s(dim_lbl)
    dim_obj = XCAFDimTolObjects_DimensionObject()
    dim_obj.SetType(XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Diameter)
    dim_obj.SetValue(12.0)
    dim_obj.SetUpperTolValue(0.018)
    dim_obj.SetLowerTolValue(0.0)
    dim_attr.SetObject(dim_obj)
    dimtol_tool.SetDimension(face2_lbl, dim_lbl)

    for vname in ("Isometric", "Top"):
        v_lbl = view_tool.AddView()
        v_attr = XCAFDoc_View.Set_s(v_lbl)
        v_obj = XCAFView_Object()
        v_obj.SetName(TCollection_HAsciiString(vname))
        v_attr.SetObject(v_obj)

    res = extract_pmi_from_xcaf_document(doc, is_ap242=True)

    assert res["success"] is True
    assert res["extraction_engine"] == "OCP_XCAF"
    assert res["is_ap242"] is True
    assert res["has_semantic_pmi"] is True

    labels = [d["label"] for d in res["datums"]]
    assert "A" in labels
    assert "B" in labels
    assert all(d["linked_shape_entries"] for d in res["datums"])

    tol_types = [t["type"] for t in res["geometric_tolerances"]]
    assert "FLATNESS" in tol_types
    assert "POSITION" in tol_types

    flatness = next(t for t in res["geometric_tolerances"] if t["type"] == "FLATNESS")
    assert abs(flatness["value"] - 0.015) < 1e-4

    pos = next(t for t in res["geometric_tolerances"] if t["type"] == "POSITION")
    assert abs(pos["value"] - 0.050) < 1e-4
    assert "A" in pos["datums"]
    assert len(pos["linked_shape_entries"]) == 1

    assert res["dimensions_count"] == 1
    assert res["dimensions"][0]["dimension_type"] == "DIAMETER"
    assert abs(res["dimensions"][0]["nominal_value"] - 12.0) < 1e-4

    view_names = [v["name"] for v in res["saved_views"]]
    assert "Isometric" in view_names
    assert "Top" in view_names


def test_parse_step_pmi_on_real_asset():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    step_file = os.path.join(root, "test_assets", "BENCH_LAB", "specimens", "01_STRUCTURAL_HOOKS_CASES_BENCH_004", "model.stp")
    if not os.path.exists(step_file):
        pytest.skip("Test asset missing")

    res = parse_step_pmi(step_file)
    assert res["success"] is True
    assert res["extraction_engine"] == "OCP_XCAF"
    assert "has_semantic_pmi" in res
    payload = extract_pmi_schema_payload(step_file)
    assert payload is None or ("datums" in payload and "tolerances" in payload)

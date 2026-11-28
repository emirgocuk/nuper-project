import os
import shutil
import tempfile
from typing import Any, Dict, List, Optional


def _map_xcaf_geom_tolerance_type(tol_type: Any) -> str:
    """Map an OCP XCAFDimTolObjects_GeomToleranceType enum to Nuper Ortho canonical names."""
    from OCP.XCAFDimTolObjects import XCAFDimTolObjects_GeomToleranceType as GTT

    mapping = {
        GTT.XCAFDimTolObjects_GeomToleranceType_Flatness: "FLATNESS",
        GTT.XCAFDimTolObjects_GeomToleranceType_Cylindricity: "CYLINDRICITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_CircularityOrRoundness: "CIRCULARITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_Straightness: "STRAIGHTNESS",
        GTT.XCAFDimTolObjects_GeomToleranceType_Perpendicularity: "PERPENDICULARITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_Parallelism: "PARALLELISM",
        GTT.XCAFDimTolObjects_GeomToleranceType_Angularity: "ANGULARITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_Position: "POSITION",
        GTT.XCAFDimTolObjects_GeomToleranceType_ProfileOfSurface: "SURFACE_PROFILE",
        GTT.XCAFDimTolObjects_GeomToleranceType_ProfileOfLine: "LINE_PROFILE",
        GTT.XCAFDimTolObjects_GeomToleranceType_CircularRunout: "CIRCULAR_RUNOUT",
        GTT.XCAFDimTolObjects_GeomToleranceType_TotalRunout: "TOTAL_RUNOUT",
        GTT.XCAFDimTolObjects_GeomToleranceType_Coaxiality: "CONCENTRICITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_Concentricity: "CONCENTRICITY",
        GTT.XCAFDimTolObjects_GeomToleranceType_Symmetry: "SYMMETRY",
    }
    return mapping.get(tol_type, "UNKNOWN")


def _map_xcaf_dimension_type(dim_type: Any) -> str:
    """Map an OCP XCAFDimTolObjects_DimensionType enum to canonical dimension type."""
    name = str(dim_type).split(".")[-1]
    upper = name.upper()
    if "DIAMETER" in upper:
        return "DIAMETER"
    if "RADIUS" in upper:
        return "RADIUS"
    if "ANGULAR" in upper:
        return "ANGLE"
    if "LINEAR" in upper or "THICKNESS" in upper or "CURVED" in upper:
        return "LINEAR"
    return "LINEAR"


def _label_entry_str(lbl: Any) -> str:
    from OCP.TCollection import TCollection_AsciiString
    from OCP.TDF import TDF_Tool

    entry = TCollection_AsciiString()
    TDF_Tool.Entry_s(lbl, entry)
    return entry.ToCString()


def _find_label_attribute(lbl: Any, attr_cls: Any) -> Optional[Any]:
    from OCP.TDF import TDF_AttributeIterator

    it = TDF_AttributeIterator(lbl)
    while it.More():
        attr = it.Value()
        if isinstance(attr, attr_cls):
            return attr
        it.Next()
    return None


def _read_label_name(lbl: Any) -> str:
    from OCP.TCollection import TCollection_AsciiString
    from OCP.TDataStd import TDataStd_Name

    name_attr = _find_label_attribute(lbl, TDataStd_Name)
    if name_attr is not None:
        return TCollection_AsciiString(name_attr.Get()).ToCString().strip()
    return ""


def _read_hascii_name(handle_str: Any) -> str:
    if handle_str is None:
        return ""
    try:
        return handle_str.ToCString().strip()
    except Exception:
        return ""


def _collect_ref_shape_entries(dimtol_tool: Any, lbl: Any) -> List[str]:
    from OCP.collections import Sequence_TDF_Label

    first_shapes = Sequence_TDF_Label()
    second_shapes = Sequence_TDF_Label()
    if not dimtol_tool.GetRefShapeLabel_s(lbl, first_shapes, second_shapes):
        return []
    entries: List[str] = []
    seen = set()
    for seq in (first_shapes, second_shapes):
        for idx in range(1, seq.Length() + 1):
            entry = _label_entry_str(seq.Value(idx))
            if entry not in seen:
                seen.add(entry)
                entries.append(entry)
    return entries


def extract_pmi_from_xcaf_document(doc: Any, is_ap242: bool = True) -> Dict[str, Any]:
    """Extract semantic Datums, GD&T tolerances, Dimensions, and Saved Views from an OCP XCAF document."""
    from OCP.collections import Sequence_TDF_Label
    from OCP.XCAFDoc import (
        XCAFDoc_Datum,
        XCAFDoc_Dimension,
        XCAFDoc_DocumentTool,
        XCAFDoc_GeomTolerance,
        XCAFDoc_View,
    )

    dimtol_tool = XCAFDoc_DocumentTool.DimTolTool_s(doc.Main())
    view_tool = XCAFDoc_DocumentTool.ViewTool_s(doc.Main())

    datums: List[Dict[str, Any]] = []
    datum_entry_to_label: Dict[str, str] = {}
    datum_seq = Sequence_TDF_Label()
    dimtol_tool.GetDatumLabels(datum_seq)
    for i in range(1, datum_seq.Length() + 1):
        lbl = datum_seq.Value(i)
        entry = _label_entry_str(lbl)
        attr = _find_label_attribute(lbl, XCAFDoc_Datum)
        label_name = ""
        is_target = False
        position = 0
        if attr is not None:
            obj = attr.GetObject()
            if obj is not None:
                label_name = _read_hascii_name(obj.GetName())
                is_target = bool(obj.IsDatumTarget())
                position = int(obj.GetPosition())
        if not label_name:
            label_name = _read_label_name(lbl)
        shape_entries = _collect_ref_shape_entries(dimtol_tool, lbl)
        if label_name:
            datum_entry_to_label[entry] = label_name
        datums.append(
            {
                "step_id": entry,
                "label": label_name,
                "position": position,
                "is_datum_target": is_target,
                "linked_shape_entries": shape_entries,
                "is_datum": True,
            }
        )

    tolerances: List[Dict[str, Any]] = []
    gtol_seq = Sequence_TDF_Label()
    dimtol_tool.GetGeomToleranceLabels(gtol_seq)
    for i in range(1, gtol_seq.Length() + 1):
        lbl = gtol_seq.Value(i)
        entry = _label_entry_str(lbl)
        attr = _find_label_attribute(lbl, XCAFDoc_GeomTolerance)
        if attr is None:
            continue
        obj = attr.GetObject()
        if obj is None:
            continue
        tol_type = _map_xcaf_geom_tolerance_type(obj.GetType())
        tol_val = float(obj.GetValue())
        semantic_name = _read_hascii_name(obj.GetSemanticName()) or _read_label_name(lbl)

        ref_datum_seq = Sequence_TDF_Label()
        dimtol_tool.GetDatumOfTolerLabels_s(lbl, ref_datum_seq)
        linked_datums: List[str] = []
        for j in range(1, ref_datum_seq.Length() + 1):
            d_lbl = ref_datum_seq.Value(j)
            d_entry = _label_entry_str(d_lbl)
            d_name = datum_entry_to_label.get(d_entry)
            if not d_name:
                d_attr = _find_label_attribute(d_lbl, XCAFDoc_Datum)
                if d_attr is not None:
                    d_obj = d_attr.GetObject()
                    if d_obj is not None:
                        d_name = _read_hascii_name(d_obj.GetName())
                if not d_name:
                    d_name = _read_label_name(d_lbl)
            if d_name:
                linked_datums.append(d_name)

        shape_entries = _collect_ref_shape_entries(dimtol_tool, lbl)
        tolerances.append(
            {
                "step_id": entry,
                "type": tol_type,
                "name": semantic_name,
                "value": round(tol_val, 6),
                "datums": linked_datums,
                "linked_shape_entries": shape_entries,
                "entity": "XCAF_GEOM_TOLERANCE",
            }
        )

    dimensions: List[Dict[str, Any]] = []
    dim_seq = Sequence_TDF_Label()
    dimtol_tool.GetDimensionLabels(dim_seq)
    for i in range(1, dim_seq.Length() + 1):
        lbl = dim_seq.Value(i)
        entry = _label_entry_str(lbl)
        attr = _find_label_attribute(lbl, XCAFDoc_Dimension)
        if attr is None:
            continue
        obj = attr.GetObject()
        if obj is None:
            continue
        shape_entries = _collect_ref_shape_entries(dimtol_tool, lbl)
        dimensions.append(
            {
                "step_id": entry,
                "dimension_type": _map_xcaf_dimension_type(obj.GetType()),
                "nominal_value": round(float(obj.GetValue()), 6),
                "upper_tolerance": round(float(obj.GetUpperTolValue()), 6),
                "lower_tolerance": round(float(obj.GetLowerTolValue()), 6),
                "linked_shape_entries": shape_entries,
            }
        )

    saved_views: List[Dict[str, Any]] = []
    view_seq = Sequence_TDF_Label()
    view_tool.GetViewLabels(view_seq)
    for i in range(1, view_seq.Length() + 1):
        lbl = view_seq.Value(i)
        entry = _label_entry_str(lbl)
        attr = _find_label_attribute(lbl, XCAFDoc_View)
        view_name = ""
        if attr is not None:
            obj = attr.GetObject()
            if obj is not None:
                view_name = _read_hascii_name(obj.Name())
        if not view_name:
            view_name = _read_label_name(lbl)
        if view_name:
            saved_views.append({"step_id": entry, "name": view_name})

    has_pmi = bool(datums or tolerances or dimensions or saved_views)
    return {
        "success": True,
        "extraction_engine": "OCP_XCAF",
        "is_ap242": bool(is_ap242 or has_pmi),
        "has_semantic_pmi": has_pmi,
        "datums": datums,
        "geometric_tolerances": tolerances,
        "dimensions": dimensions,
        "saved_views": saved_views,
        "dimensions_count": len(dimensions),
    }


def _read_step_xcaf_document(step_path: str) -> Any:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application

    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)

    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    reader.SetNameMode(True)
    reader.SetViewMode(True)
    reader.SetColorMode(False)
    reader.SetLayerMode(False)

    is_ascii = all(ord(ch) < 128 for ch in step_path)
    status = reader.ReadFile(step_path) if is_ascii else None
    if status != IFSelect_RetDone:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_step = os.path.join(tmp_dir, "xcaf_input.stp")
            shutil.copy2(step_path, tmp_step)
            status = reader.ReadFile(tmp_step)
            if status != IFSelect_RetDone:
                raise ValueError(f"STEPCAFControl_Reader failed to read STEP file: {step_path}")
            if not reader.Transfer(doc):
                raise ValueError(f"STEPCAFControl_Reader failed to transfer XCAF document: {step_path}")
            return doc

    if not reader.Transfer(doc):
        raise ValueError(f"STEPCAFControl_Reader failed to transfer XCAF document: {step_path}")
    return doc


def parse_step_pmi(step_path_or_content: str, is_content: bool = False) -> Dict[str, Any]:
    """Parse semantic AP242 PMI/GD&T from a STEP file or inline STEP content using OpenCASCADE XCAF."""
    if is_content:
        header_upper = step_path_or_content[:4096].upper()
        is_ap242 = "AP242" in header_upper
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_step = os.path.join(tmp_dir, "inline_pmi.stp")
            with open(tmp_step, "w", encoding="utf-8") as handle:
                handle.write(step_path_or_content)
            try:
                doc = _read_step_xcaf_document(tmp_step)
            except Exception as exc:
                return {"success": False, "extraction_engine": "OCP_XCAF", "error": str(exc)}
            return extract_pmi_from_xcaf_document(doc, is_ap242=is_ap242)

    if not os.path.exists(step_path_or_content):
        return {"success": False, "extraction_engine": "OCP_XCAF", "error": f"Dosya bulunamadi: {step_path_or_content}"}

    with open(step_path_or_content, "r", encoding="latin-1", errors="ignore") as handle:
        header_upper = handle.read(4096).upper()
    is_ap242 = "AP242" in header_upper

    try:
        doc = _read_step_xcaf_document(step_path_or_content)
    except Exception as exc:
        return {"success": False, "extraction_engine": "OCP_XCAF", "error": str(exc)}

    return extract_pmi_from_xcaf_document(doc, is_ap242=is_ap242)


def extract_pmi_schema_payload(step_path: str) -> Optional[Dict[str, Any]]:
    """Build a CadMetadata.pmi payload compliant with schemas/cad_metadata.schema.json."""
    res = parse_step_pmi(step_path)
    if not res.get("success") or not res.get("has_semantic_pmi"):
        return None

    datums_payload = [
        {
            "label": d.get("label", ""),
            "target_type": "TARGET" if d.get("is_datum_target") else "SURFACE",
        }
        for d in res.get("datums", [])
        if d.get("label")
    ]
    tolerances_payload = [
        {
            "tolerance_type": t.get("type", "UNKNOWN"),
            "magnitude": float(t.get("value", 0.0)),
            "zone_unit": "mm",
            "datums": list(t.get("datums", [])),
        }
        for t in res.get("geometric_tolerances", [])
    ]
    dimensions_payload = [
        {
            "nominal_value": float(dim.get("nominal_value", 0.0)),
            "dimension_type": dim.get("dimension_type", "LINEAR"),
            "upper_tolerance": float(dim.get("upper_tolerance", 0.0)),
            "lower_tolerance": float(dim.get("lower_tolerance", 0.0)),
        }
        for dim in res.get("dimensions", [])
    ]
    views_payload = [
        {"name": v.get("name", "")}
        for v in res.get("saved_views", [])
        if v.get("name")
    ]

    return {
        "datums": datums_payload,
        "tolerances": tolerances_payload,
        "dimensions": dimensions_payload,
        "views": views_payload,
    }

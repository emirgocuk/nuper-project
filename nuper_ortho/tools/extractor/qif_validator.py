import importlib.util
import io
import os
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

XMLSCHEMA_AVAILABLE: bool = importlib.util.find_spec("xmlschema") is not None
OPENPYXL_AVAILABLE: bool = importlib.util.find_spec("openpyxl") is not None

QIF_3_0_NAMESPACE = "http://qifstandards.org/xsd/qif3"

_CHAR_DEF_TAGS = (
    "DiameterCharacteristicDefinition",
    "PositionCharacteristicDefinition",
    "FlatnessCharacteristicDefinition",
    "PerpendicularityCharacteristicDefinition",
    "ParallelismCharacteristicDefinition",
    "ConcentricityCharacteristicDefinition",
    "CylindricityCharacteristicDefinition",
    "CircularityCharacteristicDefinition",
    "CircularRunoutCharacteristicDefinition",
    "TotalRunoutCharacteristicDefinition",
    "SurfaceProfileCharacteristicDefinition",
    "LineProfileCharacteristicDefinition",
    "SymmetryCharacteristicDefinition",
)

_CHAR_NOM_TAGS = (
    "DiameterCharacteristicNominal",
    "PositionCharacteristicNominal",
    "FlatnessCharacteristicNominal",
    "PerpendicularityCharacteristicNominal",
    "ParallelismCharacteristicNominal",
    "ConcentricityCharacteristicNominal",
    "CylindricityCharacteristicNominal",
    "CircularityCharacteristicNominal",
    "CircularRunoutCharacteristicNominal",
    "TotalRunoutCharacteristicNominal",
    "SurfaceProfileCharacteristicNominal",
    "LineProfileCharacteristicNominal",
    "SymmetryCharacteristicNominal",
)

_CHAR_ITEM_TAGS = (
    "DiameterCharacteristicItem",
    "PositionCharacteristicItem",
    "FlatnessCharacteristicItem",
    "PerpendicularityCharacteristicItem",
    "ParallelismCharacteristicItem",
    "ConcentricityCharacteristicItem",
    "CylindricityCharacteristicItem",
    "CircularityCharacteristicItem",
    "CircularRunoutCharacteristicItem",
    "TotalRunoutCharacteristicItem",
    "SurfaceProfileCharacteristicItem",
    "LineProfileCharacteristicItem",
    "SymmetryCharacteristicItem",
)


def _build_qif_core_xsd() -> str:
    char_def_elements = "\n".join(
        f'          <xs:element name="{tag}" type="qif:CharacteristicDefinitionType"/>' for tag in _CHAR_DEF_TAGS
    )
    char_nom_elements = "\n".join(
        f'          <xs:element name="{tag}" type="qif:CharacteristicNominalType"/>' for tag in _CHAR_NOM_TAGS
    )
    char_item_elements = "\n".join(
        f'          <xs:element name="{tag}" type="qif:CharacteristicItemType"/>' for tag in _CHAR_ITEM_TAGS
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
           targetNamespace="{QIF_3_0_NAMESPACE}"
           xmlns:qif="{QIF_3_0_NAMESPACE}"
           elementFormDefault="qualified">

  <xs:simpleType name="QIFIdType">
    <xs:restriction base="xs:positiveInteger"/>
  </xs:simpleType>

  <xs:simpleType name="QPIdType">
    <xs:restriction base="xs:string">
      <xs:pattern value="[0-9a-fA-F]{{8}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{4}}-[0-9a-fA-F]{{12}}"/>
    </xs:restriction>
  </xs:simpleType>

  <xs:complexType name="IdListType">
    <xs:sequence>
      <xs:element name="Id" type="qif:QIFIdType" maxOccurs="unbounded"/>
    </xs:sequence>
    <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
  </xs:complexType>

  <xs:complexType name="FeatureNominalType">
    <xs:sequence>
      <xs:element name="FeatureDefinitionId" type="qif:QIFIdType"/>
      <xs:element name="Location" type="xs:string"/>
      <xs:element name="Normal" type="xs:string"/>
    </xs:sequence>
    <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
  </xs:complexType>

  <xs:complexType name="FeatureItemType">
    <xs:sequence>
      <xs:element name="FeatureNominalId" type="qif:QIFIdType"/>
      <xs:element name="FeatureName" type="xs:string"/>
    </xs:sequence>
    <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
  </xs:complexType>

  <xs:complexType name="CharacteristicDefinitionType">
    <xs:sequence>
      <xs:element name="Tolerance" minOccurs="0">
        <xs:complexType>
          <xs:sequence>
            <xs:element name="MaxValue" type="xs:decimal"/>
            <xs:element name="MinValue" type="xs:decimal"/>
          </xs:sequence>
        </xs:complexType>
      </xs:element>
      <xs:element name="ToleranceValue" type="xs:decimal" minOccurs="0"/>
      <xs:element name="OuterDisposition" type="xs:decimal" minOccurs="0"/>
      <xs:element name="DatumReferenceFrameId" type="qif:QIFIdType" minOccurs="0"/>
      <xs:element name="Description" type="xs:string" minOccurs="0"/>
      <xs:element name="MaterialCondition" type="xs:string" minOccurs="0"/>
    </xs:sequence>
    <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
  </xs:complexType>

  <xs:complexType name="CharacteristicNominalType">
    <xs:sequence>
      <xs:element name="CharacteristicDefinitionId" type="qif:QIFIdType"/>
      <xs:element name="TargetValue" type="xs:decimal" minOccurs="0"/>
    </xs:sequence>
    <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
  </xs:complexType>

  <xs:complexType name="CharacteristicItemType">
    <xs:sequence>
      <xs:element name="Name" type="xs:string"/>
      <xs:element name="CharacteristicNominalId" type="qif:QIFIdType"/>
      <xs:element name="FeatureItemIds" type="qif:IdListType" minOccurs="0"/>
    </xs:sequence>
    <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
  </xs:complexType>

  <xs:element name="QIFDocument">
    <xs:complexType>
      <xs:sequence>
        <xs:element name="QPId" type="qif:QPIdType"/>
        <xs:element name="Header">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="Application">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="Name" type="xs:string"/>
                    <xs:element name="Version" type="xs:string" minOccurs="0"/>
                  </xs:sequence>
                </xs:complexType>
              </xs:element>
              <xs:element name="Description" type="xs:string" minOccurs="0"/>
              <xs:element name="ModelNumber" type="xs:string" minOccurs="0"/>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
        <xs:element name="StandardsDefinitions">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="Standard" maxOccurs="unbounded">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="Organization">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="Name" type="xs:string"/>
                        </xs:sequence>
                      </xs:complexType>
                    </xs:element>
                    <xs:element name="Designator" type="xs:string"/>
                  </xs:sequence>
                  <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
            <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
          </xs:complexType>
        </xs:element>
        <xs:element name="FileUnits">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="PrimaryUnits">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="LinearUnit">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="SIUnitName" type="xs:string"/>
                          <xs:element name="UnitName" type="xs:string"/>
                          <xs:element name="UnitConversion">
                            <xs:complexType>
                              <xs:sequence>
                                <xs:element name="Factor" type="xs:decimal"/>
                              </xs:sequence>
                            </xs:complexType>
                          </xs:element>
                        </xs:sequence>
                      </xs:complexType>
                    </xs:element>
                    <xs:element name="AngularUnit">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="SIUnitName" type="xs:string"/>
                          <xs:element name="UnitName" type="xs:string"/>
                        </xs:sequence>
                      </xs:complexType>
                    </xs:element>
                  </xs:sequence>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
        <xs:element name="DatumDefinitions">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="DatumDefinition" maxOccurs="unbounded">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="DatumLabel" type="xs:string"/>
                  </xs:sequence>
                  <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
            <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
          </xs:complexType>
        </xs:element>
        <xs:element name="DatumReferenceFrames">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="DatumReferenceFrame" maxOccurs="unbounded">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="Datums">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="Datum" maxOccurs="unbounded">
                            <xs:complexType>
                              <xs:sequence>
                                <xs:element name="SimpleDatum">
                                  <xs:complexType>
                                    <xs:sequence>
                                      <xs:element name="DatumDefinitionId" type="qif:QIFIdType"/>
                                      <xs:element name="MaterialModifier" type="xs:string"/>
                                    </xs:sequence>
                                  </xs:complexType>
                                </xs:element>
                                <xs:element name="Precedence">
                                  <xs:complexType>
                                    <xs:sequence>
                                      <xs:element name="PrecedenceEnum" type="xs:string"/>
                                    </xs:sequence>
                                  </xs:complexType>
                                </xs:element>
                                <xs:element name="SequenceNumber" type="xs:positiveInteger"/>
                              </xs:sequence>
                            </xs:complexType>
                          </xs:element>
                        </xs:sequence>
                        <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                      </xs:complexType>
                    </xs:element>
                  </xs:sequence>
                  <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
            <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
          </xs:complexType>
        </xs:element>
        <xs:element name="Product">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="PartSet">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="Part" maxOccurs="unbounded">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="Name" type="xs:string"/>
                          <xs:element name="ModelNumber" type="xs:string"/>
                        </xs:sequence>
                        <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
                      </xs:complexType>
                    </xs:element>
                  </xs:sequence>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
        <xs:element name="Features" minOccurs="0">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="FeatureDefinitions">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
                    <xs:element name="PlaneFeatureDefinition">
                      <xs:complexType><xs:attribute name="id" type="qif:QIFIdType" use="required"/></xs:complexType>
                    </xs:element>
                    <xs:element name="CylinderFeatureDefinition">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="InternalExternal" type="xs:string"/>
                          <xs:element name="Diameter" type="xs:decimal" minOccurs="0"/>
                        </xs:sequence>
                        <xs:attribute name="id" type="qif:QIFIdType" use="required"/>
                      </xs:complexType>
                    </xs:element>
                    <xs:element name="ConeFeatureDefinition">
                      <xs:complexType><xs:attribute name="id" type="qif:QIFIdType" use="required"/></xs:complexType>
                    </xs:element>
                    <xs:element name="SphereFeatureDefinition">
                      <xs:complexType><xs:attribute name="id" type="qif:QIFIdType" use="required"/></xs:complexType>
                    </xs:element>
                    <xs:element name="TorusFeatureDefinition">
                      <xs:complexType><xs:attribute name="id" type="qif:QIFIdType" use="required"/></xs:complexType>
                    </xs:element>
                    <xs:element name="SurfaceFeatureDefinition">
                      <xs:complexType><xs:attribute name="id" type="qif:QIFIdType" use="required"/></xs:complexType>
                    </xs:element>
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
              <xs:element name="FeatureNominals">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
                    <xs:element name="PlaneFeatureNominal" type="qif:FeatureNominalType"/>
                    <xs:element name="CylinderFeatureNominal" type="qif:FeatureNominalType"/>
                    <xs:element name="ConeFeatureNominal" type="qif:FeatureNominalType"/>
                    <xs:element name="SphereFeatureNominal" type="qif:FeatureNominalType"/>
                    <xs:element name="TorusFeatureNominal" type="qif:FeatureNominalType"/>
                    <xs:element name="SurfaceFeatureNominal" type="qif:FeatureNominalType"/>
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
              <xs:element name="FeatureItems">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
                    <xs:element name="PlaneFeatureItem" type="qif:FeatureItemType"/>
                    <xs:element name="CylinderFeatureItem" type="qif:FeatureItemType"/>
                    <xs:element name="ConeFeatureItem" type="qif:FeatureItemType"/>
                    <xs:element name="SphereFeatureItem" type="qif:FeatureItemType"/>
                    <xs:element name="TorusFeatureItem" type="qif:FeatureItemType"/>
                    <xs:element name="SurfaceFeatureItem" type="qif:FeatureItemType"/>
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
        <xs:element name="Characteristics" minOccurs="0">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="CharacteristicDefinitions">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
{char_def_elements}
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
              <xs:element name="CharacteristicNominals">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
{char_nom_elements}
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
              <xs:element name="CharacteristicItems">
                <xs:complexType>
                  <xs:choice maxOccurs="unbounded">
{char_item_elements}
                  </xs:choice>
                  <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
        <xs:element name="Plan" minOccurs="0">
          <xs:complexType>
            <xs:sequence>
              <xs:element name="Plans">
                <xs:complexType>
                  <xs:sequence>
                    <xs:element name="UnorderedPlanRoot">
                      <xs:complexType>
                        <xs:sequence>
                          <xs:element name="Steps">
                            <xs:complexType>
                              <xs:sequence>
                                <xs:element name="MeasureEvaluateSpecified" maxOccurs="unbounded">
                                  <xs:complexType>
                                    <xs:sequence>
                                      <xs:element name="CharacteristicItemIds" type="qif:IdListType"/>
                                    </xs:sequence>
                                  </xs:complexType>
                                </xs:element>
                              </xs:sequence>
                              <xs:attribute name="n" type="xs:positiveInteger" use="required"/>
                            </xs:complexType>
                          </xs:element>
                        </xs:sequence>
                      </xs:complexType>
                    </xs:element>
                  </xs:sequence>
                </xs:complexType>
              </xs:element>
            </xs:sequence>
          </xs:complexType>
        </xs:element>
      </xs:sequence>
      <xs:attribute name="versionQIF" type="xs:string" use="required" fixed="3.0.0"/>
      <xs:attribute name="idMax" type="xs:positiveInteger" use="required"/>
    </xs:complexType>
  </xs:element>
</xs:schema>
"""


QIF_3_0_CORE_XSD: str = _build_qif_core_xsd()

_REF_TAG_NAMES = {
    "DatumDefinitionId",
    "DatumReferenceFrameId",
    "FeatureDefinitionId",
    "FeatureNominalId",
    "CharacteristicDefinitionId",
    "CharacteristicNominalId",
}
_ID_LIST_PARENTS = {"FeatureItemIds", "CharacteristicItemIds"}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _check_qif_referential_integrity(xml_text: str) -> Tuple[List[str], int, int, str]:
    errors: List[str] = []
    root = ET.fromstring(xml_text)
    version_qif = str(root.attrib.get("versionQIF", ""))
    try:
        id_max = int(root.attrib.get("idMax", "0"))
    except ValueError:
        id_max = 0
        errors.append("Invalid idMax attribute on QIFDocument")

    defined_ids: Dict[int, str] = {}
    for elem in root.iter():
        raw_id = elem.attrib.get("id")
        if raw_id is not None:
            try:
                val = int(raw_id)
            except ValueError:
                errors.append(f"Non-integer id='{raw_id}' on {_local_name(elem.tag)}")
                continue
            if val <= 0:
                errors.append(f"Non-positive id={val} on {_local_name(elem.tag)}")
            elif val in defined_ids:
                errors.append(f"Duplicate id={val} on {_local_name(elem.tag)} (already used by {defined_ids[val]})")
            else:
                defined_ids[val] = _local_name(elem.tag)
            if id_max > 0 and val > id_max:
                errors.append(f"Element {_local_name(elem.tag)} id={val} exceeds idMax={id_max}")

    for parent in root.iter():
        p_name = _local_name(parent.tag)
        for child in parent:
            c_name = _local_name(child.tag)
            if c_name in _REF_TAG_NAMES or (p_name in _ID_LIST_PARENTS and c_name == "Id"):
                ref_txt = (child.text or "").strip()
                try:
                    ref_id = int(ref_txt)
                except ValueError:
                    errors.append(f"Non-integer reference '{ref_txt}' in {p_name}/{c_name}")
                    continue
                if ref_id not in defined_ids:
                    errors.append(f"Dangling QIF reference {ref_id} in {p_name}/{c_name}")

    return errors, id_max, len(defined_ids), version_qif


def validate_qif_xml(xml_text: str, xsd_path: Optional[str] = None) -> Dict[str, Any]:
    """Validate QIF 3.0 XML against ISO 23952 XSD rules and QIF referential ID integrity."""
    if not XMLSCHEMA_AVAILABLE:
        return {
            "valid": False,
            "version_qif": "",
            "id_max": 0,
            "defined_id_count": 0,
            "errors": ["xmlschema is not installed"],
            "validator": "xmlschema_qif3",
        }

    import xmlschema

    errors: List[str] = []
    version_qif = ""
    id_max = 0
    defined_id_count = 0

    try:
        ref_errors, id_max, defined_id_count, version_qif = _check_qif_referential_integrity(xml_text)
        errors.extend(ref_errors)
    except ET.ParseError as exc:
        return {
            "valid": False,
            "version_qif": "",
            "id_max": 0,
            "defined_id_count": 0,
            "errors": [f"XML parse error: {exc}"],
            "validator": "xmlschema_qif3",
        }

    schema = xmlschema.XMLSchema(xsd_path) if xsd_path else xmlschema.XMLSchema(io.StringIO(QIF_3_0_CORE_XSD))
    for err in schema.iter_errors(io.StringIO(xml_text)):
        errors.append(str(err.reason or err))

    return {
        "valid": len(errors) == 0,
        "version_qif": version_qif,
        "id_max": id_max,
        "defined_id_count": defined_id_count,
        "errors": errors,
        "validator": "xmlschema_qif3",
    }


def validate_qif_file(qif_path: str, xsd_path: Optional[str] = None) -> Dict[str, Any]:
    """Read a QIF 3.0 XML file from disk and validate it."""
    if not os.path.exists(qif_path):
        return {
            "valid": False,
            "version_qif": "",
            "id_max": 0,
            "defined_id_count": 0,
            "errors": [f"QIF file not found: {qif_path}"],
            "validator": "xmlschema_qif3",
        }
    with open(qif_path, "r", encoding="utf-8") as handle:
        return validate_qif_xml(handle.read(), xsd_path=xsd_path)


def export_as9102_xlsx_python(report_data: Dict[str, Any], output_path: str) -> str:
    """Export an AS9102 Rev C Form 1/2/3 report dictionary to a formula-enabled .xlsx workbook via openpyxl."""
    if not OPENPYXL_AVAILABLE:
        raise ImportError("openpyxl is not installed")
    import openpyxl

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Form 1 - Part Accountability"

    form1 = report_data.get("form1", {})
    ws1.append(["AS9102 Rev C — Form 1: Part Number Accountability", "Value"])
    for label, key in (
        ("1. Part Number", "partNumber"),
        ("2. Part Name", "partName"),
        ("3. Serial Number", "serialNumber"),
        ("4. FAI Report Number", "faiReportNumber"),
        ("5. Drawing Number", "drawingNumber"),
        ("6. Drawing Revision", "drawingRevision"),
        ("7. Organization Name", "organizationName"),
        ("8. Supplier CAGE Code", "cageCode"),
        ("9. Quality Authority", "signatureAuthority"),
    ):
        ws1.append([label, str(form1.get(key, ""))])
    ws1.append(["Digital SHA-256 Seal", str(report_data.get("digitalSignatureSha256", ""))])
    ws1.append(["Timestamp (UTC)", str(report_data.get("timestampIso", ""))])

    ws2 = wb.create_sheet("Form 2 - Product Accountability")
    form2 = report_data.get("form2", {})
    ws2.append(["Field", "Details"])
    ws2.append(["Raw Material Spec", str(form2.get("materialSpec", ""))])
    ws2.append(["Certificate of Conformance", str(form2.get("materialCoc", ""))])
    ws2.append(["Special Processes", ", ".join(form2.get("specialProcesses") or []) or "N/A"])
    ws2.append(["Functional Test Reports", ", ".join(form2.get("functionalTestReports") or []) or "N/A"])

    ws3 = wb.create_sheet("Form 3 - Characteristics")
    ws3.append(
        [
            "Char #",
            "Balloon",
            "Feature Type",
            "Nominal",
            "Upper Tol",
            "Lower Tol",
            "Measured",
            "Deviation",
            "Tool Used",
            "Result",
            "Key Char",
        ]
    )
    entries = report_data.get("form3", [])
    for idx, entry in enumerate(entries, start=2):
        ws3.append(
            [
                int(entry.get("charIndex", idx - 1)),
                str(entry.get("balloonNumber", "")),
                str(entry.get("featureType", "")),
                float(entry.get("nominal", 0.0)),
                float(entry.get("upperTol", 0.0)),
                float(entry.get("lowerTol", 0.0)),
                float(entry.get("measured", 0.0)),
                f"=G{idx}-D{idx}",
                str(entry.get("toolUsed", "")),
                f'=IF(AND(G{idx}>=D{idx}+F{idx}-0.000001,G{idx}<=D{idx}+E{idx}+0.000001),"PASS","FAIL")',
                "YES" if entry.get("isKeyCharacteristic") else "NO",
            ]
        )

    last_row = max(2, len(entries) + 1)
    summary_row = last_row + 2
    ws3.cell(row=summary_row, column=1, value="FAI SUMMARY")
    ws3.cell(row=summary_row, column=9, value="PASS COUNT")
    ws3.cell(row=summary_row, column=10, value=f'=COUNTIF(J2:J{last_row},"PASS")')
    ws3.cell(row=summary_row + 1, column=9, value="FAIL COUNT")
    ws3.cell(row=summary_row + 1, column=10, value=f'=COUNTIF(J2:J{last_row},"FAIL")')

    wb.save(output_path)
    return output_path

import openpyxl
import pytest

from tools.extractor.qif_validator import (
    OPENPYXL_AVAILABLE,
    XMLSCHEMA_AVAILABLE,
    export_as9102_xlsx_python,
    validate_qif_xml,
)


def _sample_qif_3_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<QIFDocument versionQIF="3.0.0" idMax="18" xmlns="http://qifstandards.org/xsd/qif3">
  <QPId>12345678-1234-4123-8123-1234567890ab</QPId>
  <Header>
    <Application>
      <Name>Nuper Ortho Sovereign Metrology Compiler</Name>
      <Version>0.1.0</Version>
    </Application>
    <Description>ISO 23952 QIF 3.0 + AS9102 MBD Inspection Plan for VALVE_BODY</Description>
  </Header>
  <StandardsDefinitions n="2">
    <Standard id="1">
      <Organization><Name>ASME</Name></Organization>
      <Designator>Y14.5-2018</Designator>
    </Standard>
    <Standard id="2">
      <Organization><Name>ISO</Name></Organization>
      <Designator>ISO 23952:2020</Designator>
    </Standard>
  </StandardsDefinitions>
  <FileUnits>
    <PrimaryUnits>
      <LinearUnit>
        <SIUnitName>meter</SIUnitName>
        <UnitName>mm</UnitName>
        <UnitConversion><Factor>0.001</Factor></UnitConversion>
      </LinearUnit>
      <AngularUnit>
        <SIUnitName>radian</SIUnitName>
        <UnitName>degree</UnitName>
      </AngularUnit>
    </PrimaryUnits>
  </FileUnits>
  <DatumDefinitions n="3">
    <DatumDefinition id="3"><DatumLabel>A</DatumLabel></DatumDefinition>
    <DatumDefinition id="4"><DatumLabel>B</DatumLabel></DatumDefinition>
    <DatumDefinition id="5"><DatumLabel>C</DatumLabel></DatumDefinition>
  </DatumDefinitions>
  <DatumReferenceFrames n="1">
    <DatumReferenceFrame id="6">
      <Datums n="3">
        <Datum>
          <SimpleDatum>
            <DatumDefinitionId>3</DatumDefinitionId>
            <MaterialModifier>NONE</MaterialModifier>
          </SimpleDatum>
          <Precedence><PrecedenceEnum>PRIMARY</PrecedenceEnum></Precedence>
          <SequenceNumber>1</SequenceNumber>
        </Datum>
        <Datum>
          <SimpleDatum>
            <DatumDefinitionId>4</DatumDefinitionId>
            <MaterialModifier>NONE</MaterialModifier>
          </SimpleDatum>
          <Precedence><PrecedenceEnum>SECONDARY</PrecedenceEnum></Precedence>
          <SequenceNumber>2</SequenceNumber>
        </Datum>
        <Datum>
          <SimpleDatum>
            <DatumDefinitionId>5</DatumDefinitionId>
            <MaterialModifier>NONE</MaterialModifier>
          </SimpleDatum>
          <Precedence><PrecedenceEnum>TERTIARY</PrecedenceEnum></Precedence>
          <SequenceNumber>3</SequenceNumber>
        </Datum>
      </Datums>
    </DatumReferenceFrame>
  </DatumReferenceFrames>
  <Product>
    <PartSet n="1">
      <Part id="7">
        <Name>VALVE_BODY</Name>
        <ModelNumber>valve.step</ModelNumber>
      </Part>
    </PartSet>
  </Product>
  <Features>
    <FeatureDefinitions n="2">
      <PlaneFeatureDefinition id="8"/>
      <CylinderFeatureDefinition id="11">
        <InternalExternal>INTERNAL</InternalExternal>
        <Diameter>20.0000</Diameter>
      </CylinderFeatureDefinition>
    </FeatureDefinitions>
    <FeatureNominals n="2">
      <PlaneFeatureNominal id="9">
        <FeatureDefinitionId>8</FeatureDefinitionId>
        <Location>0.0000 0.0000 20.0000</Location>
        <Normal>0.0000 0.0000 1.0000</Normal>
      </PlaneFeatureNominal>
      <CylinderFeatureNominal id="12">
        <FeatureDefinitionId>11</FeatureDefinitionId>
        <Location>25.0000 25.0000 10.0000</Location>
        <Normal>0.0000 0.0000 1.0000</Normal>
      </CylinderFeatureNominal>
    </FeatureNominals>
    <FeatureItems n="2">
      <PlaneFeatureItem id="10">
        <FeatureNominalId>9</FeatureNominalId>
        <FeatureName>PLN_DATUM_A</FeatureName>
      </PlaneFeatureItem>
      <CylinderFeatureItem id="13">
        <FeatureNominalId>12</FeatureNominalId>
        <FeatureName>BORE_H7_20</FeatureName>
      </CylinderFeatureItem>
    </FeatureItems>
  </Features>
  <Characteristics>
    <CharacteristicDefinitions n="2">
      <DiameterCharacteristicDefinition id="14">
        <Tolerance>
          <MaxValue>0.0210</MaxValue>
          <MinValue>0.0000</MinValue>
        </Tolerance>
      </DiameterCharacteristicDefinition>
      <SurfaceProfileCharacteristicDefinition id="17">
        <ToleranceValue>0.4000</ToleranceValue>
        <OuterDisposition>0.1500</OuterDisposition>
        <DatumReferenceFrameId>6</DatumReferenceFrameId>
        <Description>SURFACE_PROFILE [A|B|C]</Description>
        <MaterialCondition>NONE</MaterialCondition>
      </SurfaceProfileCharacteristicDefinition>
    </CharacteristicDefinitions>
    <CharacteristicNominals n="2">
      <DiameterCharacteristicNominal id="15">
        <CharacteristicDefinitionId>14</CharacteristicDefinitionId>
        <TargetValue>20.0000</TargetValue>
      </DiameterCharacteristicNominal>
      <SurfaceProfileCharacteristicNominal id="18">
        <CharacteristicDefinitionId>17</CharacteristicDefinitionId>
      </SurfaceProfileCharacteristicNominal>
    </CharacteristicNominals>
    <CharacteristicItems n="2">
      <DiameterCharacteristicItem id="16">
        <Name>TOL_101</Name>
        <CharacteristicNominalId>15</CharacteristicNominalId>
        <FeatureItemIds n="1"><Id>13</Id></FeatureItemIds>
      </DiameterCharacteristicItem>
      <SurfaceProfileCharacteristicItem id="19">
        <Name>TOL_102</Name>
        <CharacteristicNominalId>18</CharacteristicNominalId>
        <FeatureItemIds n="1"><Id>10</Id></FeatureItemIds>
      </SurfaceProfileCharacteristicItem>
    </CharacteristicItems>
  </Characteristics>
  <Plan>
    <Plans>
      <UnorderedPlanRoot>
        <Steps n="2">
          <MeasureEvaluateSpecified>
            <CharacteristicItemIds n="1"><Id>16</Id></CharacteristicItemIds>
          </MeasureEvaluateSpecified>
          <MeasureEvaluateSpecified>
            <CharacteristicItemIds n="1"><Id>19</Id></CharacteristicItemIds>
          </MeasureEvaluateSpecified>
        </Steps>
      </UnorderedPlanRoot>
    </Plans>
  </Plan>
</QIFDocument>
""".replace('idMax="18"', 'idMax="19"')


def test_qif_validator_accepts_emitter_conforming_xml():
    assert XMLSCHEMA_AVAILABLE is True
    res = validate_qif_xml(_sample_qif_3_xml())
    assert res["valid"] is True, res["errors"]
    assert res["errors"] == []
    assert res["version_qif"] == "3.0.0"
    assert res["defined_id_count"] == 19


def test_qif_validator_rejects_schema_and_referential_errors():
    xml = _sample_qif_3_xml()

    bad_version = validate_qif_xml(xml.replace('versionQIF="3.0.0"', 'versionQIF="2.1.0"'))
    assert bad_version["valid"] is False

    dangling = validate_qif_xml(xml.replace("<Id>13</Id>", "<Id>9999</Id>"))
    assert dangling["valid"] is False
    assert any("9999" in err for err in dangling["errors"])

    dup_id = validate_qif_xml(xml.replace('<PlaneFeatureDefinition id="8"/>', '<PlaneFeatureDefinition id="7"/>'))
    assert dup_id["valid"] is False
    assert any("Duplicate" in err or "idMax" in err or "id=" in err for err in dup_id["errors"])


def test_export_as9102_xlsx_python_roundtrip(tmp_path):
    assert OPENPYXL_AVAILABLE is True
    out_xlsx = tmp_path / "as9102_fai_report.xlsx"
    report = {
        "form1": {
            "partNumber": "PN-900-AERO",
            "partName": "Turbine Housing",
            "serialNumber": "SN-0042",
            "faiReportNumber": "FAI-2026-09",
            "drawingNumber": "DWG-900",
            "drawingRevision": "C",
            "organizationName": "Nuper Aerospace",
            "cageCode": "9A1B2",
            "signatureAuthority": "Quality Director",
        },
        "form2": {
            "materialSpec": "AMS 4911 Ti-6Al-4V",
            "materialCoc": "COC-2026-771",
            "specialProcesses": ["Stress Relief", "Anodizing"],
            "functionalTestReports": ["FTR-100"],
        },
        "form3": [
            {
                "charIndex": 1,
                "balloonNumber": "#1",
                "featureType": "DIAMETER",
                "nominal": 20.0,
                "upperTol": 0.021,
                "lowerTol": 0.0,
                "measured": 20.010,
                "toolUsed": "CMM - PH10M/TP20",
                "isKeyCharacteristic": True,
            },
            {
                "charIndex": 2,
                "balloonNumber": "#2",
                "featureType": "LINEAR",
                "nominal": 50.0,
                "upperTol": 0.050,
                "lowerTol": -0.050,
                "measured": 50.080,
                "toolUsed": "CMM - PH10M/TP20",
                "isKeyCharacteristic": False,
            },
        ],
        "digitalSignatureSha256": "DEADBEEF" * 8,
        "timestampIso": "2026-11-27T21:55:00Z",
    }

    export_as9102_xlsx_python(report, str(out_xlsx))
    assert out_xlsx.exists()

    wb = openpyxl.load_workbook(str(out_xlsx), data_only=False)
    assert wb.sheetnames == [
        "Form 1 - Part Accountability",
        "Form 2 - Product Accountability",
        "Form 3 - Characteristics",
    ]
    ws1 = wb["Form 1 - Part Accountability"]
    assert ws1["B2"].value == "PN-900-AERO"

    ws3 = wb["Form 3 - Characteristics"]
    assert ws3["H2"].value == "=G2-D2"
    assert "IF(AND(" in str(ws3["J2"].value)
    assert ws3["J5"].value == '=COUNTIF(J2:J3,"PASS")'
    assert ws3["J6"].value == '=COUNTIF(J2:J3,"FAIL")'

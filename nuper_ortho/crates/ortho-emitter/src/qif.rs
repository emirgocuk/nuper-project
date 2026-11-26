//! # ortho-emitter::qif
//!
//! QIF 3.0 (Quality Information Framework — ISO 23952:2020) XML Çıktı Motoru.
//! Havacılık ve savunma sanayii AS9102 + MBD uyumlu teftiş planını
//! standart QIF 3.0 XML şemasına uygun olarak derler.

use std::collections::HashMap;
use std::fmt::Write;
use ortho_ast::{
    FeatureType, InspectionPlan, MaterialModifier, ProfileZoneDisposition, ToleranceType,
};
use ortho_router::CertifiedCollisionFreeTrajectory;
use thiserror::Error;

#[derive(Error, Debug)]
pub enum QifError {
    #[error("QIF XML biçimlendirme hatası: {0}")]
    FormatError(#[from] std::fmt::Error),
}

fn xml_escape(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for ch in input.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&apos;"),
            _ => out.push(ch),
        }
    }
    out
}

fn deterministic_qpid(seed: &str) -> String {
    let mut h1: u64 = 0xcbf29ce484222325;
    let mut h2: u64 = 0x100000001b3;
    for b in seed.as_bytes() {
        h1 ^= u64::from(*b);
        h1 = h1.wrapping_mul(0x100000001b3);
        h2 = h2.wrapping_mul(6364136223846793005).wrapping_add(u64::from(*b));
    }
    let hex = format!("{h1:016x}{h2:016x}");
    format!(
        "{}-{}-4{}-{}-{}",
        &hex[0..8],
        &hex[8..12],
        &hex[13..16],
        &hex[16..20],
        &hex[20..32]
    )
}

fn material_modifier_str(m: MaterialModifier) -> &'static str {
    match m {
        MaterialModifier::RFS => "NONE",
        MaterialModifier::MMC => "MAXIMUM",
        MaterialModifier::LMC => "LEAST",
    }
}

pub struct QifEmitter;

impl Default for QifEmitter {
    fn default() -> Self {
        Self::new()
    }
}

impl QifEmitter {
    pub fn new() -> Self {
        Self
    }

    pub fn emit_qif_xml(&self, plan: &InspectionPlan) -> Result<String, QifError> {
        self.emit_qif_xml_with_trajectory(plan, None)
    }

    pub fn emit_qif_xml_with_trajectory(
        &self,
        plan: &InspectionPlan,
        trajectory: Option<&CertifiedCollisionFreeTrajectory>,
    ) -> Result<String, QifError> {
        let mut next_id: u32 = 1;
        let mut alloc_id = || -> u32 {
            let id = next_id;
            next_id = next_id.saturating_add(1);
            id
        };

        let std_asme_id = alloc_id();
        let std_qif_id = alloc_id();
        let datum_a_id = alloc_id();
        let datum_b_id = alloc_id();
        let datum_c_id = alloc_id();
        let drf_id = alloc_id();
        let part_id = alloc_id();

        struct QifFeatureIds {
            feature_id: u32,
            feature_type: FeatureType,
            def_id: u32,
            nom_id: u32,
            item_id: u32,
        }

        let mut feat_records: Vec<QifFeatureIds> = Vec::new();
        let mut feat_item_map: HashMap<u32, u32> = HashMap::new();
        for feature in &plan.features {
            if feature.is_unmatched() {
                continue;
            }
            let def_id = alloc_id();
            let nom_id = alloc_id();
            let item_id = alloc_id();
            feat_item_map.insert(feature.id, item_id);
            feat_records.push(QifFeatureIds {
                feature_id: feature.id,
                feature_type: feature.feature_type,
                def_id,
                nom_id,
                item_id,
            });
        }

        struct QifCharIds {
            tol_idx: usize,
            def_id: u32,
            nom_id: u32,
            item_id: u32,
            feat_item_id: Option<u32>,
        }

        let mut char_records: Vec<QifCharIds> = Vec::with_capacity(plan.tolerances.len());
        for (idx, tol) in plan.tolerances.iter().enumerate() {
            let def_id = alloc_id();
            let nom_id = alloc_id();
            let item_id = alloc_id();
            let feat_item_id = feat_item_map.get(&tol.feature_id).copied();
            char_records.push(QifCharIds {
                tol_idx: idx,
                def_id,
                nom_id,
                item_id,
                feat_item_id,
            });
        }

        let id_max = next_id.saturating_sub(1);
        let qpid = deterministic_qpid(&format!("{}:{}", plan.part_name, plan.cad_source_file));
        let mut xml = String::with_capacity(8192);

        writeln!(xml, r#"<?xml version="1.0" encoding="UTF-8"?>"#)?;
        writeln!(
            xml,
            r#"<QIFDocument versionQIF="3.0.0" idMax="{}" xmlns="http://qifstandards.org/xsd/qif3">"#,
            id_max
        )?;
        writeln!(xml, "  <QPId>{}</QPId>", qpid)?;
        writeln!(xml, "  <Header>")?;
        writeln!(xml, "    <Application>")?;
        writeln!(xml, "      <Name>Nuper Ortho Sovereign Metrology Compiler</Name>")?;
        writeln!(xml, "      <Version>0.1.0</Version>")?;
        writeln!(xml, "    </Application>")?;
        writeln!(
            xml,
            "    <Description>ISO 23952 QIF 3.0 + AS9102 MBD Inspection Plan for {}</Description>",
            xml_escape(&plan.part_name)
        )?;
        if let Some(traj) = trajectory {
            let seal: String = traj
                .verification_hash
                .iter()
                .map(|b| format!("{b:02X}"))
                .collect();
            writeln!(xml, "    <ModelNumber>AUDIT_SHA256:{}</ModelNumber>", seal)?;
        }
        writeln!(xml, "  </Header>")?;

        writeln!(xml, "  <StandardsDefinitions n=\"2\">")?;
        writeln!(xml, r#"    <Standard id="{}">"#, std_asme_id)?;
        writeln!(xml, "      <Organization><Name>ASME</Name></Organization>")?;
        writeln!(xml, "      <Designator>Y14.5-2018</Designator>")?;
        writeln!(xml, "    </Standard>")?;
        writeln!(xml, r#"    <Standard id="{}">"#, std_qif_id)?;
        writeln!(xml, "      <Organization><Name>ISO</Name></Organization>")?;
        writeln!(xml, "      <Designator>ISO 23952:2020</Designator>")?;
        writeln!(xml, "    </Standard>")?;
        writeln!(xml, "  </StandardsDefinitions>")?;

        writeln!(xml, "  <FileUnits>")?;
        writeln!(xml, "    <PrimaryUnits>")?;
        writeln!(xml, "      <LinearUnit>")?;
        writeln!(xml, "        <SIUnitName>meter</SIUnitName>")?;
        writeln!(xml, "        <UnitName>mm</UnitName>")?;
        writeln!(xml, "        <UnitConversion><Factor>0.001</Factor></UnitConversion>")?;
        writeln!(xml, "      </LinearUnit>")?;
        writeln!(xml, "      <AngularUnit>")?;
        writeln!(xml, "        <SIUnitName>radian</SIUnitName>")?;
        writeln!(xml, "        <UnitName>degree</UnitName>")?;
        writeln!(xml, "      </AngularUnit>")?;
        writeln!(xml, "    </PrimaryUnits>")?;
        writeln!(xml, "  </FileUnits>")?;

        writeln!(xml, "  <DatumDefinitions n=\"3\">")?;
        for (did, lbl) in [(datum_a_id, "A"), (datum_b_id, "B"), (datum_c_id, "C")] {
            writeln!(xml, r#"    <DatumDefinition id="{}">"#, did)?;
            writeln!(xml, "      <DatumLabel>{}</DatumLabel>", lbl)?;
            writeln!(xml, "    </DatumDefinition>")?;
        }
        writeln!(xml, "  </DatumDefinitions>")?;

        writeln!(xml, "  <DatumReferenceFrames n=\"1\">")?;
        writeln!(xml, r#"    <DatumReferenceFrame id="{}">"#, drf_id)?;
        writeln!(xml, "      <Datums n=\"3\">")?;
        for (idx, (did, prec)) in [
            (datum_a_id, "PRIMARY"),
            (datum_b_id, "SECONDARY"),
            (datum_c_id, "TERTIARY"),
        ]
        .iter()
        .enumerate()
        {
            writeln!(xml, "        <Datum>")?;
            writeln!(xml, "          <SimpleDatum>")?;
            writeln!(xml, "            <DatumDefinitionId>{}</DatumDefinitionId>", did)?;
            writeln!(xml, "            <MaterialModifier>NONE</MaterialModifier>")?;
            writeln!(xml, "          </SimpleDatum>")?;
            writeln!(xml, "          <Precedence><PrecedenceEnum>{}</PrecedenceEnum></Precedence>", prec)?;
            writeln!(xml, "          <SequenceNumber>{}</SequenceNumber>", idx + 1)?;
            writeln!(xml, "        </Datum>")?;
        }
        writeln!(xml, "      </Datums>")?;
        writeln!(xml, "    </DatumReferenceFrame>")?;
        writeln!(xml, "  </DatumReferenceFrames>")?;

        writeln!(xml, "  <Product>")?;
        writeln!(xml, "    <PartSet n=\"1\">")?;
        writeln!(xml, r#"      <Part id="{}">"#, part_id)?;
        writeln!(xml, "        <Name>{}</Name>", xml_escape(&plan.part_name))?;
        writeln!(xml, "        <ModelNumber>{}</ModelNumber>", xml_escape(&plan.cad_source_file))?;
        writeln!(xml, "      </Part>")?;
        writeln!(xml, "    </PartSet>")?;
        writeln!(xml, "  </Product>")?;

        if !feat_records.is_empty() {
            writeln!(xml, "  <Features>")?;
            writeln!(xml, r#"    <FeatureDefinitions n="{}">"#, feat_records.len())?;
            for rec in &feat_records {
                let feature = &plan.features.iter().find(|f| f.id == rec.feature_id);
                if let Some(f) = feature {
                    match rec.feature_type {
                        FeatureType::Plane => {
                            writeln!(xml, r#"      <PlaneFeatureDefinition id="{}"/>"#, rec.def_id)?;
                        }
                        FeatureType::InternalCylinder => {
                            writeln!(xml, r#"      <CylinderFeatureDefinition id="{}">"#, rec.def_id)?;
                            writeln!(xml, "        <InternalExternal>INTERNAL</InternalExternal>")?;
                            if let Some(d) = f.diameter {
                                writeln!(xml, "        <Diameter>{:.4}</Diameter>", d)?;
                            }
                            writeln!(xml, "      </CylinderFeatureDefinition>")?;
                        }
                        FeatureType::ExternalCylinder => {
                            writeln!(xml, r#"      <CylinderFeatureDefinition id="{}">"#, rec.def_id)?;
                            writeln!(xml, "        <InternalExternal>EXTERNAL</InternalExternal>")?;
                            if let Some(d) = f.diameter {
                                writeln!(xml, "        <Diameter>{:.4}</Diameter>", d)?;
                            }
                            writeln!(xml, "      </CylinderFeatureDefinition>")?;
                        }
                        FeatureType::Cone => {
                            writeln!(xml, r#"      <ConeFeatureDefinition id="{}"/>"#, rec.def_id)?;
                        }
                        FeatureType::Sphere => {
                            writeln!(xml, r#"      <SphereFeatureDefinition id="{}"/>"#, rec.def_id)?;
                        }
                        FeatureType::Torus => {
                            writeln!(xml, r#"      <TorusFeatureDefinition id="{}"/>"#, rec.def_id)?;
                        }
                        FeatureType::FreeformBSpline => {
                            writeln!(xml, r#"      <SurfaceFeatureDefinition id="{}"/>"#, rec.def_id)?;
                        }
                    }
                }
            }
            writeln!(xml, "    </FeatureDefinitions>")?;

            writeln!(xml, r#"    <FeatureNominals n="{}">"#, feat_records.len())?;
            for rec in &feat_records {
                if let Some(f) = plan.features.iter().find(|item| item.id == rec.feature_id) {
                    let tag = match rec.feature_type {
                        FeatureType::Plane => "PlaneFeatureNominal",
                        FeatureType::InternalCylinder | FeatureType::ExternalCylinder => "CylinderFeatureNominal",
                        FeatureType::Cone => "ConeFeatureNominal",
                        FeatureType::Sphere => "SphereFeatureNominal",
                        FeatureType::Torus => "TorusFeatureNominal",
                        FeatureType::FreeformBSpline => "SurfaceFeatureNominal",
                    };
                    writeln!(xml, r#"      <{} id="{}">"#, tag, rec.nom_id)?;
                    writeln!(xml, "        <FeatureDefinitionId>{}</FeatureDefinitionId>", rec.def_id)?;
                    writeln!(
                        xml,
                        "        <Location>{:.4} {:.4} {:.4}</Location>",
                        f.centroid.x, f.centroid.y, f.centroid.z
                    )?;
                    let dir = f.axis_vector.unwrap_or(f.normal_vector);
                    writeln!(
                        xml,
                        "        <Normal>{:.4} {:.4} {:.4}</Normal>",
                        dir.x, dir.y, dir.z
                    )?;
                    writeln!(xml, "      </{}>", tag)?;
                }
            }
            writeln!(xml, "    </FeatureNominals>")?;

            writeln!(xml, r#"    <FeatureItems n="{}">"#, feat_records.len())?;
            for rec in &feat_records {
                if let Some(f) = plan.features.iter().find(|item| item.id == rec.feature_id) {
                    let tag = match rec.feature_type {
                        FeatureType::Plane => "PlaneFeatureItem",
                        FeatureType::InternalCylinder | FeatureType::ExternalCylinder => "CylinderFeatureItem",
                        FeatureType::Cone => "ConeFeatureItem",
                        FeatureType::Sphere => "SphereFeatureItem",
                        FeatureType::Torus => "TorusFeatureItem",
                        FeatureType::FreeformBSpline => "SurfaceFeatureItem",
                    };
                    writeln!(xml, r#"      <{} id="{}">"#, tag, rec.item_id)?;
                    writeln!(xml, "        <FeatureNominalId>{}</FeatureNominalId>", rec.nom_id)?;
                    writeln!(xml, "        <FeatureName>{}</FeatureName>", xml_escape(&f.name))?;
                    writeln!(xml, "      </{}>", tag)?;
                }
            }
            writeln!(xml, "    </FeatureItems>")?;
            writeln!(xml, "  </Features>")?;
        }

        if !char_records.is_empty() {
            writeln!(xml, "  <Characteristics>")?;
            writeln!(xml, r#"    <CharacteristicDefinitions n="{}">"#, char_records.len())?;
            for rec in &char_records {
                let tol = &plan.tolerances[rec.tol_idx];
                let (def_tag, nom_kind) = match tol.tolerance_type {
                    ToleranceType::Diameter => ("DiameterCharacteristicDefinition", "DIAMETER"),
                    ToleranceType::Position => ("PositionCharacteristicDefinition", "POSITION"),
                    ToleranceType::Flatness => ("FlatnessCharacteristicDefinition", "FLATNESS"),
                    ToleranceType::Perpendicularity => ("PerpendicularityCharacteristicDefinition", "PERPENDICULARITY"),
                    ToleranceType::Parallelism => ("ParallelismCharacteristicDefinition", "PARALLELISM"),
                    ToleranceType::Concentricity => ("ConcentricityCharacteristicDefinition", "CONCENTRICITY"),
                    ToleranceType::Cylindricity => ("CylindricityCharacteristicDefinition", "CYLINDRICITY"),
                    ToleranceType::Circularity => ("CircularityCharacteristicDefinition", "CIRCULARITY"),
                    ToleranceType::CircularRunout => ("CircularRunoutCharacteristicDefinition", "CIRCULAR_RUNOUT"),
                    ToleranceType::TotalRunout => ("TotalRunoutCharacteristicDefinition", "TOTAL_RUNOUT"),
                    ToleranceType::ProfileOfSurface => ("SurfaceProfileCharacteristicDefinition", "SURFACE_PROFILE"),
                    ToleranceType::ProfileOfLine => ("LineProfileCharacteristicDefinition", "LINE_PROFILE"),
                    ToleranceType::Symmetry => ("SymmetryCharacteristicDefinition", "SYMMETRY"),
                };
                writeln!(xml, r#"      <{} id="{}">"#, def_tag, rec.def_id)?;
                if tol.tolerance_type == ToleranceType::Diameter {
                    writeln!(xml, "        <Tolerance>")?;
                    writeln!(xml, "          <MaxValue>{:.4}</MaxValue>", tol.upper_tolerance)?;
                    writeln!(xml, "          <MinValue>{:.4}</MinValue>", tol.lower_tolerance)?;
                    writeln!(xml, "        </Tolerance>")?;
                } else {
                    let zone = if let Some(ProfileZoneDisposition::UnequallyDisposed { total_width, .. }) = tol.profile_disposition {
                        total_width
                    } else {
                        (tol.upper_tolerance - tol.lower_tolerance).abs().max(tol.upper_tolerance.abs())
                    };
                    writeln!(xml, "        <ToleranceValue>{:.4}</ToleranceValue>", zone)?;
                    if let Some(ProfileZoneDisposition::UnequallyDisposed { outward_offset, .. }) = tol.profile_disposition {
                        writeln!(xml, "        <OuterDisposition>{:.4}</OuterDisposition>", outward_offset)?;
                    }
                    if !tol.datum_precedence.is_empty() {
                        writeln!(xml, "        <DatumReferenceFrameId>{}</DatumReferenceFrameId>", drf_id)?;
                        let d_chain: Vec<String> = tol.datum_precedence.iter().map(|d| d.to_string()).collect();
                        writeln!(xml, "        <Description>{} [{}]</Description>", nom_kind, xml_escape(&d_chain.join("|")))?;
                    }
                    writeln!(xml, "        <MaterialCondition>{}</MaterialCondition>", material_modifier_str(tol.material_modifier))?;
                }
                writeln!(xml, "      </{}>", def_tag)?;
            }
            writeln!(xml, "    </CharacteristicDefinitions>")?;

            writeln!(xml, r#"    <CharacteristicNominals n="{}">"#, char_records.len())?;
            for rec in &char_records {
                let tol = &plan.tolerances[rec.tol_idx];
                let nom_tag = match tol.tolerance_type {
                    ToleranceType::Diameter => "DiameterCharacteristicNominal",
                    ToleranceType::Position => "PositionCharacteristicNominal",
                    ToleranceType::Flatness => "FlatnessCharacteristicNominal",
                    ToleranceType::Perpendicularity => "PerpendicularityCharacteristicNominal",
                    ToleranceType::Parallelism => "ParallelismCharacteristicNominal",
                    ToleranceType::Concentricity => "ConcentricityCharacteristicNominal",
                    ToleranceType::Cylindricity => "CylindricityCharacteristicNominal",
                    ToleranceType::Circularity => "CircularityCharacteristicNominal",
                    ToleranceType::CircularRunout => "CircularRunoutCharacteristicNominal",
                    ToleranceType::TotalRunout => "TotalRunoutCharacteristicNominal",
                    ToleranceType::ProfileOfSurface => "SurfaceProfileCharacteristicNominal",
                    ToleranceType::ProfileOfLine => "LineProfileCharacteristicNominal",
                    ToleranceType::Symmetry => "SymmetryCharacteristicNominal",
                };
                writeln!(xml, r#"      <{} id="{}">"#, nom_tag, rec.nom_id)?;
                writeln!(xml, "        <CharacteristicDefinitionId>{}</CharacteristicDefinitionId>", rec.def_id)?;
                if tol.tolerance_type == ToleranceType::Diameter {
                    writeln!(xml, "        <TargetValue>{:.4}</TargetValue>", tol.nominal_value)?;
                }
                writeln!(xml, "      </{}>", nom_tag)?;
            }
            writeln!(xml, "    </CharacteristicNominals>")?;

            writeln!(xml, r#"    <CharacteristicItems n="{}">"#, char_records.len())?;
            for rec in &char_records {
                let tol = &plan.tolerances[rec.tol_idx];
                let item_tag = match tol.tolerance_type {
                    ToleranceType::Diameter => "DiameterCharacteristicItem",
                    ToleranceType::Position => "PositionCharacteristicItem",
                    ToleranceType::Flatness => "FlatnessCharacteristicItem",
                    ToleranceType::Perpendicularity => "PerpendicularityCharacteristicItem",
                    ToleranceType::Parallelism => "ParallelismCharacteristicItem",
                    ToleranceType::Concentricity => "ConcentricityCharacteristicItem",
                    ToleranceType::Cylindricity => "CylindricityCharacteristicItem",
                    ToleranceType::Circularity => "CircularityCharacteristicItem",
                    ToleranceType::CircularRunout => "CircularRunoutCharacteristicItem",
                    ToleranceType::TotalRunout => "TotalRunoutCharacteristicItem",
                    ToleranceType::ProfileOfSurface => "SurfaceProfileCharacteristicItem",
                    ToleranceType::ProfileOfLine => "LineProfileCharacteristicItem",
                    ToleranceType::Symmetry => "SymmetryCharacteristicItem",
                };
                writeln!(xml, r#"      <{} id="{}">"#, item_tag, rec.item_id)?;
                writeln!(xml, "        <Name>TOL_{}</Name>", tol.id)?;
                writeln!(xml, "        <CharacteristicNominalId>{}</CharacteristicNominalId>", rec.nom_id)?;
                if let Some(fid) = rec.feat_item_id {
                    writeln!(xml, "        <FeatureItemIds n=\"1\"><Id>{}</Id></FeatureItemIds>", fid)?;
                }
                writeln!(xml, "      </{}>", item_tag)?;
            }
            writeln!(xml, "    </CharacteristicItems>")?;
            writeln!(xml, "  </Characteristics>")?;

            writeln!(xml, "  <Plan>")?;
            writeln!(xml, "    <Plans>")?;
            writeln!(xml, "      <UnorderedPlanRoot>")?;
            writeln!(xml, r#"        <Steps n="{}">"#, char_records.len())?;
            for rec in &char_records {
                writeln!(xml, "          <MeasureEvaluateSpecified>")?;
                writeln!(xml, "            <CharacteristicItemIds n=\"1\"><Id>{}</Id></CharacteristicItemIds>", rec.item_id)?;
                writeln!(xml, "          </MeasureEvaluateSpecified>")?;
            }
            writeln!(xml, "        </Steps>")?;
            writeln!(xml, "      </UnorderedPlanRoot>")?;
            writeln!(xml, "    </Plans>")?;
            writeln!(xml, "  </Plan>")?;
        }

        writeln!(xml, "</QIFDocument>")?;
        Ok(xml)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use glam::DVec3;
    use ortho_ast::{
        DatumLabel, DatumReferenceFrame, GeometricFeature, ProfileZoneDisposition,
        ToleranceConstraint,
    };

    #[test]
    fn test_qif_3_0_xml_export_complete_mbd() {
        let drf = DatumReferenceFrame::new_3_2_1("PCS_1", 1, 2, 3);
        let mut plan = InspectionPlan::new("VALVE_BODY & <TEST>", "valve.step", drf);

        let top_plane = GeometricFeature::new_plane(
            1,
            "PLN_DATUM_A",
            DVec3::new(0.0, 0.0, 20.0),
            DVec3::Z,
            2400.0,
            5.0,
        )
        .expect("valid plane");

        let bore = GeometricFeature::new_internal_cylinder(
            4,
            "BORE_H7_20",
            DVec3::new(25.0, 25.0, 10.0),
            DVec3::Z,
            20.0,
            20.0,
            1256.6,
            6.0,
        )
        .expect("valid bore");

        let boss = GeometricFeature::new_external_cylinder(
            5,
            "BOSS_SHAFT_32",
            DVec3::new(60.0, 25.0, 15.0),
            DVec3::Z,
            32.0,
            10.0,
            1005.3,
            8.0,
        )
        .expect("valid boss");

        plan.features.push(top_plane);
        plan.features.push(bore);
        plan.features.push(boss);

        plan.tolerances
            .push(ToleranceConstraint::new_h7_hole(101, 4, 20.0, 0.021));
        plan.tolerances
            .push(ToleranceConstraint::new_surface_profile(
                102,
                1,
                0.40,
                ProfileZoneDisposition::UnequallyDisposed {
                    total_width: 0.40,
                    outward_offset: 0.15,
                },
                vec![DatumLabel::A, DatumLabel::B, DatumLabel::C],
            ));

        let emitter = QifEmitter::new();
        let xml = emitter.emit_qif_xml(&plan).expect("QIF emit failed");

        assert!(xml.contains(r#"<?xml version="1.0" encoding="UTF-8"?>"#));
        assert!(xml.contains(r#"<QIFDocument versionQIF="3.0.0""#));
        assert!(xml.contains("VALVE_BODY &amp; &lt;TEST&gt;"));
        assert!(xml.contains("<InternalExternal>INTERNAL</InternalExternal>"));
        assert!(xml.contains("<InternalExternal>EXTERNAL</InternalExternal>"));
        assert!(xml.contains("<DatumReferenceFrames n=\"1\">"));
        assert!(xml.contains("<OuterDisposition>0.1500</OuterDisposition>"));
        assert!(xml.contains("<DiameterCharacteristicItem"));
        assert!(xml.contains("</QIFDocument>"));
    }
}

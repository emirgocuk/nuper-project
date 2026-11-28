import { describe, expect, it } from 'vitest';
import ExcelJS from 'exceljs';
import { AS9102ReportGenerator } from './AS9102ReportModal';
import type { InspectionDimension } from './InspectionSynchronizer';

describe('As9102ExcelExporter — AS9102 Rev C Form 1/2/3 (.xlsx) & SHA-256 Seal (Faz 9)', () => {
  it('gerçek SHA-256 mühür ve Excel formüllü 3 sekmeli AS9102 çalışma kitabı üretir', async () => {
    const dims: InspectionDimension[] = [
      {
        id: 1,
        balloon: '#1',
        type: 'DIAMETER',
        type_label: 'Kilit Çap (Bore)',
        nominal: 20.0,
        nominal_str: 'Ø20.000',
        upper_tol: '+0.021',
        lower_tol: '0.000',
        measured: '20.010',
        deviation: '+0.010',
        status: 'PASS',
        gdt: '⌖ Ø0.020 | A | B',
      },
      {
        id: 2,
        balloon: '#2',
        type: 'LINEAR',
        type_label: 'Genişlik',
        nominal: 50.0,
        nominal_str: '50.000',
        upper_tol: '+0.050',
        lower_tol: '-0.050',
        measured: '50.012',
        deviation: '+0.012',
        status: 'PASS',
      },
      {
        id: 3,
        balloon: '#3',
        type: 'LINEAR',
        type_label: 'Adım Yüksekliği',
        nominal: 15.0,
        nominal_str: '15.000',
        upper_tol: '+0.020',
        lower_tol: '-0.020',
        measured: '15.045',
        deviation: '+0.045',
        status: 'FAIL',
      },
    ];

    const rawPkg = AS9102ReportGenerator.createReportPackage(
      {
        partNumber: 'PN-900-AERO',
        partName: 'Turbine Housing',
        serialNumber: 'SN-042',
        faiReportNumber: 'FAI-2026-009',
        drawingNumber: 'DWG-900',
        drawingRevision: 'C',
        organizationName: 'Nuper Aerospace',
        cageCode: '9A1B2',
        signatureAuthority: 'Quality Director',
      },
      {
        materialSpec: 'AMS 4911 Ti-6Al-4V',
        materialCoc: 'COC-2026-88',
        specialProcesses: ['Stress Relief'],
        functionalTestReports: ['FTR-01'],
      },
      dims
    );

    expect(rawPkg.passedCharacteristics).toBe(2);
    expect(rawPkg.failedCharacteristics).toBe(1);

    const signedPkg = await AS9102ReportGenerator.signReportPackage(rawPkg);
    expect(signedPkg.digitalSignatureSha256).toMatch(/^[0-9A-F]{64}$/);

    const xlsxBytes = await AS9102ReportGenerator.generateExcelBuffer(signedPkg);
    expect(xlsxBytes.byteLength).toBeGreaterThan(2000);

    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(Buffer.from(xlsxBytes) as unknown as Parameters<typeof wb.xlsx.load>[0]);

    expect(wb.worksheets.map((w) => w.name)).toEqual([
      'Form 1 - Part Accountability',
      'Form 2 - Product Accountability',
      'Form 3 - Characteristics',
    ]);

    const ws1 = wb.getWorksheet('Form 1 - Part Accountability')!;
    expect(ws1.getCell('B2').value).toBe('PN-900-AERO');
    expect(ws1.getCell('B11').value).toBe(signedPkg.digitalSignatureSha256);

    const ws3 = wb.getWorksheet('Form 3 - Characteristics')!;
    const devFormula = ws3.getCell('H2').value as { formula?: string; result?: number };
    expect(devFormula.formula).toBe('=G2-D2');

    const resFormula = ws3.getCell('J4').value as { formula?: string; result?: string };
    expect(resFormula.formula).toContain('IF(AND(');
    expect(resFormula.result).toBe('FAIL');

    const passCountFormula = ws3.getCell('J6').value as { formula?: string; result?: number };
    expect(passCountFormula.formula).toBe('=COUNTIF(J2:J4,"PASS")');
  });
});

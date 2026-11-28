import ExcelJS from 'exceljs';
import type { As9102ReportDto } from './AS9102ReportModal';

export async function computeAs9102Sha256(pkg: As9102ReportDto): Promise<string> {
  const canonicalPayload = JSON.stringify({
    form1: pkg.form1,
    form2: pkg.form2,
    form3: pkg.form3,
  });
  const encoded = new TextEncoder().encode(canonicalPayload);
  const digestBuffer = await globalThis.crypto.subtle.digest('SHA-256', encoded);
  const bytes = new Uint8Array(digestBuffer);
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, '0').toUpperCase())
    .join('');
}

export async function buildAs9102ExcelWorkbook(pkg: As9102ReportDto): Promise<ExcelJS.Workbook> {
  const workbook = new ExcelJS.Workbook();
  workbook.creator = 'Nuper Ortho Sovereign Metrology System';
  workbook.created = new Date(pkg.timestampIso || Date.now());

  const headerFill: ExcelJS.Fill = {
    type: 'pattern',
    pattern: 'solid',
    fgColor: { argb: 'FF0F172A' },
  };
  const headerFont: Partial<ExcelJS.Font> = {
    bold: true,
    color: { argb: 'FFFFFFFF' },
    size: 11,
  };

  const ws1 = workbook.addWorksheet('Form 1 - Part Accountability');
  ws1.columns = [
    { header: 'Field', key: 'field', width: 34 },
    { header: 'Value', key: 'value', width: 64 },
  ];
  ws1.getRow(1).eachCell((cell) => {
    cell.fill = headerFill;
    cell.font = headerFont;
  });

  const form1Rows: Array<[string, string | number]> = [
    ['1. Part Number', pkg.form1.partNumber],
    ['2. Part Name', pkg.form1.partName],
    ['3. Serial Number', pkg.form1.serialNumber],
    ['4. FAI Report Number', pkg.form1.faiReportNumber],
    ['5. Drawing Number', pkg.form1.drawingNumber],
    ['6. Drawing Revision', pkg.form1.drawingRevision],
    ['7. Organization Name', pkg.form1.organizationName],
    ['8. Supplier CAGE Code', pkg.form1.cageCode],
    ['9. Quality Authority', pkg.form1.signatureAuthority],
    ['Digital SHA-256 Seal', pkg.digitalSignatureSha256],
    ['Timestamp (UTC)', pkg.timestampIso],
    ['Total Characteristics', pkg.totalCharacteristics],
    ['Passed Characteristics', pkg.passedCharacteristics],
    ['Failed Characteristics', pkg.failedCharacteristics],
  ];
  for (const [field, value] of form1Rows) {
    ws1.addRow({ field, value });
  }

  const ws2 = workbook.addWorksheet('Form 2 - Product Accountability');
  ws2.columns = [
    { header: 'Field', key: 'field', width: 34 },
    { header: 'Details', key: 'details', width: 64 },
  ];
  ws2.getRow(1).eachCell((cell) => {
    cell.fill = headerFill;
    cell.font = headerFont;
  });
  ws2.addRow({ field: 'Raw Material Spec', details: pkg.form2.materialSpec });
  ws2.addRow({ field: 'Certificate of Conformance (CoC)', details: pkg.form2.materialCoc });
  ws2.addRow({
    field: 'Special Processes',
    details: pkg.form2.specialProcesses.join(', ') || 'N/A',
  });
  ws2.addRow({
    field: 'Functional Test Reports',
    details: pkg.form2.functionalTestReports.join(', ') || 'N/A',
  });

  const ws3 = workbook.addWorksheet('Form 3 - Characteristics');
  ws3.columns = [
    { header: 'Char #', key: 'charIndex', width: 10 },
    { header: 'Balloon', key: 'balloonNumber', width: 12 },
    { header: 'Feature Type', key: 'featureType', width: 20 },
    { header: 'Nominal', key: 'nominal', width: 14 },
    { header: 'Upper Tol', key: 'upperTol', width: 14 },
    { header: 'Lower Tol', key: 'lowerTol', width: 14 },
    { header: 'Measured', key: 'measured', width: 14 },
    { header: 'Deviation', key: 'deviation', width: 14 },
    { header: 'Tool Used', key: 'toolUsed', width: 26 },
    { header: 'Result', key: 'result', width: 12 },
    { header: 'Key Char', key: 'isKey', width: 12 },
  ];
  ws3.getRow(1).eachCell((cell) => {
    cell.fill = headerFill;
    cell.font = headerFont;
  });

  pkg.form3.forEach((entry, idx) => {
    const r = idx + 2;
    const row = ws3.addRow({
      charIndex: entry.charIndex,
      balloonNumber: entry.balloonNumber,
      featureType: entry.featureType,
      nominal: entry.nominal,
      upperTol: entry.upperTol,
      lowerTol: entry.lowerTol,
      measured: entry.measured,
      deviation: { formula: `=G${r}-D${r}`, result: entry.deviation },
      toolUsed: entry.toolUsed,
      result: {
        formula: `=IF(AND(G${r}>=D${r}+F${r}-0.000001,G${r}<=D${r}+E${r}+0.000001),"PASS","FAIL")`,
        result: entry.isPass ? 'PASS' : 'FAIL',
      },
      isKey: entry.isKeyCharacteristic ? 'YES' : 'NO',
    });

    for (const colKey of ['nominal', 'upperTol', 'lowerTol', 'measured', 'deviation']) {
      row.getCell(colKey).numFmt = '0.0000';
    }
    const resultCell = row.getCell('result');
    resultCell.fill = {
      type: 'pattern',
      pattern: 'solid',
      fgColor: { argb: entry.isPass ? 'FFDCFCE7' : 'FFFEE2E2' },
    };
    resultCell.font = {
      bold: true,
      color: { argb: entry.isPass ? 'FF166534' : 'FF991B1B' },
    };
  });

  const lastRow = Math.max(2, pkg.form3.length + 1);
  const summaryRow = lastRow + 2;
  ws3.getCell(`A${summaryRow}`).value = 'FAI SUMMARY';
  ws3.getCell(`I${summaryRow}`).value = 'PASS COUNT';
  ws3.getCell(`J${summaryRow}`).value = {
    formula: `=COUNTIF(J2:J${lastRow},"PASS")`,
    result: pkg.passedCharacteristics,
  };
  ws3.getCell(`I${summaryRow + 1}`).value = 'FAIL COUNT';
  ws3.getCell(`J${summaryRow + 1}`).value = {
    formula: `=COUNTIF(J2:J${lastRow},"FAIL")`,
    result: pkg.failedCharacteristics,
  };

  return workbook;
}

export async function exportAs9102ToXlsxBuffer(pkg: As9102ReportDto): Promise<Uint8Array> {
  const workbook = await buildAs9102ExcelWorkbook(pkg);
  const buffer = await workbook.xlsx.writeBuffer();
  return new Uint8Array(buffer);
}

import { strToU8, zipSync } from 'fflate'

export function samplePdf() {
  const paint = (color: string) => {
    const commands = color + ' rg 0 0 160 90 re f\n'
    return '<< /Length ' + commands.length + ' >>\nstream\n' + commands + 'endstream'
  }
  return pdfFile([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>',
    ...[5, 6].map((number) => '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 160 90] /Resources <<>> /Contents ' + number + ' 0 R >>'),
    paint('1 0 0'), paint('0 0 1'),
  ])
}

export function mappedPdf() {
  // A中文, using the named Adobe GB1 mapping rather than an embedded CMap.
  const text = 'BT /F1 26 Tf 12 35 Td <00414E2D6587> Tj ET\n'
  return pdfFile([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 160 90] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    '<< /Length ' + text.length + ' >>\nstream\n' + text + 'endstream',
    '<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H /DescendantFonts [6 0 R] >>',
    '<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /DW 1000 >>',
  ])
}

export function scanPdf() {
  // The same 32x32 black-and-white test pattern encoded as Group 4 and JPEG 2000.
  const fax = '3502ffffffffffffffff80080080>'
  const jpx = '0000000c6a5020200d0a870a00000014667479706a703220000000006a7032200000002d6a7032680000001669686472'
    + '00000020000000200001070700000000000f636f6c7201000000000011000000c96a703263ff4fff510029000000000020'
    + '000000200000000000000000000000200000002000000000000000000001070101ff52000c00000001000504040001ff5c'
    + '00134040484850484850484850484850484850ff640025000143726561746564206279204f70656e4a5045472076657273'
    + '696f6e20322e352e34ff90000a0000000000480001ff93cfb40806c7cfc0080177c7da0a000815ad0d6fcfc020172c738'
    + '260b04adbcfc040216e0d18be7a484ae7010f70b9da1c3fc7da0a0035f23faabdffd9>'
  const text = 'q 80 0 0 80 0 0 cm /Fax Do Q q 80 0 0 80 80 0 cm /Jpx Do Q\n'
  const image = '<< /Type /XObject /Subtype /Image /Width 32 /Height 32 /ColorSpace /DeviceGray '
  return pdfFile([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 160 80] /Resources << /XObject << /Fax 5 0 R /Jpx 6 0 R >> >> /Contents 4 0 R >>',
    '<< /Length ' + text.length + ' >>\nstream\n' + text + 'endstream',
    image + '/BitsPerComponent 1 /Filter [/ASCIIHexDecode /CCITTFaxDecode] /DecodeParms [null << /K -1 /Columns 32 /Rows 32 /BlackIs1 true >>]'
      + ' /Length ' + fax.length + ' >>\nstream\n' + fax + '\nendstream',
    image + '/BitsPerComponent 8 /Filter [/ASCIIHexDecode /JPXDecode] /Length ' + jpx.length + ' >>\nstream\n' + jpx + '\nendstream',
  ])
}

function pdfFile(objects: string[]) {
  const count = objects.length + 1
  let pdf = '%PDF-1.7\n'
  const offsets = objects.map((item, i) => {
    const pos = pdf.length
    pdf += String(i + 1) + ' 0 obj\n' + item + '\nendobj\n'
    return String(pos).padStart(10, '0') + ' 00000 n \n'
  })
  pdf += ('%' + ' '.repeat(128) + '\n').repeat(4096)
  const start = pdf.length
  return Buffer.from(pdf + 'xref\n0 ' + count + '\n0000000000 65535 f \n' + offsets.join('')
    + 'trailer\n<< /Root 1 0 R /Size ' + count + ' >>\nstartxref\n' + start + '\n%%EOF\n')
}

export function sampleSheet() {
  const sheet = (text: string) => strToU8('<worksheet><sheetData><row r="1">'
    + '<c r="A1" t="inlineStr"><is><t>' + text + '</t></is></c><c r="B1"><f>3+3</f><v>6</v></c></row></sheetData></worksheet>')
  return Buffer.from(zipSync({
    'xl/workbook.xml': strToU8('<workbook xmlns:r="urn:rels"><sheets><sheet name="Summary" r:id="r1"/>'
      + '<sheet name="Trials" r:id="r2"/></sheets></workbook>'),
    'xl/_rels/workbook.xml.rels': strToU8('<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/>'
      + '<Relationship Id="r2" Target="worksheets/sheet2.xml"/></Relationships>'),
    'xl/worksheets/sheet1.xml': sheet('Summary data'),
    'xl/worksheets/sheet2.xml': sheet('Trial 42'),
  }))
}

export const redPixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAABHNCSVQICAgIfAhkiAAAAAFzUkdCAK7OHOkAAAANSURBVAiZY/jPwPAfAAUAAf+rzjaJAAAAAElFTkSuQmCC', 'base64')

export const sampleNotebook = Buffer.from(JSON.stringify({
  nbformat: 4, metadata: { language_info: { name: 'python' } },
  cells: [
    { source: ['## Measurement'], cell_type: 'markdown' },
    { cell_type: 'code', source: ['print(42)'], outputs: [
      { output_type: 'stream', text: 'observations: 42' },
      { output_type: 'display_data', data: { 'text/html': '<table><tr><td>safe value</td></tr></table>'
        + '<script>document.body.textContent="unexpected"</script><img src="https://probe.invalid/pixel" />'
        + '<a href="https://probe.invalid/link">details</a><iframe src="https://probe.invalid/child"></iframe>' } },
      { output_type: 'display_data', data: { 'application/javascript': 'document.body.textContent="unexpected"' } },
    ] },
  ],
}))

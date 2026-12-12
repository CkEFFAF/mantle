import { strToU8, zipSync } from 'fflate'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import { notebook } from './notebook'
import { column, delimited, workbook } from './sheets'
import { format, PAGE, PreviewError, readRange, readText, snapshot, utf8 } from './source'
import type { Snapshot } from './source'

const signal = new AbortController().signal
const target = { item: 'entry', revision: 'fixed', name: 'draft.md' }
const device = { device: 'pc', path: '/work/note', name: 'note' }
afterEach(() => vi.restoreAllMocks())

describe('bounded previews', () => {
  it.each([['PY', 'code'], ['MD', 'markdown'], ['log', 'log'], ['pdf', 'pdf'], ['jpg', 'image'],
    ['tsv', 'table'], ['xlsx', 'table'], ['ipynb', 'notebook'], ['svg', 'text'], ['constructor', 'text']])(
    'routes %s by file type', (ext, kind) => expect(format('sample.' + ext)).toBe(kind),
  )
  it('keeps multibyte characters whole without repeating them at the page boundary', async () => {
    const text = 'a'.repeat(PAGE - 1) + '🧪后半页'
    const prefix = new TextEncoder().encode(text)
    const file = { target, size: prefix.length, version: target.revision, prefix }
    const one = await readText(file, 0, signal)
    const two = await readText(file, 1, signal)
    expect(one.endsWith('🧪')).toBe(true)
    expect(one + two).toBe(text)
  })
  it('refuses binary content and invalid UTF-8', () => {
    expect(() => utf8(new Uint8Array([97, 0, 10]))).toThrow(PreviewError)
    expect(() => utf8(new Uint8Array([255]))).toThrow(PreviewError)
  })
  it('does not request any bytes for invalid ranges or a canceled dialog', async () => {
    const spy = vi.spyOn(api, 'GET')
    const file: Snapshot = { target, version: target.revision, size: 64 * 1024 * 1024 }
    await expect(readRange(file, -1, 4, signal)).rejects.toThrow()
    await expect(readRange(file, 0, file.size, signal)).rejects.toThrow()
    await expect(readRange(file, 0, 1, AbortSignal.abort())).rejects.toThrow()
    expect(spy).not.toHaveBeenCalled()
  })
  it('reassembles a large PDF scan from HTTP windows on the pinned device version', async () => {
    const size = 17 * 1024 * 1024
    const part = 4 * 1024 * 1024
    const file: Snapshot = { target: { ...device, name: 'scan.pdf' }, size, version: '3:9' }
    const spy = vi.spyOn(api, 'GET')
    for (let start = 0; start < size; start += part) {
      const data = new Uint8Array(Math.min(part, size - start)).fill(1 + start / part)
      spy.mockResolvedValueOnce({ data: data.buffer, response: new Response(null, {
        headers: { 'X-File-Version': '3:9', 'X-File-Size': String(size) },
      }) })
    }
    const bytes = await readRange(file, 0, size, signal)
    expect(bytes.length).toBe(size)
    expect(spy).toHaveBeenCalledTimes(5)
    for (let i = 0; i < 5; i++) {
      expect(bytes[i * part]).toBe(i + 1)
      expect(spy).toHaveBeenNthCalledWith(i + 1, '/v1/devices/{device_id}/files/content',
        expect.objectContaining({ params: expect.objectContaining({
          query: { path: device.path, offset: i * part, length: Math.min(part, size - i * part), version: '3:9' },
        }) }))
    }
  })
  it('rejects mismatched device version or range lengths', async () => {
    const file: Snapshot = { target: device, size: 4, version: '1:1' }
    const spy = vi.spyOn(api, 'GET')
    for (const [version, size] of [['1:2', 4], ['1:1', 3]] as const) {
      spy.mockResolvedValueOnce({ response: new Response(null, {
        headers: { 'X-File-Version': version, 'X-File-Size': '4' },
      }), data: new ArrayBuffer(size) })
      await expect(readRange(file, 0, 4, signal)).rejects.toThrow('changed')
    }
  })
  it('rejects a partial response for a different library range', async () => {
    vi.spyOn(api, 'GET').mockResolvedValueOnce({ response: new Response(null, {
      status: 206, headers: { 'Content-Range': 'bytes 3-6/7' },
    }), data: new ArrayBuffer(4) })
    await expect(snapshot(target, signal)).rejects.toThrow('changed')
  })
})

describe('read-only sheets', () => {
  it('handles quoted separators, quotes, multiline fields and literal formulas', () => {
    expect(delimited('a,"b,c","a""b"\r\n"\n",,=2+2\r\n', ',').rows).toEqual([['a', 'b,c', 'a"b'], ['\n', '', '=2+2']])
    expect(delimited('a\tb\t', '\t').rows).toEqual([['a', 'b', '']])
    expect(column(26)).toBe('AA')
    expect(() => delimited('a,"b', ',')).toThrow('invalid')
    expect(() => delimited(','.repeat(256), ',')).toThrow('large')
  })
  const book = (sheet: string) => zipSync({
    'xl/workbook.xml': strToU8('<workbook xmlns:r="urn:test"><sheets><sheet name="Data" r:id="r1"/></sheets></workbook>'),
    'xl/_rels/workbook.xml.rels': strToU8('<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>'),
    'xl/sharedStrings.xml': strToU8('<sst><si><t>Shared</t></si></sst>'),
    'xl/worksheets/sheet1.xml': strToU8(sheet),
  })
  it('reads sparse workbook data with string references, inline values and cached results', async () => {
    const data = book('<sheet><row r="2"><c r="A2" t="s"><v>0</v></c><c r="C2" t="inlineStr"><is><t>cell</t></is></c>'
      + '<c r="D2"><f>1+1</f><v>2</v></c></row></sheet>')
    const sheets = await workbook(data)
    expect(sheets[0]?.name).toBe('Data')
    expect(sheets[0]?.rows).toEqual([[], ['Shared', undefined, 'cell', '2']])
  })
  it('rejects malformed, oversized and entity-bearing XML', async () => {
    await expect(workbook(book('<!DOCTYPE sheet><sheet/>'))).rejects.toThrow('invalid')
    await expect(workbook(book('<sheet><row r="999999"/></sheet>'))).rejects.toThrow('large')
    await expect(workbook(book('<sheet><row>'))).rejects.toThrow('invalid')
    await expect(workbook(book('x'.repeat(8 * 1024 * 1024 + 1)))).rejects.toThrow('large')
  })
})

it('shows Jupyter text streams and skips executable output', () => {
  const doc = notebook(strToU8(JSON.stringify({
    nbformat: 4, cells: [{ cell_type: 'code', source: ['print(1)'], outputs: [
      { output_type: 'stream', text: ['1', '\n'] }, { output_type: 'display_data', data: { 'application/javascript': 'ignored' } },
    ] }],
  })))
  expect(doc.cells[0]?.outputs).toEqual([{ type: 'text', value: '1\n' }, { type: 'omitted', value: '' }])
  expect(() => notebook(strToU8('{}'))).toThrow('invalid')
})

it('checks dimensions before decoding a notebook image', () => {
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAABHNCSVQICAgIfAhkiAAAAAFzUkdCAK7OHOkAAAANSURBVAiZY/jPwPAfAAUAAf+rzjaJAAAAAElFTkSuQmCC', 'base64')
  png.writeUInt32BE(32000, 16)
  const data = { 'image/png': png.toString('base64') }
  expect(() => notebook(strToU8(JSON.stringify({
    nbformat: 4, cells: [{ cell_type: 'code', outputs: [{ output_type: 'display_data', data }] }],
  })))).toThrow('large')
})

// Build only explicitly reviewed PAT operations from the Web gateway contract.
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import openapiTS, { astToString } from 'openapi-typescript'

const root = fileURLToPath(new URL('../../plugin-sdk/', import.meta.url))
// JSON Schema includes exact int64 bounds. Keep the original digits in the wire contract.
const source = JSON.parse(await readFile(new URL('../openapi.json', import.meta.url), 'utf8'),
  (_key, value, context) => Number.isInteger(value) && !Number.isSafeInteger(value) ? JSON.rawJSON(context.source) : value)
const catalog = [
  ['me', 'get', '/v1/me', 'account.read'],
  ['devices', 'get', '/v1/devices', 'devices.read'],
  ['device', 'get', '/v1/devices/{device_id}', 'devices.read'],
  ['inventory', 'get', '/v1/devices/{device_id}/inventory', 'devices.read'],
  ['capabilities', 'get', '/v1/devices/{device_id}/capabilities', 'devices.read'],
  ['deviceEvents', 'get', '/v1/devices/{device_id}/events', 'devices.read'],
  ['files', 'get', '/v1/devices/{device_id}/files', 'files.read'],
  ['stat', 'get', '/v1/devices/{device_id}/files/stat', 'files.read'],
  ['searchFiles', 'post', '/v1/devices/{device_id}/files/search', 'files.read'],
  ['tasks', 'get', '/v1/tasks', 'tasks.read'],
  ['task', 'get', '/v1/tasks/{task_id}', 'tasks.read'],
  ['taskRuns', 'get', '/v1/tasks/{task_id}/runs', 'tasks.read'],
  ['run', 'get', '/v1/runs/{run_id}', 'tasks.read'],
  ['records', 'post', '/v1/records/query', 'records.read'],
  ['record', 'get', '/v1/records/{record_id}', 'records.read'],
  ['recordHistory', 'get', '/v1/records/{record_id}/history', 'records.read'],
  ['createRecord', 'post', '/v1/records', 'records.write', true],
  ['memories', 'get', '/v1/memory', 'memory.recall'],
  ['recall', 'post', '/v1/memory/recall', 'memory.recall'],
  ['remember', 'post', '/v1/memory', 'memory.write', true],
]

const paths = {}
const methods = []
for (const [name, method, path, grant, write = false] of catalog) {
  const op = source.paths[path]?.[method]
  const success = write ? '201' : '200'
  if (!op || !op.responses[success]?.content?.['application/json'] || op['x-mantle-step-up']
      || op['x-mantle-public'] || op['x-mantle-confirm'] || Boolean(op['x-mantle-idempotent']) !== write
      || op['x-mantle-grant'] !== grant) {
    throw new Error('Unexpected gateway operation: ' + name)
  }
  const parameters = op.parameters ?? []
  if (parameters.some(p => !['path', 'query'].includes(p.in) || (p.in === 'path' && p.schema.format !== 'uuid'))) {
    throw new Error('Unsupported parameters: ' + name)
  }
  const query = parameters.filter(p => p.in === 'query')
  const body = Boolean(op.requestBody?.required && op.requestBody.content?.['application/json'])
  if (Boolean(op.requestBody) !== body) throw new Error('Unsupported request body: ' + name)
  const spec = { ...op, operationId: name, security: [{ personalToken: [] }] }
  if (write) spec.parameters = [...parameters, {
    in: 'header', name: 'Idempotency-Key', required: true, schema: { type: 'string', pattern: '^[!-+\\x2d-~]{1,128}$' },
  }]
  paths[path] ??= {}
  paths[path][method] = spec

  const type = 'operations["' + name + '"]'
  const fields = ['signal?: AbortSignal']
  const hasPath = parameters.some(p => p.in === 'path')
  const required = query.filter(p => p.required).map(p => p.name)
  if (hasPath) fields.push('path: ' + type + '["parameters"]["path"]')
  if (query.length) fields.push('query' + (required.length ? '' : '?') + ': ' + type + '["parameters"]["query"]')
  if (body) fields.push('body: ' + type + '["requestBody"]["content"]["application/json"]')
  if (write) fields.push('idempotencyKey: string')
  const result = type + '["responses"][' + success + ']["content"]["application/json"]'
  const options = { method: method.toUpperCase(), path, query: query.map(p => p.name), required, body, write }
  const optional = !hasPath && !body && !required.length
  methods.push('    ' + name + '(input: { ' + fields.join('; ') + ' }' + (optional ? ' = {}' : '') + ') {\n' +
    '      return send<' + result + '>(' + JSON.stringify(options) + ', input)\n    },')
}

// Include only schemas reachable from this subset. Never expose the browser or admin API.
const schemas = {}
function include(node) {
  if (!node || typeof node !== 'object') return
  if (node.$ref) {
    const name = node.$ref.split('/').at(-1)
    if (node.$ref !== '#/components/schemas/' + name || !Object.hasOwn(source.components.schemas, name)) {
      throw new Error('Unresolved schema reference')
    }
    if (!Object.hasOwn(schemas, name)) {
      schemas[name] = source.components.schemas[name]
      include(schemas[name])
    }
  }
  for (const value of Object.values(node)) include(value)
}
include(paths)
const contract = { openapi: source.openapi, info: { ...source.info, title: 'Mantle PAT API' }, paths, components: {
  securitySchemes: { personalToken: { type: 'http', scheme: 'bearer' } }, schemas,
} }
// The SDK projects event IDs to decimal strings. Keep the server's wire schema numeric.
const serialized = JSON.stringify(contract, null, 2) + '\n'
const sdkTypes = JSON.parse(serialized)
const cursor = { type: 'string', pattern: '^(0|[1-9][0-9]{0,18})$' }
sdkTypes.components.schemas.DeviceEventReply.properties.id = cursor
sdkTypes.components.schemas.DeviceEventPage.properties.next_cursor = { anyOf: [cursor, { type: 'null' }] }
const events = sdkTypes.paths['/v1/devices/{device_id}/events'].get
events.parameters.find(p => p.name === 'after').schema = {
  anyOf: [cursor, { type: 'integer', minimum: 0, maximum: Number.MAX_SAFE_INTEGER }],
}
const types = astToString(await openapiTS(sdkTypes, { defaultNonNullable: false }))
const header = [
  "import type { operations } from './schema.js'",
  "import { transport, type Options } from './transport.js'",
  "export type { components, paths, operations } from './schema.js'",
  "export { MantleError, type Options } from './transport.js'",
  'export function createClient(options: Options) {',
  '  const send = transport(options, ' + JSON.stringify(schemas.ErrorCode.enum) + ')',
  '  return {',
]
await mkdir(join(root, 'dist'), { recursive: true })
await writeFile(join(root, 'dist', 'openapi.json'), serialized)
await writeFile(join(root, 'src', 'schema.ts'), types)
await writeFile(join(root, 'src', 'index.ts'), [...header, ...methods, '  }', '}', ''].join('\n'))
console.log('Generated', methods.length, 'operations and', Object.keys(schemas).length, 'schemas')

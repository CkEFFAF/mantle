// Adapt the shared standalone player to Studio's external-script CSP. Only
// repository code enters this build. Lesson data arrives later over a private port.
import { readFileSync, writeFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { playerHtml } from '../../packages/mantle-visuals/src/sheet.js'

const read = path => readFileSync(new URL(path,import.meta.url),'utf8')
const library = file => read('../../packages/mantle-visuals/src/'+file+'.js')
const strip = source => source.replace(/^import .* from "\.\/visuals.js";$/gm,'').replace(/^export /gm,'')
const page = playerHtml({}, library('visuals'), {voiceSource:library('voice'),explanation:{}})
const [start, body, end] = page.split(/<script>|<\/script>/)
const marker = 'const SPEC = {}; const EXP = {}; let LOOP = true;'
const [core,play] = body.split(marker)
if (!end || !play || !core.includes('function render(') || !play.includes('play(0);')) {
  throw Error('Unexpected shared player layout. Review the Studio embed before publishing.')
}
const sheet = library('sheet').split('export function playerHtml(')[0]
const code = [
  '"use strict";',
  core,
  'const inspectVisual = (()=>{',strip(library('check')),';return check})();',
  'const contactSheet = (()=>{',strip(sheet),';return sheetSvg})();',
  'function startPlayer(SPEC,EXP,bridge){let LOOP=true;',
  read('./src/visual-anchors.js'),
  play.replace('>发送</button>', '>放入提问草稿</button>')
      .replace('已发给学习教练，回答会出现在旁边。','请在工作面确认草稿，尚未发送。')
      .replace('>保存</button>', '>添加批注</button>')
      .replace(/^const post = .*$/m, 'const post = (type,payload)=>bridge.postMessage({type,payload});')
      .replace('notes.push(n); ', '')
      .replace('drawNotes(); drawPins();', 'drawNotes();')
      .replace('  placeSel();', '  placeSel(); syncPins();')
      .replace('navigator.clipboard && navigator.clipboard.writeText(ref); ', ''),
  '}',
  read('./src/visual-frame.js'),
].join('\n')
if (code.includes('已发给学习教练') || !code.includes('bridge.postMessage') || !code.includes('placeSel(); syncPins();')) throw Error('Unexpected player actions')
const tag = createHash('sha256').update(code).digest('hex').slice(0,12)
const html = start
  .replace("script-src 'unsafe-inline'", "script-src 'self'; base-uri 'none'; form-action 'none'; connect-src 'none'")
  .replace('media-src blob: data: https:', "media-src 'none'")
  .replace('</style>','main{padding:0;margin:0 auto}body{background:transparent;overflow-wrap:anywhere}#wrap{min-width:0}@media(max-width:400px){#wrap{min-width:460px}}body.full{background:var(--bg)}body.full .bfcap{font-size:18px}body.full main{max-width:min(1240px,calc((100vh - 230px)*1.78));padding:20px 16px}.bfctl,.figtools{flex-wrap:wrap}.panel svg{max-width:100%;height:auto}</style>')
  + '<script src="./visual-player.js?v='+tag+'"></script>'+end
if (html.includes("script-src 'unsafe-inline'") || html.includes('<script>')) throw Error('Unsafe player template')
writeFileSync(new URL('./dist/visual-player.html',import.meta.url),html)
writeFileSync(new URL('./dist/visual-player.js',import.meta.url),code)

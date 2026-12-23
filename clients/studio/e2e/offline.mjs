// Run from any directory after uv run python clients/studio/build.py.
// Only local, packaged checks belong here. run.mjs is the separate live runner.
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

const studio=fileURLToPath(new URL('../',import.meta.url))
const checks=[
  'shell-budget','no-placeholders','settings-swr','papers','research','research-queue','research-library','research-baseline','duties','learning-reader','learning-review',
  'learning-player','learning-visuals','learning-notes','learning-marks','learning-edits','learning-inquiry','learning-listen',
  'learning-due','learning-practice','learning-coach','learning-quiz','learning-exam','learning-overview','learning-site','learning-research',
  'research-auto','research-edit','research-stops','research-notices','research-audit','research-knowledge',
  'research-permissions','research-record-edit','research-subscription','research-tabs',
  'research-evaluations','research-resources','research-gpu','research-reminders','workspaces','automation','memory-access','memory-audit','connectors',
  'account-manage','account-pairing','group-chat','chat-activity','notices','marks','sidebar','desk',
]
const env={...process.env}
for (const key of ['MANTLE_E2E_USER','MANTLE_E2E_PASS','MANTLE_E2E_BASE']) delete env[key]
function run(...args) {
  const child=spawnSync(process.execPath,args,{env,stdio:'inherit'})
  if (child.error) throw child.error
  if (child.status!==0) {
    console.error('Failed',args.at(-1),child.signal||child.status)
    process.exit(child.status||1)
  }
}
run('--check',resolve(studio,'dist/app.js'))
run('--check',resolve(studio,'dist/visual-player.js'))
run('--test',resolve(studio,'test/research-report.test.mjs'))
for (const name of checks) run(resolve(studio,'e2e',name+'.mjs'))
console.log('Studio offline browser suites passed',checks.length)

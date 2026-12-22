// The shell's real settings cache, for suites that mount a settings module without the shell.
import { readFileSync } from 'node:fs'

const source = ['research-kept', 'settings-cache'].map(name => readFileSync(new URL('../src/' + name + '.js', import.meta.url), 'utf8')).join('\n')
export function settingsCache(window) {
  return new Function('window', 'document', 'hhmm', source + '\nreturn settingsCache;')(window, window.document, String)
}
// A section nothing was read for yet.
export const emptySection = window => settingsCache(window).section('owner', 'section', 'all')

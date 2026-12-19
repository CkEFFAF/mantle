import { describe, expect, it } from 'vitest'
import { commandsEn, commandsZh } from '../../i18n/commands'
import { local, nextIndex, parse } from './commands'

describe('command palette', () => {
  it('reserves the four prefixes and keeps local actions offline', () => {
    expect(parse('  > new ')).toEqual({ text: 'new', prefix: '>', remote: false, kinds: undefined })
    expect(parse('@test').kinds).toEqual(['bot', 'user'])
    expect(parse('#today').kinds).toEqual(['task'])
    expect(parse('/docs/time').text).toEqual('docs/time')
    expect(parse('/docs/time').kinds).toEqual(['file'])
    expect(parse('  docs  ')).toMatchObject({ text: 'docs', remote: true })
    expect(parse(' @ ').remote).toBe(false)
    expect(local('> new', commandsEn.name, false)).toEqual(['newConversation', 'newBot'])
    expect(local('> library', commandsEn.name, true)).toEqual([])
  })

  it('filters the navigation index and normalizes full-width input', () => {
    expect(local('@new', commandsEn.name, false)).toEqual([])
    expect(local('memory', commandsEn.name, false)).toEqual([])
    expect(local('ＭｅＭ', commandsEn.name, true)).toEqual(['memory'])
    expect(local('机器人', commandsZh.name, true)).toEqual(['newBot'])
    expect(local('>新建项目', commandsZh.name, true)).toEqual(['createProject'])
    expect(local('工作流', commandsZh.name, true)).toEqual(['workflows'])
    expect(local('example', commandsEn.name, true)).toEqual(['examples'])
    const start = performance.now()
    for (let i = 0; i < 100; ++i) local('新建', commandsZh.name, true)
    expect(performance.now() - start).toBeLessThan(100)
  })

  it('wraps keyboard navigation and never selects an absent result', () => {
    expect(nextIndex(0, 4, 'ArrowUp')).toBe(3)
    expect(nextIndex(3, 4, 'ArrowDown')).toBe(0)
    expect(nextIndex(3, 4, 'Home')).toBe(0)
    expect(nextIndex(1, 4, 'End')).toBe(3)
    expect(nextIndex(0, 0, 'ArrowUp')).toBe(0)
  })
})

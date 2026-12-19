import { afterEach, describe, expect, it } from 'vitest'
import type { Saved } from '../layouts/data'
import { groups, isTree, tabs } from '../layouts/tree'
import { choices, finishWelcome, needsWelcome, starterLayout, starterName } from './choices'

const saved: Saved = { id: 'first', name: 'Lab', tree: starterLayout('daily'), is_default: true, version: 1, updated_at: '' }

describe('first workspace', () => {
  afterEach(() => localStorage.removeItem('mantle:welcome:v1:alice'))

  it('only offers valid layouts with the panels shown in the preview', () => {
    for (const choice of choices) expect(isTree(starterLayout(choice))).toBe(true)
    expect(groups(starterLayout('research')).map(group => group.active)).toEqual(['library', 'experiments', 'documents'])
    expect(groups(starterLayout('daily')).map(group => group.active)).toEqual(['records', 'tasks', 'documents'])
    expect(groups(starterLayout('learning')).map(group => group.tabs)).toEqual([['overview', 'experiments'], ['records']])
    expect(tabs(starterLayout('focus'))).toEqual(['overview'])
  })

  it('does not replace a similarly named layout', () => {
    expect(starterName('Lab', [saved, { ...saved, name: ' ＬＡＢ 2 ' }])).toBe('Lab 3')
    expect(starterName('个人日常', [saved])).toBe('个人日常')
  })

  it('keeps skip local to this user and respects existing layouts and projects', () => {
    expect(needsWelcome('alice', false, [])).toBe(false)
    expect(needsWelcome('alice', true, [saved])).toBe(false)
    expect(needsWelcome('alice', true, [])).toBe(true)
    finishWelcome('alice')
    expect(needsWelcome('alice', true, [])).toBe(false)
    expect(needsWelcome('bob', true, [])).toBe(true)
  })
})

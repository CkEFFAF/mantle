import { describe, expect, it } from 'vitest'
import { readLesson, score } from './lesson'

const lesson = {
  chapters: [{ title: 'I', text: 'Introduction' }],
  quiz: [{ prompt: 'Which?', choices: ['A','B'], answer: 1, why: 'Explanation' }],
}

describe('personal course', () => {
  it('accepts JSON in a bot reply and calculates a score', () => {
    expect(readLesson('JSON\n' + JSON.stringify(lesson) + '\n')).toEqual(lesson)
    expect(score(lesson.quiz, [1])).toBe(1)
    expect(score(lesson.quiz, [])).toBe(0)
  })
  it('rejects incomplete replies and impossible grades', () => {
    expect(readLesson('{')).toBeUndefined()
    expect(readLesson({ ...lesson, chapters: [] })).toBeUndefined()
    for (const answer of [null, 0.5, -1, 2, '1']) {
      expect(readLesson({ ...lesson, quiz: [{ ...lesson.quiz[0], answer }] })).toBeUndefined()
    }
    expect(readLesson({ ...lesson, quiz: [{ ...lesson.quiz[0], choices: ['B','B '] }] })).toBeUndefined()
  })
})

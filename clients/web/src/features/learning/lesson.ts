export type Question = { prompt: string; choices: string[]; answer: number; why: string }
export type Lesson = { chapters: { title: string; text: string }[]; quiz: Question[] }

function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}
function text(value: unknown) { return typeof value === 'string' ? value.trim() : '' }

// Treat bot output and imported records as plain, untrusted data.
export function readLesson(input: unknown): Lesson | undefined {
  if (typeof input === 'string') {
    try { input = JSON.parse(input.slice(input.indexOf('{'), input.lastIndexOf('}') + 1)) }
    catch { return }
  }
  if (!object(input) || !Array.isArray(input.chapters) || input.chapters.length > 12 ||
    !Array.isArray(input.quiz) || input.quiz.length > 20) return
  const chapters = []
  for (const part of input.chapters) {
    if (!object(part) || !text(part.title) || !text(part.text)) return
    chapters.push({ title: text(part.title), text: text(part.text) })
  }
  const quiz = []
  for (const q of input.quiz) {
    if (!object(q) || !text(q.prompt) || !Array.isArray(q.choices) || q.choices.length < 2 || q.choices.length > 6 ||
      !q.choices.every(c => text(c)) || new Set(q.choices.map(text)).size !== q.choices.length ||
      typeof q.answer !== 'number' || !Number.isInteger(q.answer) || q.answer < 0 || q.answer >= q.choices.length) return
    quiz.push({ prompt: text(q.prompt), choices: q.choices.map(text), answer: q.answer, why: text(q.why) })
  }
  if (chapters.length && quiz.length) return { chapters, quiz }
}

export function score(quiz: Question[], answers: number[]) {
  return quiz.filter((q,i) => q.answer === answers[i]).length
}

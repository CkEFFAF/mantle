import { createStore } from 'zustand/vanilla'

export type NoteDraft = { text: string; original: string; version?: number; key: string }

// The workbench owns these drafts. Never persist note text in layouts, URLs or browser storage.
export function createNoteDrafts() {
  return createStore<{
    drafts: ReadonlyMap<string, NoteDraft>
    update: (id: string, draft: NoteDraft | null) => void
  }>((set) => ({
    drafts: new Map(),
    update: (id, draft) => set((state) => {
      const drafts = new Map(state.drafts)
      if (draft) drafts.set(id, draft)
      else drafts.delete(id)
      return { drafts }
    }),
  }))
}

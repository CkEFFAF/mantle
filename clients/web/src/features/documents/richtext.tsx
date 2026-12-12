import { Bold, Heading2, Italic, Pilcrow, Redo2, Undo2 } from 'lucide-react'
import { baseKeymap, setBlockType, toggleMark } from 'prosemirror-commands'
import { keymap } from 'prosemirror-keymap'
import { Schema } from 'prosemirror-model'
import { schema as basic } from 'prosemirror-schema-basic'
import { EditorState } from 'prosemirror-state'
import type { Command } from 'prosemirror-state'
import { EditorView } from 'prosemirror-view'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { redoCommand, undoCommand, ySyncPlugin, yUndoPlugin } from 'y-prosemirror'
import type * as Y from 'yjs'
import 'prosemirror-view/style/prosemirror.css'
import ui from './documents.module.css'

// Remote edits cannot attach active links or cause the editor to load external images.
const schema = new Schema<'doc' | 'paragraph' | 'text' | 'blockquote' | 'horizontal_rule' | 'heading' | 'code_block' | 'hard_break', 'strong' | 'em' | 'code'>({ nodes: basic.spec.nodes.remove('image'), marks: basic.spec.marks.remove('link') })
const bold = toggleMark(schema.marks.strong)
const italic = toggleMark(schema.marks.em)
const tools = [
  ['undo', Undo2, undoCommand], ['redo', Redo2, redoCommand],
  ['paragraph', Pilcrow, setBlockType(schema.nodes.paragraph)],
  ['heading', Heading2, setBlockType(schema.nodes.heading, { level: 2 })],
  ['bold', Bold, bold], ['italic', Italic, italic],
] as const

export default function RichText({ doc }: { doc: Y.Doc }) {
  const { t } = useTranslation()
  const mount = useRef<HTMLDivElement>(null)
  const active = useRef<EditorView | null>(null)
  const label = t('documents.content')
  useEffect(() => {
    if (!mount.current) return
    const fragment = doc.getXmlFragment('body')
    const view = new EditorView(mount.current, {
      state: EditorState.create({ schema, plugins: [
        ySyncPlugin(fragment), yUndoPlugin(),
        keymap({ 'Mod-z': undoCommand, 'Mod-y': redoCommand, 'Mod-Shift-z': redoCommand, 'Mod-b': bold, 'Mod-i': italic }),
        keymap(baseKeymap),
      ] }),
      attributes: { 'aria-label': label, role: 'textbox', 'aria-multiline': 'true' },
    })
    active.current = view
    return () => { active.current = null; view.destroy() }
  }, [doc, label])
  function apply(command: Command) {
    const view = active.current
    if (view) {
      command(view.state, view.dispatch, view)
      view.focus()
    }
  }
  return <>
    <div className={ui.toolbar}>
      {tools.map(([name, Icon, command]) =>
        <button key={name} aria-label={t('documents.' + name)} title={t('documents.' + name)}
          onMouseDown={(event) => event.preventDefault()} onClick={() => apply(command)}><Icon size={17} /></button>)}
    </div>
    <div className={ui.scroll}><div className={ui.paper} ref={mount} /></div>
  </>
}

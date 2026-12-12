import { Bold, Heading2, Italic, Pilcrow, Redo2, Undo2 } from 'lucide-react'
import { baseKeymap, setBlockType, toggleMark } from 'prosemirror-commands'
import { keymap } from 'prosemirror-keymap'
import { Schema } from 'prosemirror-model'
import { schema as basic } from 'prosemirror-schema-basic'
import { EditorState, TextSelection } from 'prosemirror-state'
import type { Command } from 'prosemirror-state'
import { EditorView } from 'prosemirror-view'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { absolutePositionToRelativePosition, relativePositionToAbsolutePosition, initProseMirrorDoc, redoCommand, undoCommand, ySyncPlugin, yUndoPlugin } from 'y-prosemirror'
import * as Y from 'yjs'
import { useSelectionPort } from '../comments/anchor'
import type { Row } from '../comments/anchor'
import { CommentToggle } from '../comments/space'
import { resolveY, selectedY } from '../comments/yjs'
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

function inlineText(node: Y.XmlText) {
  return node.toDelta().map((part: { insert: string }) => part.insert).join('') as string
}
function* runs(root: Y.XmlFragment): Generator<Y.XmlText> {
  for (const child of root.toArray()) {
    if (child instanceof Y.XmlText) yield child
    else if (child instanceof Y.XmlElement) yield* runs(child)
  }
}
function prefixOf(root: Y.XmlFragment, text: Y.XmlText) {
  let prefix = 0
  for (const part of runs(root)) {
    if (part === text) return prefix
    prefix += Array.from(inlineText(part)).length + 1
  }
  return null
}

export default function RichText({ doc }: { doc: Y.Doc }) {
  const { t } = useTranslation()
  const mount = useRef<HTMLDivElement>(null)
  const active = useRef<EditorView | null>(null)
  const label = t('documents.content')
  const root = doc.getXmlFragment('body')
  function position(row: Row) {
    const p = resolveY(doc, row)
    if (!p || !(p.left.type instanceof Y.XmlText)) return null
    const { mapping } = initProseMirrorDoc(root, schema)
    const from = relativePositionToAbsolutePosition(doc, root, p.begin, mapping)
    const to = relativePositionToAbsolutePosition(doc, root, p.end, mapping)
    if (from == null || to == null || from >= to) return null
    return { from, to, node: p.left.type, offset: p.left.index }
  }
  useSelectionPort({
    capture() {
      if (!active.current) return null
      const { from, to } = active.current.state.selection
      if (from >= to) return null
      const { mapping } = initProseMirrorDoc(root, schema)
      const at = (offset: number) => Y.createAbsolutePositionFromRelativePosition(absolutePositionToRelativePosition(offset, root, mapping), doc)
      const left = at(from)
      const right = at(to)
      if (!left || !right || left.type !== right.type || !(left.type instanceof Y.XmlText)) return null
      const prefix = prefixOf(root, left.type)
      return prefix === null ? null : selectedY(left.type, left.index, right.index, inlineText(left.type), prefix)
    },
    valid(row) {
      const span = position(row)
      if (!span || !active.current) return false
      const prefix = prefixOf(root, span.node)
      return prefix !== null && prefix + Array.from(inlineText(span.node).slice(0, span.offset)).length === row.start &&
        active.current.state.doc.textBetween(span.from, span.to) === row.anchor.quote
    },
    reveal(row) {
      const span = position(row)
      const editor = active.current
      if (!span || !editor) return false
      editor.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, span.from, span.to)).scrollIntoView())
      editor.focus()
      return true
    },
  })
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
      <CommentToggle />
    </div>
    <div className={ui.scroll}><div className={ui.paper} ref={mount} /></div>
  </>
}

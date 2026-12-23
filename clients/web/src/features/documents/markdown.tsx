import { defaultKeymap } from '@codemirror/commands'
import { Compartment } from '@codemirror/state'
import { EditorView, keymap, lineNumbers } from '@codemirror/view'
import { getNonce } from 'get-nonce'
import { Code2, Eye } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { yCollab, yUndoManagerKeymap } from 'y-codemirror.next'
import type * as Y from 'yjs'
import { useSelectionPort } from '../comments/anchor'
import type { Row } from '../comments/anchor'
import { CommentToggle } from '../comments/space'
import { resolveY, selectedY } from '../comments/yjs'
import ui from './documents.module.css'
import { Loading } from '../../ui/workspace'

const Markup = lazy(() => import('../viewers/markup').then(({ Markup }) => ({ default: Markup })))

function Preview({ body }: { body: Y.Text }) {
  const [text, setText] = useState(() => body.toString())
  useEffect(() => {
    const refresh = () => setText(body.toString())
    body.observe(refresh)
    return () => body.unobserve(refresh)
  }, [body])
  return <div className={ui.preview}><Markup text={text} /></div>
}

export default function Markdown({ doc }: { doc: Y.Doc }) {
  const { t } = useTranslation()
  const [preview, toggle] = useState(false)
  const mount = useRef<HTMLDivElement>(null)
  const label = t('documents.content')
  const body = doc.getText('body')
  const instance = useRef<EditorView | null>(null)
  function position(row: Row) {
    const p = resolveY(doc, row)
    if (!p || p.left.type !== body) return null
    return { anchor: p.left.index, head: p.right.index }
  }
  useSelectionPort({
    capture() {
      const span = instance.current?.state.selection.main
      return !preview && span ? selectedY(body, span.from, span.to, body.toString()) : null
    },
    valid(row) {
      const span = position(row)
      const text = body.toString()
      return !!span && Array.from(text.slice(0, span.anchor)).length === row.start && text.slice(span.anchor, span.head) === row.anchor.quote
    },
    reveal(row) {
      const span = position(row)
      if (!instance.current || !span) return false
      toggle(false)
      instance.current.dispatch({ selection: span, scrollIntoView: true })
      instance.current.focus()
      return true
    },
  })
  useEffect(() => {
    if (!mount.current) return
    const nonce = getNonce()
    const language = new Compartment()
    const editor = new EditorView({
      parent: mount.current, doc: body.toString(),
      extensions: [
        ...(nonce ? [EditorView.cspNonce.of(nonce)] : []),
        EditorView.contentAttributes.of({ 'aria-label': label, spellcheck: 'false' }),
        EditorView.lineWrapping, lineNumbers(), language.of([]), yCollab(body, null),
        keymap.of([...yUndoManagerKeymap, ...defaultKeymap]),
      ],
    })
    instance.current = editor
    let active = true
    void import('@codemirror/lang-markdown').then(({ markdown }) => {
      if (active) editor.dispatch({ effects: language.reconfigure(markdown()) })
    }).catch(() => { /* Text editing works even when the optional grammar is offline. */ })
    return () => { active = false; instance.current = null; editor.destroy() }
  }, [body, label])
  return <>
    <div className={ui.toolbar}>
      <button aria-pressed={!preview} onClick={() => toggle(false)}><Code2 size={16} />{t('documents.edit')}</button>
      <button aria-pressed={preview} onClick={() => toggle(true)}><Eye size={16} />{t('documents.preview')}</button>
      <CommentToggle />
    </div>
    <div className={ui.scroll}>
      <div hidden={preview} className={ui.paper} ref={mount} />
      {preview && <Suspense fallback={<Loading />}><Preview body={body} /></Suspense>}
    </div>
  </>
}

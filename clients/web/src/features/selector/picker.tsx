import { Check, ChevronsUp, Copy, Crosshair, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { describeTarget, targetAt, textAvailable, visibleText } from './target'
import styles from './selector.module.css'

export default function Picker({ close }: { close: () => void }) {
  const { t } = useTranslation()
  const panel = useRef<HTMLDivElement>(null)
  const [hover, setHover] = useState<Element | null>(null)
  const [selected, setSelected] = useState<Element | null>(null)
  const [note, setNote] = useState('')
  const [text, setText] = useState('')
  const [copied, setCopied] = useState<'copied' | 'failed'>()
  const [, resize] = useState(0)
  const target = selected ?? hover
  const info = target ? describeTarget(target) : null
  const parent = selected?.parentElement?.closest('[data-mantle-workspace]') ? selected.parentElement : null
  const flip = selected && info && info.box.top > innerHeight / 2
  // Include no URL parameters, account identifiers, DOM attributes, or form values.
  const view = document.querySelector('[data-mantle-workspace] h1')?.closest('[data-private-view]') ? 'Git' : 'Mantle'
  const context = info ? [
    t('tools.origin') + ': ' + view + ' (' + innerWidth + ' × ' + innerHeight + ')',
    t('tools.target') + ': ' + info.selector,
    t('tools.bounds') + ' (x, y, w, h): ' + info.bounds,
    t('tools.style') + ': ' + info.style,
    text && t('tools.text') + ': ' + text,
    note.trim() && t('tools.intent') + ': ' + note.trim(),
  ].filter(Boolean).join('\n') : ''

  function choose(node: Element | null) {
    setSelected(node)
    setHover(null)
    setText('')
    setCopied(undefined)
  }
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); setCopied('copied') }
    catch { setCopied('failed') }
  }
  useEffect(() => {
    const previous = document.activeElement
    panel.current?.focus()
    function changed() { resize(value => value + 1) }
    window.addEventListener('resize', changed)
    return () => {
      window.removeEventListener('resize', changed)
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true })
    }
  }, [])
  useEffect(() => {
    if (!selected) return
    const observer = new MutationObserver(() => { if (!selected.isConnected) choose(null) })
    observer.observe(document.body, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [selected])
  return createPortal(<div className={styles.cover} data-picker role="dialog" aria-modal="true" aria-label={t('tools.select')}
    ref={panel} tabIndex={-1}
    onPointerMove={e => {
      if (!selected && e.target === e.currentTarget) setHover(targetAt(e.clientX, e.clientY))
    }}
    onClick={e => {
      if (e.target === e.currentTarget) choose(targetAt(e.clientX, e.clientY))
      e.stopPropagation()
    }}
    onKeyDown={e => {
      if (e.key === 'Escape') { e.preventDefault(); close() }
      if (e.key === 'Tab') {
        const focus = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('button:enabled, textarea, input:enabled'))
        const current = focus.findIndex(n => n === document.activeElement)
        e.preventDefault()
        focus[(current + (e.shiftKey ? -1 : 1) + focus.length) % focus.length]?.focus()
      }
      if (selected && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && !(e.target instanceof HTMLTextAreaElement)) {
        const key = e.key.toLowerCase()
        if (key === 'c' && !window.getSelection()?.toString()) { e.preventDefault(); void copy(context) }
        if (key === 'm' && text) { e.preventDefault(); void copy(markdown(text)) }
      }
      e.stopPropagation()
    }}>
    {info && <div className={styles.outline} style={info.box} aria-hidden="true">
      <span>{target?.localName} · {Math.round(info.box.width)} × {Math.round(info.box.height)}</span>
    </div>}
    <div className={styles.box} data-selected={!!selected} data-top={!!flip}>
      <header><Crosshair size={17} /><strong>{t(selected ? 'tools.selected' : 'tools.selectNow')}</strong>
        <button type="button" onClick={close} aria-label={t('tools.exit')}><kbd>Esc</kbd><X size={16} /></button>
      </header>
      {selected && <>
        <div className={styles.buttons}>
          <button type="button" onClick={() => choose(null)}>{t('tools.pickAgain')}</button>
          <button type="button" disabled={!parent} onClick={() => choose(parent)}><ChevronsUp size={14} />{t('tools.parent')}</button>
          {textAvailable(selected) && <label>
            <input type="checkbox" checked={!!text} onChange={e => {
              setText(e.target.checked ? visibleText(selected) : ''); setCopied(undefined)
            }} />{t('tools.include')}
          </label>}
        </div>
        <textarea aria-label={t('tools.note')} placeholder={t('tools.note')} rows={2} maxLength={1200}
          value={note} onChange={e => { setNote(e.target.value); setCopied(undefined) }} />
        <label>{t('tools.preview')}
          <textarea readOnly rows={5} value={context} />
        </label>
        <small role="status">{t(copied ? 'tools.' + copied : 'tools.privacy')}</small>
        <div className={styles.buttons}>
          <button type="button" className={styles.primary} onClick={() => void copy(context)}>
            {copied === 'copied' ? <Check size={15} /> : <Copy size={15} />}{t('tools.copy')}
          </button>
          <button type="button" disabled={!text} title={text ? t('tools.markdown') : t('tools.include')}
            onClick={() => void copy(markdown(text))}>{t('tools.markdown')}</button>
        </div>
      </>}
    </div>
  </div>, document.body)
}

function markdown(text: string) {
  return text.split('\n').map(line => '> ' + line).join('\n')
}

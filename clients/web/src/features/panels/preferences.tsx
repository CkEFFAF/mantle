import * as Dialog from '@radix-ui/react-dialog'
import { ArrowDown, ArrowUp, SlidersHorizontal } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import type { Schema } from './triggers'
import styles from './panels.module.css'

type Props = { data: Schema['Sidebar']; files: boolean; refresh: () => void }

function Preferences({ data, files, refresh, close }: Props & { close: () => void }) {
  const { t } = useTranslation()
  const [revision] = useState(data.revision_id)
  const [panels, update] = useState(data.layout.panels)
  const state = useAction()
  const [stale, conflict] = useState(false)
  const changed = stale || revision !== data.revision_id
  const available = panels.some(p => p.config.visible && (files || p.panel !== 'files'))
  function move(from: number, to: number) {
    const next = [...panels]
    next.splice(to, 0, ...next.splice(from, 1))
    update(next)
  }
  function modify(i: number, patch: Partial<Schema['PanelConfig']>) {
    update(panels.map((row, n) => n === i ? { ...row, config: { ...row.config, ...patch } } : row))
  }
  function save() {
    void state.action(async () => {
      const result = await api.PUT('/v1/bots/{bot_id}/sidebar', {
        params: { path: { bot_id: data.bot_id } }, body: { revision_id: revision, panels },
      })
      if (result.response.status === 409) {
        conflict(true)
        refresh()
        return
      }
      requireOk(result)
      refresh()
      close()
    })
  }
  return <>
    <Dialog.Title>{t('auto.configure')}</Dialog.Title>
    <Dialog.Description>{t('auto.preferenceHelp')}</Dialog.Description>
    <ol className={styles.options}>
      {panels.map(({ panel, config }, i) => {
        const name = t('auto.panel.' + panel)
        return <li key={panel} className={styles.line}>
          <label className={styles.grow}><input type="checkbox" checked={config.visible} disabled={panel === 'files' && !files}
            onChange={e => modify(i, { visible: e.target.checked })} /> {name}</label>
          {(panel === 'records' || panel === 'custom') && <select aria-label={name + ' ' + t('auto.filter')}
            value={config.record_type ?? ''} onChange={e => modify(i, { record_type: e.target.value as Schema['PanelConfig']['record_type'] || null })}>
            {panel === 'records' && <option value="">{t('auto.all')}</option>}
            {['note', 'todo', 'bookmark', 'decision', 'item'].map(type => <option key={type} value={type}>{t('auto.record.' + type)}</option>)}
          </select>}
          <button className={styles.icon} aria-label={t('auto.up') + ' ' + name} disabled={!i}
            onClick={() => move(i, i - 1)}><ArrowUp size={16} /></button>
          <button className={styles.icon} aria-label={t('auto.down') + ' ' + name} disabled={i === panels.length - 1}
            onClick={() => move(i, i + 1)}><ArrowDown size={16} /></button>
        </li>
      })}
    </ol>
    {changed && <p role="alert">{t('auto.changed')}</p>}
    {!available && <p role="alert">{t('auto.keep')}</p>}
    <ActionError error={state.error} />
    <div className={shared.actions}>
      <button className={shared.primary} onClick={save} disabled={state.busy || changed || !available}>{t('m2.save')}</button>
      <Dialog.Close className={shared.button}>{t('inbox.cancel')}</Dialog.Close>
    </div>
  </>
}

export function Customize(props: Props) {
  const { t } = useTranslation()
  const [open, toggle] = useState(false)
  return <Dialog.Root open={open} onOpenChange={toggle}>
    <Dialog.Trigger className={styles.configure}><SlidersHorizontal size={15} />{t('auto.configure')}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={shared.overlay} />
      <Dialog.Content className={[shared.section, shared.dialog].join(' ')}><Preferences {...props} close={() => toggle(false)} /></Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

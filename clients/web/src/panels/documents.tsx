import { useQueryClient } from '@tanstack/react-query'
import { FilePlus2, PencilLine, Save } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { useStore } from 'zustand'
import { errorCode } from '../api/errors'
import { DocumentList } from '../features/documents/list'
import { useViewer } from '../features/auth/viewer'
import { useWorkbench } from '../features/workbench/layout'
import { useAction } from '../ui/use-action'
import { ActionError } from '../ui/workspace'
import { panelKey } from './api'
import type { PanelProps } from './contract'
import { currentRecord, Detail, RecordList } from './record-parts'
import styles from './panels.module.css'

export default function Documents(props: PanelProps) {
  const { t } = useTranslation()
  const { panel } = props
  const client = useQueryClient()
  const user = useViewer().profile.user_id
  const { noteDrafts } = useWorkbench()
  const slot = panel.scope.id + '/' + (panel.params.id ?? 'new')
  const draft = useStore(noteDrafts, (state) => state.drafts.get(slot))
  const update = useStore(noteDrafts, (state) => state.update)
  const action = useAction()
  const [conflict, setConflict] = useState(false)
  const row = currentRecord(props, 'documents')
  const text = typeof row?.body.text === 'string' ? row.body.text : ''
  const changed = conflict || (draft && draft.version !== row?.version)
  const refresh = () => client.invalidateQueries({ queryKey: panelKey(user, panel.scope.id) })

  function edit() {
    action.setError(null)
    setConflict(false)
    update(slot, { original: text, text, version: row?.version, key: uuidv7() })
  }

  async function save() {
    if (!draft || changed || !draft.text.trim()) return
    try {
      const saved = await panel.api.saveNote(draft.text, draft.key, row)
      await refresh()
      if (noteDrafts.getState().drafts.get(slot) !== draft) return
      update(slot, null)
      if (!row) panel.openPanel('documents:' + saved.id)
    } catch (error) {
      if (errorCode(error) !== 'version_conflict') throw error
      setConflict(true)
      await refresh()
    }
  }

  async function discard() {
    if (draft && draft.text !== draft.original && !await panel.confirm({
      title: t('panels.discard'), description: t('panels.discardHelp'),
    })) return
    if (changed) await refresh()
    update(slot, null)
  }

  return <div className={styles.page}>
    {!row && !draft && <DocumentList panel={panel} />}
    {draft ? <form className={styles.editor} onSubmit={(event) => { event.preventDefault(); void action.action(save) }}>
      <header className={styles.heading}>
        <h2>{t(row ? 'panels.edit' : 'panels.create')}</h2>
        <span className={styles.muted}>{t('panels.plain')}</span>
      </header>
      {changed && <p role="alert" className={styles.warning}>{t('panels.conflict')}</p>}
      <textarea aria-label={t('panels.text')} placeholder={t('panels.firstLine')} maxLength={20000}
        readOnly={action.busy} value={draft.text}
        onChange={(event) => update(slot, { ...draft, text: event.target.value, key: uuidv7() })} />
      <div className={styles.actions}>
        <button className={styles.primary} disabled={!!changed || action.busy || !draft.text.trim() || draft.original === draft.text}>
          <Save />{t('panels.save')}
        </button>
        <button className={styles.button} type="button" disabled={action.busy}
          onClick={() => void action.action(discard)}>{t(changed ? 'panels.reload' : 'm2.cancel')}</button>
        <span className={styles.muted}>{draft.text.length} / 20000</span>
      </div>
      <ActionError error={action.error} />
    </form> : row ? <Detail row={row} note>
      <article className={styles.paper}>{text}</article>
      <button className={styles.button} onClick={edit}><PencilLine />{t('panels.edit')}</button>
    </Detail> : <RecordList notes action={
      <button className={styles.primary} onClick={edit}><FilePlus2 />{t('panels.create')}</button>
    } />}
  </div>
}

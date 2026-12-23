import { useQueryClient } from '@tanstack/react-query'
import { Check, Copy, KeyRound, RefreshCw } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { errorCode } from '../../api/errors'
import { responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, SecretNotice, formatTime } from '../../ui/workspace'
import { useStepUp } from '../auth/step-up'
import { useViewer, viewerKey } from '../auth/viewer'
import { duration, numericSummary } from '../experiments/queries'
import type { Experiment } from '../experiments/queries'
import styles from './quick.module.css'

function ExperimentToken() {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const confirm = useStepUp()
  const query = useQueryClient()
  const { action, busy, error, setError } = useAction()
  const pending = useRef<{ key: string; expires: string } | undefined>(undefined)
  const [secret, show] = useState<string | null>(null)
  function request() {
    void action(async () => {
      const intent = pending.current ??= { key: uuidv7(), expires: new Date(Date.now() + 30 * 86400000).toISOString() }
      const reply = await confirm(async headers => {
        const result = await api.POST('/v1/tokens', { headers, body: {
          name: 'Mantle SDK', expires_at: intent.expires,
          grants: [{ scope_pattern: 'user:' + user, ops: ['experiments.write'], confirm: 'never' }],
        } })
        if (result.response.status < 500 && errorCode(result.error) !== 'idempotency_in_progress') pending.current = undefined
        return responseData(result)
      }, true, intent.key)
      void query.invalidateQueries({ queryKey: [...viewerKey(user), 'tokens'] })
      if (reply.token === null) setError(t('security.secretUnavailable'))
      else show(reply.token)
    })
  }
  return <>
    {secret ? <SecretNotice values={[secret]} onDismiss={() => show(null)} /> :
      <button className={styles.secondary} disabled={busy} onClick={request}><KeyRound size={15} />
        {zh ? '创建实验写入令牌 · 30 天' : 'Create write-only token · 30 days'}</button>}
    <ActionError error={error} />
  </>
}

export function ExperimentSetup({ refresh }: { refresh: () => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const [project, select] = useState('')
  const [name, setName] = useState('')
  const [copied, set] = useState('')
  const [failed, fail] = useState(false)
  const sample = [
    'import os, mantle_sdk as mantle',
    'os.environ["MANTLE_URL"] = ' + JSON.stringify(window.location.origin),
    'mantle.init(project=' + JSON.stringify(project.trim() || 'vision') + ', name=' + JSON.stringify(name.trim() || 'run-01') + ')',
    '# mantle.log({"loss": loss}, step=step)',
    'mantle.finish()',
  ].join('\n')
  async function copy() {
    try { await navigator.clipboard.writeText(sample); set(sample); fail(false) }
    catch { fail(true) }
  }
  return <div className={styles.stack}>
    <p className={styles.muted}>{zh ? '在训练环境中安装 SDK，将实验写入令牌放到环境变量 MANTLE_TOKEN。'
      : 'Install the SDK in the training environment. Set MANTLE_TOKEN to an experiment write token.'}</p>
    <code className={styles.command}>pip install ./packages/mantle-sdk</code>
    <ExperimentToken />
    <div className={styles.pair}>
      <label>{zh ? '项目' : 'Project'}<input placeholder="vision" value={project} maxLength={64} onChange={e => select(e.target.value)} /></label>
      <label>{zh ? '实验名' : 'Run name'}<input placeholder="run-01" value={name} maxLength={100} onChange={e => setName(e.target.value)} /></label>
    </div>
    <pre className={styles.code}><code>{sample}</code></pre>
    {failed && <p role="alert">{zh ? '请选中上方代码复制。' : 'Select the code above to copy it.'}</p>}
    <div className={styles.actions}>
      <button className={styles.secondary} onClick={refresh}><RefreshCw size={14} />{zh ? '检查接入' : 'Check runs'}</button>
      <button className={styles.primary} onClick={() => void copy()}>{copied === sample ? <Check size={15} /> : <Copy size={15} />}
        {copied === sample ? zh ? '已复制' : 'Copied' : zh ? '复制代码' : 'Copy code'}</button>
    </div>
  </div>
}

export function ExperimentDetail({ item }: { item: Experiment }) {
  const { t, i18n } = useTranslation()
  const stats = numericSummary(item)
  return <div className={styles.stack}>
    <div className={styles.bio}>
      <div><strong>{item.name}</strong><small>{item.project}</small></div>
      <span className={styles.status} data-status={item.status}>{t('experiments.state.' + item.status)}</span>
    </div>
    <dl className={styles.metrics}>
      <div><dt>{t('experiments.started')}</dt><dd>{formatTime(item.created_at, i18n.language)}</dd></div>
      <div><dt>{t('experiments.duration')}</dt><dd>{duration(item.created_at, item.status === 'running' ? null : item.finished_at ?? item.last_seen_at)}</dd></div>
      {item.host && <div><dt>{t('experiments.host')}</dt><dd>{item.host}</dd></div>}
      {stats.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value.toLocaleString(i18n.language, { maximumSignificantDigits: 6 })}</dd></div>)}
    </dl>
    {item.notes && <p className={styles.instructions}>{item.notes}</p>}
  </div>
}

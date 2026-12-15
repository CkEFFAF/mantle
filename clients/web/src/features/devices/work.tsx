import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, Section, formatTime } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useViewer, viewerKey } from '../auth/viewer'
import { useStepUp } from '../auth/step-up'
import { Approval } from '../inbox/approval'
import { workspaceFeatures } from '../auth/features'
import { PreviewButton } from '../viewers/preview'
import { botsQuery } from '../workbench/queries'
import { isMobile, useMobile } from '../../ui/mobile'
import { FileInspector, FileSearch, readDeviceFile } from './file-service'
import { size } from './file-size'
import { DeviceTransfers } from './transfers'
import { SaveToLibrary } from './save-to-library'
import ui from './files.module.css'

type Decision = 'once' | 'always' | 'deny'

type Invoked = components['schemas']['DeviceInvokeReply']
type OpClass = components['schemas']['FolderGrantReply']['op_class']
type Entry = { name: string; kind: string; size: number; mtime: number }
const opClasses = ['files.read', 'files.write', 'shell', 'agent'] as const satisfies OpClass[]
const CHUNK = 512 * 1024

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function join(folder: string, name: string): string {
  const separator = folder.includes('\\') && !folder.includes('/') ? '\\' : '/'
  return folder.endsWith(separator) ? folder + name : folder + separator + name
}

function parent(folder: string): string {
  const trimmed = folder.replace(/[\\/]+$/, '')
  const cut = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\'))
  if (cut === 2 && /^[a-z]:/i.test(trimmed)) return trimmed.slice(0, 3)
  return cut <= 0 ? trimmed.slice(0, cut + 1) || '/' : trimmed.slice(0, cut)
}

function canEdit(path: string, write: string[] | boolean): boolean {
  if (typeof write === 'boolean') return write
  const normalize = (value: string) => (/^[A-Za-z]:[\\/]/.test(value)
    ? value.replaceAll('\\', '/').toLowerCase() : value).replace(/\/+$/, '')
  return write.some((root) => normalize(path).startsWith(normalize(root) + '/'))
}

function toBase64(bytes: Uint8Array): string {
  let text = ''
  for (let index = 0; index < bytes.length; index += 0x8000) {
    text += String.fromCharCode(...bytes.subarray(index, index + 0x8000))
  }
  return btoa(text)
}

function fromBase64(text: string): Uint8Array<ArrayBuffer> {
  const raw = atob(text)
  const bytes = new Uint8Array(raw.length)
  for (let index = 0; index < raw.length; index++) bytes[index] = raw.charCodeAt(index)
  return bytes
}

async function invoke(deviceId: string, op: 'system.info' | 'files.list' | 'files.read' | 'files.write' | 'shell.exec',
  args: Record<string, unknown>, timeout = 120): Promise<Invoked> {
  const reply = responseData(await api.POST('/v1/devices/{device_id}/invoke', {
    params: { path: { device_id: deviceId } },
    headers: op === 'shell.exec' ? { 'X-Mantle-Confirm': op } : {},
    body: { op, args: args as Record<string, components['schemas']['JsonValue']>, timeout_s: timeout },
  }))
  if (!reply.ok) throw new Error(reply.error ?? reply.error_code ?? 'The device refused')
  return reply
}

/** Files, commands and bot access on one of your own devices. */
export function DeviceWork({ deviceId, online }: { deviceId: string; online: boolean }) {
  const { t } = useTranslation()
  return <>
    {online ? <>
      <DeviceFiles deviceId={deviceId} />
      <DeviceCommand deviceId={deviceId} />
      <DeviceService deviceId={deviceId} />
    </> : <Section title={t('devices.work.files')}><p className={styles.meta}>{t('devices.work.offline')}</p></Section>}
    <BotAccess deviceId={deviceId} />
  </>
}

export function DeviceFiles({ deviceId, shared }: {
  deviceId: string; shared?: { roots: string[]; write: boolean | string[] }
}) {
  const features = useQuery(workspaceFeatures)
  const readOnly = useMobile() && (!features.isSuccess || !!features.data.layouts)
  const [file, inspect] = useState<string | null>(null)
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const action = useAction()
  const [folder, setFolder] = useState<string | null>(null)
  const [typed, setTyped] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const transferCache = useQueryClient()
  const [trackedCopy, setTrackedCopy] = useState(false)
  const [toLibrary, setToLibrary] = useState(false)
  const [copying, setCopying] = useState<string | null>(null)
  const info = useQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId, 'info'],
    queryFn: async () => record((await invoke(deviceId, 'system.info', {}, 30)).data),
    retry: false, enabled: !shared, gcTime: 0,
  })
  const v2 = features.data?.layouts === true && (!!shared || info.data?.file_service === 'files.v2')
  const canSave = !readOnly && !shared && v2 && features.data?.network === true
  const roots = shared?.roots ?? info.data?.allowed
  const allowed = Array.isArray(roots) ? roots.map(String) : []
  const current = folder ?? allowed[0] ?? null
  const listing = useInfiniteQuery({
    queryKey: [...viewerKey(profile.user_id), 'devices', deviceId, 'files', shared, current, v2],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => {
      if (v2) return responseData(await api.GET('/v1/devices/{device_id}/files', {
        signal, params: { path: { device_id: deviceId }, query: { path: current ?? '', cursor: pageParam, limit: 100 } },
      }))
      const data = record((await invoke(deviceId, 'files.list', { path: current }, 30)).data)
      return { path: String(data.path ?? current), entries: (Array.isArray(data.entries) ? data.entries : []) as Entry[],
        truncated: data.truncated === true, next_cursor: null }
    },
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: current !== null && (v2 || (!shared && info.isSuccess && !features.isPending)),
    retry: false, gcTime: 0,
  })
  const first = listing.data?.pages[0]
  const entries = listing.data?.pages.flatMap((page) => page.entries) ?? []
  const devices = useQuery({
    enabled: !readOnly && !shared && copying !== null,
    queryKey: [...viewerKey(profile.user_id), 'devices', 'owned-online'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices', { params: { query: { limit: 100 } }, signal }))
      .items.filter((device) => !('shared_by' in device)),
  })

  function browse(path: string) {
    setFolder(path)
    setTyped('')
    setCopying(null)
    setToLibrary(false)
    setNotice(null)
    action.setError(null)
  }

  function open(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (typed.trim()) browse(typed.trim())
  }

  function download(entry: Entry) {
    if (!current) return
    void action.action(async () => {
      const path = join(current, entry.name)
      const progress = (done: number, total: number) =>
        setNotice(t('devices.work.progress', { done: size(done, i18n.language), total: size(total, i18n.language) }))
      let blob: Blob
      if (v2) blob = await readDeviceFile(deviceId, path, progress)
      else {
        const parts: Uint8Array<ArrayBuffer>[] = []
        let offset = 0
        for (;;) {
          const data = record((await invoke(deviceId, 'files.read', { path, offset, length: CHUNK })).data)
          const chunk = fromBase64(String(data.data ?? ''))
          parts.push(chunk)
          offset += chunk.length
          progress(offset, Number(data.size ?? 0))
          if (data.eof === true || chunk.length === 0) break
        }
        blob = new Blob(parts)
      }
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = entry.name
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
      setNotice(t('devices.work.downloaded', { name: entry.name }))
    })
  }

  function upload(file: File) {
    if (readOnly || !current) return
    void action.action(async () => {
      const target = join(current, file.name)
      const transfer_id = crypto.randomUUID()
      let offset = 0
      const checkWidth = () => {
        if (features.data?.layouts && isMobile()) throw new Error(t('mobile.readOnly'))
      }
      try {
        do {
          const chunk = new Uint8Array(await file.slice(offset, offset + CHUNK).arrayBuffer())
          checkWidth()
          await invoke(deviceId, 'files.write', { path: target, data: toBase64(chunk), mode: 'stage', transfer_id, offset })
          offset += chunk.length
          setNotice(t('devices.work.progress', { done: size(offset, i18n.language), total: size(file.size, i18n.language) }))
        } while (offset < file.size)
        checkWidth()
        await invoke(deviceId, 'files.write', { path: target, mode: 'commit', transfer_id, offset })
      } catch (error) {
        await invoke(deviceId, 'files.write', { path: target, mode: 'abort', transfer_id }).catch(() => undefined)
        throw error
      }
      setNotice(t('devices.work.uploaded', { name: file.name }))
      await listing.refetch()
    })
  }

  function copy(event: FormEvent<HTMLFormElement>, name: string) {
    event.preventDefault()
    if (readOnly || !current || (canSave && toLibrary)) return
    const fields = new FormData(event.currentTarget)
    const to = String(fields.get('to_device') ?? '')
    const path = String(fields.get('to_path') ?? '').trim()
    void action.action(async () => {
      if (features.data?.network && fields.get('track') === 'on') {
        setNotice(null)
        responseData(await api.POST('/v1/transfers', { body: {
          from_device: deviceId, from_path: join(current, name), to_device: to, to_path: path,
          on_conflict: fields.get('conflict') === 'rename' ? 'rename'
            : fields.get('conflict') === 'overwrite' ? 'overwrite' : 'fail',
        } }))
        setCopying(null)
        setNotice(t('devices.transfers.started'))
        await transferCache.invalidateQueries({ queryKey: [...viewerKey(profile.user_id), 'transfers'] })
        return
      }
      setNotice(t('devices.work.copying'))
      const copied = responseData(await api.POST('/v1/device-transfers', { body: {
        from_device: deviceId, from_path: join(current, name), to_device: to, to_path: path,
        overwrite: fields.get('overwrite') === 'on',
      } }))
      setCopying(null)
      setNotice(t('devices.work.copied', { size: size(copied.bytes, i18n.language), path: copied.path }))
    })
  }

  return <>
  <Section title={t('devices.work.files')}>
    {readOnly && <p className={styles.meta}>{t('mobile.readOnly')}</p>}
    {!shared && <QueryStatus {...info} />}
    {!shared && info.data && allowed.length === 0 && <p className={styles.meta}>{t('devices.work.noFolders')}</p>}
    {allowed.length > 0 && <p className={styles.meta}>{t('devices.work.allowed')}: {allowed.map((root) => <button
      key={root} type="button" className={styles.button} onClick={() => browse(root)}>{root}</button>)}</p>}
    <form className={styles.row + ' ' + ui.path} onSubmit={open}>
      <Input label={t('devices.work.folder')} value={typed} placeholder={current ?? '/'}
        onChange={(event) => setTyped(event.target.value)} maxLength={1024} />
      <button type="submit" className={styles.button}>{t('devices.work.open')}</button>
    </form>
    {current !== null && <>
      <div className={styles.actions + ' ' + ui.path}>
        <strong>{first?.path ?? current}</strong>
        <button type="button" className={styles.button} disabled={allowed.includes(current) || parent(current) === current}
          onClick={() => browse(parent(current))}>{t('devices.work.up')}</button>
        <button type="button" className={styles.button} disabled={listing.isFetching} onClick={() => { void listing.refetch() }}>{t('m2.refresh')}</button>
        {!readOnly && !shared && <label className={styles.button}>{t('devices.work.upload')}
          <input type="file" hidden disabled={action.busy} onChange={(event) => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) upload(file)
          }} /></label>}
      </div>
      {v2 && <FileSearch key={current} deviceId={deviceId} root={current} open={browse} inspect={inspect} />}
      <QueryStatus {...listing} />
      {listing.isSuccess && <ul className={styles.list + ' ' + ui.path}>
        {entries.length === 0 && <li className={styles.meta}>{t('devices.work.empty')}</li>}
        {entries.map((entry) => <li key={entry.name} className={styles.row}>
          {entry.kind === 'dir'
            ? <button type="button" className={styles.button} onClick={() => browse(join(current, entry.name))}>{entry.name}/</button>
            : <span>{entry.name} <small className={styles.meta}>{size(entry.size, i18n.language)} · {formatTime(new Date(entry.mtime * 1000).toISOString(), i18n.language)}</small></span>}
          {entry.kind === 'file' && <span className={styles.actions}>
            {v2 && <PreviewButton className={styles.button} target={{ device: deviceId, name: entry.name, path: join(current, entry.name) }} />}
            {v2 && <button type="button" className={styles.button} onClick={() => inspect(join(current, entry.name))}>{t('devices.files.details')}</button>}
            <button type="button" className={styles.button} disabled={action.busy} onClick={() => download(entry)}>{t('devices.work.download')}</button>
          </span>}
          {!readOnly && !shared && (entry.kind === 'file' || (v2 && entry.kind === 'dir')) && <button type="button" className={styles.button} onClick={() => { setToLibrary(false); setTrackedCopy(false); setCopying(copying === entry.name ? null : entry.name) }}>{t('devices.work.copyTo')}</button>}
          {!readOnly && !shared && copying === entry.name && <form className={styles.form} onSubmit={(event) => copy(event, entry.name)}>
            {canSave && entry.kind === 'file' &&
              <label className={styles.checkbox}><input type="checkbox" name="library" checked={toLibrary}
                onChange={event => { setTrackedCopy(false); setToLibrary(event.currentTarget.checked) }} />
                {t('devices.transfers.library')}
              </label>}
            {canSave && entry.kind === 'file' && toLibrary
              ? <SaveToLibrary device={deviceId} path={join(current, entry.name)} name={entry.name} />
              : <>
                <label>{t('devices.work.targetDevice')}<select name="to_device" required defaultValue={entry.kind === 'dir' ? '' : deviceId}>
                  {devices.data?.filter((device) => entry.kind !== 'dir' || device.id !== deviceId).map((device) => <option key={device.id} value={device.id}>{device.name}</option>)}
                </select></label>
                <Input name="to_path" label={t('devices.work.targetPath')} required maxLength={1024}
                  defaultValue={join(current, entry.name)} />
                {features.data?.network && v2 && entry.kind === 'file' &&
                  <label><input type="checkbox" name="track" checked={trackedCopy} onChange={event => setTrackedCopy(event.currentTarget.checked)} /> {t('devices.transfers.track')}</label>}
                {features.data?.network && v2 && entry.kind === 'file' && trackedCopy
                  ? <label>{t('devices.transfers.conflict')}
                    <select name="conflict" defaultValue="fail">
                      <option value="fail">{t('devices.transfers.fail')}</option>
                      <option value="rename">{t('devices.transfers.rename')}</option>
                      <option value="overwrite">{t('devices.work.overwrite')}</option>
                    </select>
                  </label>
                  : <label><input type="checkbox" name="overwrite" /> {t('devices.work.overwrite')}</label>}
                <button type="submit" className={styles.primary} disabled={action.busy}>{t('devices.work.copy')}</button>
              </>}
          </form>}
        </li>)}
      </ul>}
      {listing.hasNextPage && <button type="button" className={styles.button} disabled={listing.isFetching}
        onClick={() => void listing.fetchNextPage()}>{t('workspace.more')}</button>}
      {!v2 && first?.truncated && <p className={styles.meta}>{t('devices.work.truncated')}</p>}
      {v2 && file && <FileInspector key={file} deviceId={deviceId} path={file} canWrite={!readOnly && canEdit(file, shared?.write ?? true)}
        close={() => inspect(null)} saved={() => {
          inspect(null)
          setNotice(t('devices.files.saved'))
          void listing.refetch()
        }} />}
    </>}
    {notice && <p className={styles.meta} role="status">{notice}</p>}
    <ActionError error={action.error} />
  </Section>
  {!shared && features.data?.network && <DeviceTransfers deviceId={deviceId} />}
  </>
}

function DeviceCommand({ deviceId }: { deviceId: string }) {
  const { t } = useTranslation()
  const action = useAction()
  const [result, setResult] = useState<{ code: unknown; out: string; err: string; logs: string[] } | null>(null)
  return <Section title={t('devices.work.command')}>
    <form className={styles.form} onSubmit={(event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      if (!window.confirm(t('devices.work.confirmCommand', { command: String(fields.get('command')), cwd: String(fields.get('cwd')) }))) return
      void action.action(async () => {
        const reply = await invoke(deviceId, 'shell.exec', {
          command: String(fields.get('command')), cwd: String(fields.get('cwd')), timeout_s: 600,
        }, 660)
        const data = record(reply.data)
        setResult({ code: data.exit_code, out: String(data.stdout_tail ?? ''), err: String(data.stderr_tail ?? ''), logs: reply.logs ?? [] })
      })
    }}>
      <div className={styles.columns}>
        <Input name="cwd" label={t('devices.work.cwd')} required maxLength={1024} />
        <Input name="command" label={t('devices.work.commandLine')} required maxLength={4000} />
      </div>
      <button type="submit" className={styles.primary} disabled={action.busy}>{action.busy ? t('devices.work.running') : t('devices.work.run')}</button>
    </form>
    <ActionError error={action.error} />
    {result && <div>
      <p className={styles.meta}>{t('devices.work.exitCode', { code: String(result.code) })}</p>
      <pre className={styles.data}>{result.out || result.logs.join('\n')}</pre>
      {result.err && <pre className={styles.data}>{result.err}</pre>}
    </div>}
  </Section>
}

/** Open TensorBoard, Jupyter or another page served on the device, on Mantle's proxy origin. */
function DeviceService({ deviceId }: { deviceId: string }) {
  const { t } = useTranslation()
  const action = useAction()
  const [notice, setNotice] = useState('')
  return <Section title={t('devices.work.service')}>
    <p className={styles.meta}>{t('devices.work.serviceHint')}</p>
    <form className={styles.form} onSubmit={(event) => {
      event.preventDefault()
      const port = Number(new FormData(event.currentTarget).get('port'))
      // Open the tab now, while the click still counts, then point it at the view.
      const tab = window.open('', '_blank')
      if (tab) tab.opener = null
      setNotice('')
      void action.action(async () => {
        try {
          const opened = responseData(await api.POST('/v1/devices/{device_id}/proxy-sessions', {
            params: { path: { device_id: deviceId } }, body: { port },
          }))
          if (tab) tab.location.href = opened.url
          else window.open(opened.url, '_blank', 'noopener,noreferrer')
          setNotice(t('devices.work.serviceOpened', { port }))
        } catch (error) {
          tab?.close()
          throw error
        }
      })
    }}>
      <Input name="port" label={t('devices.work.port')} type="number" min={1} max={65535} required defaultValue="6006" />
      <button type="submit" className={styles.primary} disabled={action.busy}>{t('devices.work.openService')}</button>
    </form>
    {notice && <p className={styles.meta} role="status">{notice}</p>}
    <ActionError error={action.error} />
  </Section>
}

function BotAccess({ deviceId }: { deviceId: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const cache = useQueryClient()
  const action = useAction()
  const verify = useStepUp()
  const grantsKey = [...viewerKey(profile.user_id), 'devices', deviceId, 'folder-grants']
  const approvalsKey = [...viewerKey(profile.user_id), 'approvals']
  const grants = useQuery({
    queryKey: grantsKey,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/devices/{device_id}/folder-grants', {
      params: { path: { device_id: deviceId } }, signal,
    })),
  })
  const approvals = useQuery({
    queryKey: approvalsKey,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/approvals', { signal })),
    refetchInterval: 10_000,
  })
  const bots = useQuery(botsQuery(profile.user_id))
  const botName = (id: string | null) => id === null ? t('devices.work.allBots') : bots.data?.find((bot) => bot.id === id)?.name ?? id
  const pending = approvals.data?.filter((approval) => approval.device_id === deviceId) ?? []

  function refresh() {
    void cache.invalidateQueries({ queryKey: grantsKey })
    void cache.invalidateQueries({ queryKey: approvalsKey })
  }

  return <Section title={t('devices.work.access')}>
    <p className={styles.meta}>{t('devices.work.accessHint')}</p>
    {pending.length > 0 && <ul className={styles.list}>{pending.map((approval) => approval.action
      ? <li key={approval.id}><Approval approval={approval} user={profile.user_id} disabled={approvals.isFetching}
          done={refresh} refresh={refresh} /></li>
      : <li key={approval.id} className={styles.row}>
      <span><strong>{botName(approval.bot_id)}</strong> · {approval.op} · <code>{approval.path}</code>
        {typeof approval.detail.description === 'string' && <span className={styles.meta}> · {approval.detail.description}</span>}
        {typeof approval.detail.agent === 'string' && <span className={styles.meta}> · {approval.detail.agent}</span>}
        {typeof approval.detail.title === 'string' && <span className={styles.meta}> · {approval.detail.title}</span>}
      </span>
      {/* A running agent's own request is once-only: "always" would widen its folder grant. */}
      <span className={styles.actions}>{(approval.op === 'agent.permission'
        ? ['once', 'deny'] satisfies Decision[]
        : ['once', 'always', 'deny'] satisfies Decision[]).map((decision) => <button key={decision}
        type="button" className={decision === 'deny' ? styles.danger : styles.button} disabled={action.busy}
        onClick={() => { void action.action(async () => {
          await verify(async (headers) => responseData(await api.POST('/v1/approvals/{approval_id}/decide', {
            params: { path: { approval_id: approval.id } }, headers, body: { decision },
          })), decision === 'always')
          refresh()
        }) }}>{t(`devices.work.decide.${decision}`)}</button>)}</span>
    </li>)}</ul>}
    <QueryStatus {...grants} />
    {grants.data?.length === 0 && <p className={styles.meta}>{t('devices.work.noGrants')}</p>}
    {grants.data && grants.data.length > 0 && <ul className={styles.list}>{grants.data.map((grant) => <li key={grant.id} className={styles.row}>
      <span><code>{grant.root}</code> · {t(`devices.work.class.${grant.op_class.replace('.', '_')}`)} · {botName(grant.bot_id)}
        {grant.uses_left !== null && ` · ${t('devices.work.usesLeft', { count: grant.uses_left })}`}
        <small className={styles.meta}> · {formatTime(grant.created_at, i18n.language)}</small></span>
      <button type="button" className={styles.danger} disabled={action.busy} onClick={() => { void action.action(async () => {
        requireOk(await api.DELETE('/v1/devices/{device_id}/folder-grants/{grant_id}', {
          params: { path: { device_id: deviceId, grant_id: grant.id } },
        }))
        refresh()
      }) }}>{t('devices.work.revoke')}</button>
    </li>)}</ul>}
    <form className={styles.form} onSubmit={(event) => {
      event.preventDefault()
      const form = event.currentTarget
      const fields = new FormData(form)
      const bot = String(fields.get('bot_id') ?? '')
      void action.action(async () => {
        responseData(await api.POST('/v1/devices/{device_id}/folder-grants', {
          params: { path: { device_id: deviceId } },
          body: { root: String(fields.get('root')), op_class: String(fields.get('op_class')) as OpClass, bot_id: bot || null },
        }))
        form.reset()
        refresh()
      })
    }}>
      <div className={styles.columns}>
        <Input name="root" label={t('devices.work.root')} required maxLength={1024} />
        <label>{t('devices.work.kind')}<select name="op_class">
          {opClasses.map((value) => <option key={value} value={value}>{t(`devices.work.class.${value.replace('.', '_')}`)}</option>)}
        </select></label>
        <label>{t('devices.work.bot')}<select name="bot_id" defaultValue="">
          <option value="">{t('devices.work.allBots')}</option>
          {bots.data?.map((bot) => <option key={bot.id} value={bot.id}>{bot.name}</option>)}
        </select></label>
      </div>
      <button type="submit" className={styles.button} disabled={action.busy}>{t('devices.work.addGrant')}</button>
    </form>
    <ActionError error={action.error} />
  </Section>
}

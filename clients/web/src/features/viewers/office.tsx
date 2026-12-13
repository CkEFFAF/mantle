import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Eye, FilePenLine, FileText, X } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useMobile } from '../../ui/mobile'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { Failure, transient } from './controls'
import { Boundary } from './preview'
import ui from './viewer.module.css'

const Viewer = lazy(() => import('./viewer'))
export const officeFile = (name: string) => /.+\.(docx|xlsx|pptx|odt|ods|odp)$/i.test(name)

type FileRef = { item: string; revision: string; name: string }

function Preview({ file }: { file: FileRef }) {
  const { t } = useTranslation()
  const [attempt, setAttempt] = useState(0)
  const [render, setRender] = useState(0)
  const retry = () => setAttempt((value) => value + 1)
  const status = useQuery({
    queryKey: ['office-pdf', file.item, file.revision, attempt],
    queryFn: async ({ signal, client, queryKey }) => {
      const path = { item_id: file.item }
      if (!client.getQueryData(queryKey)) {
        return responseData(await api.POST('/v1/library/{item_id}/office/preview', {
          signal, params: { path }, body: { version: file.revision, retry: attempt > 0 },
        }))
      }
      return responseData(await api.GET('/v1/library/{item_id}/office/preview', {
        signal, params: { path, query: { version: file.revision } },
      }))
    },
    ...transient,
    refetchInterval: ({ state }) => state.status !== 'error' && state.data?.state === 'pending' ? 1500 : false,
  })
  if (status.isError) return <Failure error={status.error} retry={retry} />
  if (!status.data || status.data.state === 'pending') {
    return <p className={ui.status} role="status">{t('viewer.officeConverting')}</p>
  }
  if (status.data.state !== 'ready' || !status.data.size) return <div className={ui.status} role="alert">
    {t('viewer.officeFailed')}<button onClick={retry}>{t('retry')}</button>
  </div>
  const reload = () => setRender((value) => value + 1)
  return <Boundary key={render} fallback={<Failure error={new Error()} retry={reload} />}>
    <Suspense fallback={<p className={ui.status}>{t('viewer.loading')}</p>}>
      <Viewer target={{ ...file, name: file.name + '.pdf', size: status.data.size, officePdf: true, collaborative: true }} reload={reload} />
    </Suspense>
  </Boundary>
}

function Editor({ file, back }: { file: FileRef; back: () => void }) {
  const { t, i18n } = useTranslation()
  const [target] = useState(() => 'office-' + crypto.randomUUID())
  const [failure, setFailure] = useState<unknown>()
  const [expires, setExpires] = useState<number>()
  const [expired, setExpired] = useState(false)
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    async function start() {
      // Keep the credential outside query caches, router state, URLs and persistent DOM.
      const launch = responseData(await api.POST('/v1/library/{item_id}/office', {
        signal: controller.signal, params: { path: { item_id: file.item } },
        body: { version: file.revision, mode: 'edit' },
      }))
      if (controller.signal.aborted || !frame.current) return
      const url = new URL(launch.action)
      if (url.hostname.replace(/\.$/, '') === location.hostname.replace(/\.$/, '') || url.username || url.password
        || !(url.protocol === 'https:' || (url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)))) {
        throw new Error('Invalid editor')
      }
      const form = document.createElement('form')
      form.action = url.href
      form.target = target
      form.method = 'POST'
      form.autocomplete = 'off'
      for (const [key, value] of [['access_token', launch.access_token], ['access_token_ttl', String(launch.access_token_ttl)]] as const) {
        const field = document.createElement('input')
        field.type = 'hidden'
        field.name = key
        field.value = value
        form.append(field)
      }
      document.body.append(form)
      try { form.submit() } finally { form.remove() }
      setExpires(launch.access_token_ttl)
      timer = window.setTimeout(() => setExpired(true), Math.max(0, launch.access_token_ttl - Date.now()))
    }
    void start().catch((error: unknown) => { if (!controller.signal.aborted) setFailure(error) })
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [file, target])
  if (failure) return <Failure error={failure} retry={back} />
  return <>
    <div className={ui.tools} role="status">{expired ? t('viewer.officeExpired') : expires
      ? t('viewer.officeDeadline', { time: new Date(expires).toLocaleTimeString(i18n.language) })
      : t('viewer.loading')}</div>
    <iframe ref={frame} className={ui.editor} name={target} title={t('viewer.officeEditor')}
      referrerPolicy="no-referrer" sandbox="allow-scripts allow-same-origin allow-forms allow-downloads" />
  </>
}

function Choices({ file, canEdit, edit }: { file: FileRef; canEdit: boolean; edit: () => void }) {
  const { t } = useTranslation()
  const options = useQuery({
    queryKey: ['office-options'], ...transient,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/office', { signal })),
  })
  if (options.isError) return <Failure error={options.error} retry={() => void options.refetch()} />
  if (!options.data) return <p className={ui.status}>{t('viewer.loading')}</p>
  return <>
    {canEdit && options.data.editor && <div className={ui.tools}>
      <button onClick={edit}><FilePenLine size={16} />{t('viewer.officeEdit')}</button>
      <span>{t('viewer.officeEditHint')}</span>
    </div>}
    {options.data.preview ? <Preview file={file} /> : <p className={ui.status}>{t('viewer.officeUnavailable')}</p>}
  </>
}

export function OfficeButton({ item, name, revision, refresh, className, expanded, versionTime }: FileRef & {
  refresh?: () => Promise<void>; className?: string; expanded?: boolean; versionTime?: string
}) {
  const { t } = useTranslation()
  const [file, setFile] = useState<FileRef>()
  const [editing, edit] = useState(false)
  const readOnly = useMobile()
  function toggle(open: boolean) {
    if (open) setFile({ item, name, revision })
    else if (!editing || window.confirm(t('viewer.officeClose'))) {
      if (editing) void refresh?.()
      edit(false)
      setFile(undefined)
    }
  }
  const label = versionTime ? t('viewer.officeVersion', { name, time: versionTime })
    : expanded ? t('viewer.office') : t('viewer.open', { name })
  return <Dialog.Root open={!!file} onOpenChange={toggle}>
    <Dialog.Trigger asChild>
      <button type="button" aria-label={label} title={label} className={className}>
        {expanded ? <><FilePenLine />{label}</> : <Eye size={17} />}
      </button>
    </Dialog.Trigger>
    {file && <Dialog.Portal>
      <Dialog.Overlay className={ui.overlay} />
      <Dialog.Content className={ui.dialog} onInteractOutside={(event) => { if (editing) event.preventDefault() }}>
        <div className={ui.heading}>
          <span className={ui.glyph}><FileText size={22} /></span>
          <div>
            <Dialog.Title>{file.name}</Dialog.Title>
            <Dialog.Description>{t(editing ? 'viewer.officeEditor' : 'viewer.library')}</Dialog.Description>
          </div>
          <Dialog.Close className={ui.close} aria-label={t('viewer.close')}><X size={18} /></Dialog.Close>
        </div>
        {editing && readOnly && <p role="status">{t('mobile.readOnly')}</p>}
        {editing ? <div className={ui.editorHost} hidden={readOnly} inert={readOnly}><Editor file={file} back={() => edit(false)} /></div>
          : <Choices file={file} canEdit={!readOnly && !!refresh} edit={() => edit(true)} />}
      </Dialog.Content>
    </Dialog.Portal>}
  </Dialog.Root>
}

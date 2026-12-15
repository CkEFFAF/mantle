import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { panelKey } from '../../panels/api'
import { uploadFromDevice } from '../../panels/library-upload'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import styles from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { readDeviceRange } from './file-service'

type Source = { device: string; path: string; name: string }
const RANGE = 2 * 1024 * 1024

async function snapshot({ device, path, name }: Source, signal: AbortSignal) {
  const result = await api.GET('/v1/devices/{device_id}/files/stat', {
    params: { path: { device_id: device }, query: { path, hash: true } }, signal,
  })
  if (result.response.status === 504) throw { error: { code: 'device_hash_timeout' } }
  const stat = responseData(result)
  const { size, version, content_hash: sha256 } = stat
  if (stat.kind !== 'file' || !version || !sha256 || !/^[0-9a-f]{64}$/.test(sha256)
    || !Number.isSafeInteger(size) || size < 0) throw { error: { code: 'version_conflict' } }
  // Read at most four version-pinned ranges into one library part. Keep offsets in order.
  async function read(offset: number, length: number) {
    const bytes = new Uint8Array(length)
    const ranges: Promise<void>[] = []
    for (let i = 0; i < length; i += RANGE) {
      const count = Math.min(RANGE, length - i)
      ranges.push(readDeviceRange(device, path, offset + i, count, version, size, signal)
        .then(({ data }) => { bytes.set(new Uint8Array(data), i) }))
    }
    await Promise.all(ranges)
    return bytes.buffer
  }
  return { name, size, sha256, read }
}

export function SaveToLibrary(source: Source) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const query = useQueryClient()
  const { action, busy, error } = useAction()
  const pending = useRef<AbortController | null>(null)
  const [transfer, track] = useState<{ digest: string; percent: number; cancel: () => Promise<void> } | null>(null)
  const [copying, markCopying] = useState(false)
  const [paused, pause] = useState(false)
  const percent = transfer?.percent ?? null
  const [saved, save] = useState<string>()
  useEffect(() => () => pending.current?.abort(), [])
  const start = () => action(async () => {
    const controller = new AbortController()
    pending.current = controller
    markCopying(true)
    pause(false)
    try {
      const file = await snapshot(source, controller.signal)
      if (transfer && file.sha256 !== transfer.digest) throw { error: { code: 'upload_changed' } }
      const item = await uploadFromDevice(file, user, controller.signal, (value, discard) => {
        track({ digest: file.sha256, percent: value, cancel: discard })
      })
      if (controller.signal.aborted) return
      track(null)
      save(item.id)
      await query.invalidateQueries({ queryKey: [...panelKey(user, 'user:' + user), 'library'] })
    } catch (reason) {
      if (controller.signal.aborted) pause(true)
      else throw reason
    } finally {
      controller.abort()
      pending.current = null
      markCopying(false)
    }
  })
  const discard = () => action(async () => {
    await transfer?.cancel()
    track(null)
    pause(false)
  })
  if (saved) return <Link to="/library" search={{ focus: saved }}>{t('devices.transfers.open')}</Link>
  return <>
    <p className={styles.meta}>{t('devices.transfers.libraryHint')}</p>
    {percent !== null && <progress value={percent} max={100} aria-label={source.name} />}
    <div className={styles.actions}>
      {copying ? <>
        <span role="status">{percent === null ? t('devices.transfers.checking')
          : percent === 100 ? t('devices.transfers.finalizing') : t('devices.transfers.saving', { percent })}</span>
        {percent !== 100 && <button type="button" className={styles.button} onClick={() => pending.current?.abort()}>
          {t('devices.transfers.pause')}
        </button>}
      </> : <>
        <button type="button" className={styles.primary} disabled={busy} onClick={() => void start()}>
          {t(paused || percent !== null ? 'devices.transfers.resume' : 'devices.transfers.save')}
        </button>
        {transfer && <button type="button" className={styles.button} disabled={busy} onClick={() => void discard()}>
          {t('devices.transfers.cancel')}
        </button>}
      </>}
    </div>
    <ActionError error={error} />
  </>
}

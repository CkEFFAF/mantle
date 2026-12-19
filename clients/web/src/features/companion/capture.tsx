import { useEffect, useRef, useState } from 'react'
import type { PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import styles from './quick.module.css'

type Point = { x: number; y: number }
type Region = { left: number; top: number; width: number; height: number }
const region = (a: Point, b: Point): Region => ({
  left: Math.min(a.x, b.x), top: Math.min(a.y, b.y), width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y),
})

async function snapshot() {
  const feed = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false })
  try {
    const video = document.createElement('video')
    video.srcObject = feed
    video.muted = true
    await video.play()
    return await createImageBitmap(video)
  } finally {
    for (const track of feed.getTracks()) track.stop()
  }
}

export function Capture({ choose }: { choose: (file: File) => void }) {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const [failed, fail] = useState(false)
  const [loading, wait] = useState(false)
  const [source, set] = useState<ImageBitmap>()
  const [box, select] = useState<Region>()
  const origin = useRef<Point | undefined>(undefined)
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    if (!source) return
    const node = canvas.current
    if (!node) return
    node.width = source.width
    node.height = source.height
    node.getContext('2d')?.drawImage(source, 0, 0)
    return () => source.close()
  }, [source])
  async function load(file?: File) {
    wait(true)
    fail(false)
    try {
      const image = file ? await createImageBitmap(file) : await snapshot()
      select(undefined)
      set(image)
    } catch { fail(true) }
    finally { wait(false) }
  }
  function point(e: PointerEvent<HTMLCanvasElement>) {
    const rect = e.currentTarget.getBoundingClientRect()
    const clamp = (ratio: number) => Math.min(100, Math.max(0, ratio * 100))
    return { x: clamp((e.clientX - rect.left) / rect.width), y: clamp((e.clientY - rect.top) / rect.height) }
  }
  function crop() {
    if (!source || !box || box.width < 1 || box.height < 1) return
    const cropped = document.createElement('canvas')
    cropped.width = Math.floor(source.width * box.width / 100)
    cropped.height = Math.floor(source.height * box.height / 100)
    cropped.getContext('2d')?.drawImage(source, source.width * box.left / 100, source.height * box.top / 100,
      cropped.width, cropped.height, 0, 0, cropped.width, cropped.height)
    cropped.toBlob(blob => {
      if (blob) choose(new File([blob], 'capture-' + uuidv7() + '.png', { type: 'image/png' }))
      else fail(true)
    })
  }
  return <div className={styles.stack}>
    <small>{zh ? '选择窗口后只截一帧。拖动框选，确认发送时仅上传选区到资料库。' :
      'Capture one frame, then drag a selection. Only the selected area is uploaded when you send.'}</small>
    {typeof navigator.mediaDevices?.getDisplayMedia === 'function' && <button disabled={loading} className={styles.secondary} onClick={() => void load()}>
      {zh ? '选择窗口或屏幕' : 'Choose window or screen'}</button>}
    <input type="file" aria-label={zh ? '选择截图' : 'Choose image'} accept="image/png,image/jpeg,image/webp"
      disabled={loading} onChange={e => { const file = e.target.files?.[0]; if (file) void load(file) }} />
    {failed && <p role="alert">{zh ? '无法读取截图，请重新选择。' : 'Capture unavailable. Choose another image.'}</p>}
    {source && <>
      <div className={styles.capture}>
        <canvas ref={canvas} onPointerDown={e => {
          if (!e.isPrimary || e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          origin.current = point(e)
          select(undefined)
        }} onPointerMove={e => {
          if (origin.current && e.currentTarget.hasPointerCapture(e.pointerId)) select(region(origin.current, point(e)))
        }} onPointerUp={e => {
          if (origin.current) select(region(origin.current, point(e)))
          origin.current = undefined
        }} onPointerCancel={() => { origin.current = undefined; select(undefined) }} />
        {box && <span style={{ left: box.left + '%', top: box.top + '%', width: box.width + '%', height: box.height + '%' }} />}
      </div>
      <div className={styles.actions}>
        <button className={styles.secondary} onClick={() => select({ left: 0, top: 0, width: 100, height: 100 })}>
          {zh ? '选择整张' : 'Select all'}</button>
        <button className={styles.primary} disabled={loading || !box || box.width < 1 || box.height < 1} onClick={crop}>
          {zh ? '用选区提问' : 'Ask about selection'}</button>
      </div>
    </>}
  </div>
}

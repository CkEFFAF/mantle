import { useEffect, useRef, useState } from 'react'
import type { Experiment } from '../experiments/queries'
import type { Task } from '../workbench/queries'
import type { Pose } from './motion'

type Item = { id: string; status: string }
export type Notice = { kind: 'task' | 'lab'; id: string; label: string; pose: Pose }

export function change<T extends Item>(old: T[], items: T[]) {
  const before = new Map(old.map(row => [row.id, row.status]))
  return items.find(item => before.has(item.id) && before.get(item.id) !== item.status &&
    ['waiting', 'finished', 'failed', 'crashed', 'done', 'running'].includes(item.status))
}

export function useActivity(tasks?: Task[], labs?: Experiment[]) {
  const last = useRef<{ tasks?: Task[]; labs?: Experiment[] }>({})
  const [notice, set] = useState<Notice>()
  useEffect(() => {
    const task = tasks && last.current.tasks && change(last.current.tasks, tasks)
    const lab = labs && last.current.labs && change(last.current.labs, labs)
    last.current = { tasks, labs }
    if (lab) set({ kind: 'lab', id: lab.id, label: lab.name,
      pose: lab.status === 'finished' ? 'happy' : lab.status === 'running' ? 'lab' : 'waiting' })
    else if (task) set({ kind: 'task', id: task.id, label: task.title,
      pose: task.status === 'done' ? 'happy' : task.status === 'running' ? 'working' : 'waiting' })
  }, [tasks, labs])
  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => set(undefined), 6500)
    return () => window.clearTimeout(timer)
  }, [notice])
  return notice
}

export function useClock(deadline?: number) {
  const [now, tick] = useState(() => Date.now())
  useEffect(() => {
    if (!deadline) return
    tick(Date.now())
    const id = window.setInterval(() => {
      const current = Date.now()
      tick(current)
      if (current >= deadline) window.clearInterval(id)
    }, 1000)
    return () => window.clearInterval(id)
  }, [deadline])
  return now
}

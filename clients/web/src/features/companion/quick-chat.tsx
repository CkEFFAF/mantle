import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUp, MessageCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { uploadFile } from '../../panels/library-upload'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { conversationList, messageKey, messagesQuery } from '../workbench/queries'
import type { Bot, ChatMessage, Conversation } from '../workbench/queries'
import styles from './quick.module.css'

export function chatFor(bot: Bot, rows: Conversation[], owner: string, project?: string) {
  return rows.find(c => !c.archived_at && c.kind === (project ? 'project' : 'direct')
    && c.bot_ids.length === 1 && c.bot_ids[0] === bot.id && c.scope_id === (project || 'user:' + owner))
}

function readable(message: ChatMessage) {
  return message.content.flatMap(part => {
    if (part.type === 'text' && typeof part.text === 'string') return [part.text]
    if (typeof part.question === 'string') return [part.question]
    if (typeof part.prompt === 'string') return [part.prompt]
    return []
  }).join('\n')
}

export function QuickChat({ bot, project, draft, image }: { bot: Bot; project?: string; draft?: string; image?: File }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const { watchChat } = useWorkbench()
  const query = useQueryClient()
  const chats = useQuery(conversationList(user))
  const [selected, select] = useState<string>()
  const chat = selected ?? chatFor(bot, chats.data ?? [], user, project)?.id
  const feed = useInfiniteQuery({ ...messagesQuery(user, chat ?? ''), enabled: !!chat, refetchInterval: 8000 })
  const messages = feed.data?.pages[0]?.slice(-10) ?? []
  const last = messages.at(-1)?.id
  const viewport = useRef<HTMLDivElement>(null)
  const attempt = useRef<{ text: string; key: string; id: string; attach: boolean } | undefined>(undefined)
  const [text, edit] = useState(draft ?? '')
  const [preview, setPreview] = useState<string>()
  const [attach, toggle] = useState(!!image)
  const upload = useRef<string | undefined>(undefined)
  const sending = useRef<AbortController | undefined>(undefined)
  useEffect(() => {
    if (!image) return
    const url = URL.createObjectURL(image)
    setPreview(url)
    return () => { URL.revokeObjectURL(url); sending.current?.abort() }
  }, [image])
  const send = useAction()
  useEffect(() => { if (chat) return watchChat(chat) }, [chat, watchChat])
  useEffect(() => {
    if (viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight
  }, [last])

  function submit(event: FormEvent) {
    event.preventDefault()
    const content = text.trim()
    if (!content || !chats.data || chats.isError || feed.isError) return
    void send.action(async () => {
      if (attach && image && !upload.current) {
        const controller = new AbortController()
        sending.current = controller
        const item = await uploadFile(image, project ?? 'user:' + user, null, null, controller.signal, () => {})
        controller.signal.throwIfAborted()
        upload.current = item.id
      }
      // Create only on explicit send. A failed send must reuse this conversation and message key.
      const id = chat ?? responseData(await api.POST('/v1/conversations', {
        body: { kind: project ? 'project' : 'direct', scope_id: project || null, bot_ids: [bot.id], title: null },
      })).id
      select(id)
      if (!chat) void query.invalidateQueries({ queryKey: conversationList(user).queryKey })
      if (attempt.current?.text !== content || attempt.current.id !== id || attempt.current.attach !== attach) {
        attempt.current = { text: content, key: uuidv7(), id, attach }
      }
      responseData(await api.POST('/v1/conversations/{conversation_id}/messages', {
        params: { path: { conversation_id: id } }, headers: { 'Idempotency-Key': attempt.current.key },
        body: { content: [{ type: 'text', text: content }, ...(attach && upload.current
          ? [{ type: 'attachment', library_item_id: upload.current }] : [])], new_topic: false },
      }))
      attempt.current = undefined
      edit('')
      toggle(false)
      void query.invalidateQueries({ queryKey: messageKey(user, id) })
      void query.invalidateQueries({ queryKey: conversationList(user).queryKey })
    })
  }

  return <div className={styles.stack}>
    <div className={styles.subhead}><MessageCircle size={15} /><strong>{bot.name}</strong>
      <span>{project ? t('m2.project') : zh ? '单独对话' : 'Direct chat'}</span></div>
    <QueryStatus {...chats} />
    {chat && <QueryStatus {...feed} />}
    <div ref={viewport} className={styles.messages} role="log">
      {messages.map(m => <p key={m.id} data-own={m.author_kind === 'user' || undefined}>
        {readable(m) || (zh ? '这条消息包含附件或交互内容。' : 'This message contains an attachment or interaction.')}
      </p>)}
      {!messages.length && !chats.isPending && !chats.isError && (!chat || feed.isSuccess) &&
        <span className={styles.muted}>{zh ? '发一条消息开始对话。' : 'Send a message to get started.'}</span>}
    </div>
    {attach && preview && <div className={styles.stack}>
      <img src={preview} style={{ maxWidth: '100%', maxHeight: 140 }} alt={zh ? '选区预览' : 'Selection preview'} />
      <small>{project ? zh ? '发送时会保存到当前项目资料库，项目成员可见。' : 'Sending saves this to the shared project library.'
        : zh ? '发送时会保存到个人资料库。' : 'Sending saves this to your private library.'}</small>
      <button className={styles.text} disabled={send.busy} onClick={() => toggle(false)}>{zh ? '移除截图' : 'Remove capture'}</button>
    </div>}
    <ActionError error={send.error} />
    <form className={styles.compose} onSubmit={submit}>
      <textarea aria-label={zh ? '消息' : 'Message'} rows={2} maxLength={100000} value={text} disabled={send.busy}
        placeholder={(zh ? '发给 ' : 'Message ') + bot.name} onChange={e => edit(e.target.value)} />
      <button disabled={!text.trim() || !chats.isSuccess || (!!chat && !feed.isSuccess) || send.busy}
        aria-label={zh ? '发送' : 'Send'}><ArrowUp size={17} /></button>
    </form>
  </div>
}

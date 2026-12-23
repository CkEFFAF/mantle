import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Archive, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { conversationList } from '../workbench/queries'
import styles from './archive.module.css'

function History() {
  const user = useViewer().profile.user_id
  const { i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [input, update] = useState('')
  const [text, settle] = useState('')
  const q = input.trim()
  useEffect(() => {
    const timer = setTimeout(() => settle(q), 240)
    return () => clearTimeout(timer)
  }, [q])
  const archive = useQuery({
    queryKey: [...conversationList(user).queryKey, 'archived'],
    gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/conversations', {
      signal, params: { query: { archived: true, limit: 200 } },
    })),
  })
  const results = useQuery({
    queryKey: ['archive-search', user, text], gcTime: 0, enabled: !!text && text === q,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/search', {
      signal, params: { query: { q: text, kinds: ['message'], limit: 50 } },
    })),
  })
  const rows = archive.data?.filter(chat => chat.archived_at && (!q || chat.title?.toLowerCase().includes(q.toLowerCase())))
  const title = zh ? '搜索归档标题和全部消息正文' : 'Search archive titles and all message text'
  return <>
    <input type="search" value={input} aria-label={title} placeholder={title} maxLength={500} onChange={e => update(e.target.value)} />
    <div className={styles.results}>
      {q && <>
        <h3>{zh ? '所有对话中的消息' : 'Messages in all conversations'}</h3>
        {q === text && <QueryStatus {...results} />}
        {q === text && results.data?.items.map(hit => hit.conversation_id &&
          <Dialog.Close asChild key={hit.id}><Link to="/c/$conversationId" params={{ conversationId: hit.conversation_id }} search={{ focus: hit.id }}>
            {hit.snippet || hit.title}
          </Link></Dialog.Close>)}
        {q === text && results.data?.items.length === 0 && <p>{zh ? '没有匹配的消息' : 'No matching messages'}</p>}
      </>}
      <h3>{zh ? '最近归档的会话' : 'Recently archived conversations'}</h3>
      <QueryStatus {...archive} />
      {rows?.map(chat => <Dialog.Close asChild key={chat.id}>
        <Link to="/c/$conversationId" params={{ conversationId: chat.id }} search={{}}>
          {chat.title || (zh ? '未命名对话' : 'Untitled conversation')}
          <time>{new Date(chat.created_at).toLocaleDateString(i18n.language)}</time>
        </Link>
      </Dialog.Close>)}
      {rows?.length === 0 && <p>{zh ? '没有匹配的归档会话' : 'No matching conversations'}</p>}
    </div>
  </>
}

export function ArchiveButton({ labelled = false }: { labelled?: boolean }) {
  const { i18n, t } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const title = zh ? '历史对话' : 'Conversation history'
  return <Dialog.Root>
    <Dialog.Trigger aria-label={title} title={title} className={styles.trigger}><Archive size={16}/>{labelled && title}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className={styles.mask} />
      <Dialog.Content className={styles.history}>
        <header><Dialog.Title>{title}</Dialog.Title><Dialog.Close aria-label={t('commands.close')}><X size={16} /></Dialog.Close></header>
        <Dialog.Description>{zh ? '列出最近 200 个归档会话。输入关键词可检索更早的消息。' : 'The latest 200 archived chats are listed. Search all messages to find older chats.'}</Dialog.Description>
        <History />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link2, Paperclip, Reply } from 'lucide-react'
import { memo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import Markdown from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, formatTime } from '../../ui/workspace'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { ApprovalReply } from '../inbox/reply'
import { BotAvatar } from '../workbench/layout'
import { m2Key, messageKey } from '../workbench/queries'
import type { Bot, ChatMessage } from '../workbench/queries'
import styles from './conversation.module.css'

type Block = ChatMessage['content'][number]
const textValue = (value: unknown) => typeof value === 'string' ? value : ''

export function MessageMarkdown({ text }: { text: string }) {
  return <div className={styles.markdown}>
    <Markdown skipHtml
      allowedElements={['a', 'blockquote', 'br', 'code', 'del', 'em', 'h1', 'h2', 'h3', 'h4', 'hr', 'li',
        'ol', 'p', 'pre', 'span', 'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul']}
      remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}
      components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> }}>
      {text}
    </Markdown>
  </div>
}

export function messageExcerpt(message: ChatMessage) {
  if (message.status === 'redacted') return ''
  return message.content.map((block) => textValue(block.text) || textValue(block.prompt) || textValue(block.display))
    .join(' ').trim().slice(0, 130)
}

function Reference({ block }: { block: Block }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const [open, setOpen] = useState(false)
  const refId = textValue(block.ref_id)
  const ref = useQuery({
    queryKey: [...m2Key(profile.user_id), 'ref', refId],
    enabled: open && Boolean(refId),
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/refs/{ref_id}', {
      signal, params: { path: { ref_id: refId } },
    })),
  })
  return <details className={styles.blockDetails} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary><Link2 size={14} />{textValue(block.display) || t('m2.chat.reference')}</summary>
    {open && <QueryStatus {...ref} />}
    {ref.data && <div>
      {textValue(ref.data.snapshot.title) && <strong>{textValue(ref.data.snapshot.title)}</strong>}
      <p>{textValue(ref.data.snapshot.text) || textValue(ref.data.snapshot.excerpt) || ref.data.target}</p>
    </div>}
  </details>
}

export function Choice({ message, block, archived, onAnswered }: {
  message: ChatMessage; block: Block; archived: boolean; onAnswered?: () => void
}) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const state = useAction()
  const query = useQueryClient()
  const verify = useStepUp()
  const choices = Array.isArray(block.options) ? block.options.flatMap((option) =>
    typeof option === 'object' && option !== null && !Array.isArray(option)
      && typeof option.id === 'string' && typeof option.label === 'string'
      ? [{ id: option.id, label: option.label }] : []) : []
  const answered = textValue(block.answered)
  const approval = message.author_kind === 'bot' && choices.some((o) => o.id === 'once')
    && choices.some((o) => o.id === 'deny') && textValue(block.question_id)
  const memoryQuestion = block.memory_question === 'open' || block.memory_question === 'closed'
  const closed = block.memory_question === 'closed' && !answered
  const memoryLabels: Record<string, string> = {
    use_new: t('m2.chat.memoryUseNew'), keep_old: t('m2.chat.memoryKeepOld'), keep_both: t('m2.chat.memoryKeepBoth'),
  }
  async function select(option: string) {
    try {
      await verify(async (headers) => requireOk(await api.POST('/v1/messages/{message_id}/choose', {
        params: { path: { message_id: message.id } }, headers, body: { option_id: option },
      })), option === 'always')
      onAnswered?.()
    } finally {
      await query.invalidateQueries({ queryKey: messageKey(profile.user_id, message.conversation_id) })
    }
  }
  return <div className={styles.choice}>
    {memoryQuestion
      ? <p>{t(closed ? 'm2.chat.memoryQuestionClosed' : 'm2.chat.memoryQuestion')}</p>
      : textValue(block.prompt) && <p>{textValue(block.prompt)}</p>}
    {block.memory_question === 'open' && <dl className={styles.memoryChange}>
      <dt>{t('m2.chat.memoryExisting')}</dt>
      <dd>{textValue(block.existing_text)}</dd>
      <dt>{t('m2.chat.memoryProposed')}</dt>
      <dd>{textValue(block.proposed_text) || t('m2.chat.memoryExpire')}</dd>
    </dl>}
    {choices.map((option) => <button type="button" key={option.id} disabled={state.busy || Boolean(answered) || archived || closed}
      data-selected={answered === option.id || undefined} onClick={() => { void state.action(() => select(option.id)) }}>
      {(memoryQuestion ? memoryLabels[option.id] : undefined) ?? option.label}{answered === option.id && <small>{t('m2.selected')}</small>}
    </button>)}
    {approval && !answered && !archived && !closed &&
      <ApprovalReply key={approval} ids={[approval]} disabled={state.busy}
        card={{ message: message.id, conversation: message.conversation_id }} decided={() => onAnswered?.()} />}
    <ActionError error={state.error} />
  </div>
}

function ContentBlock({ block, message, archived }: { block: Block; message: ChatMessage; archived: boolean }) {
  const { t } = useTranslation()
  switch (block.type) {
    case 'text':
      return <MessageMarkdown text={textValue(block.text)} />
    case 'code': {
      const code = textValue(block.text)
      const language = /^[a-z0-9+#._-]+$/i.test(textValue(block.language)) ? textValue(block.language) : ''
      const longest = Math.max(2, ...Array.from(code.matchAll(/`+/g), (match) => match[0].length))
      const fence = '`'.repeat(longest + 1)
      return <MessageMarkdown text={`${fence}${language}\n${code}\n${fence}`} />
    }
    case 'choice': return <Choice message={message} block={block} archived={archived} />
    case 'ref': return <Reference block={block} />
    case 'attachment': return <p className={styles.blockDetails}>
      <Paperclip size={14} />{t('m2.chat.attachment')} <code>{textValue(block.library_item_id)}</code>
    </p>
    case 'tool_call':
    case 'tool_result':
      return <details className={styles.blockDetails}>
        <summary>{t(block.type === 'tool_call' ? 'm2.chat.toolCall' : 'm2.chat.toolResult')} {textValue(block.tool)}</summary>
        <pre>{textValue(block.args) || textValue(block.summary)}</pre>
      </details>
    case 'notice': return <p className={styles.notice} data-level={textValue(block.level)}>{textValue(block.text)}</p>
    default: return null
  }
}

export const MessageItem = memo(function MessageItem({ message, bot, parent, archived, onReply }: {
  message: ChatMessage
  bot?: Bot
  parent?: ChatMessage
  archived: boolean
  onReply: (message: ChatMessage) => void
}) {
  const { t, i18n } = useTranslation()
  const mine = message.author_kind === 'user'
  return <article className={styles.message} data-mine={mine || undefined} data-message-id={message.id}>
    {!mine && <BotAvatar bot={bot} />}
    <div className={styles.messageStack}>
      <div className={styles.messageMeta}>
        <strong>{mine ? t('m2.chat.mine') : bot?.name ?? t('m2.chat.assistant')}</strong>
        <time dateTime={message.created_at}>{formatTime(message.created_at, i18n.language)}</time>
        {message.trust === 'untrusted' && <span>{t('m2.chat.untrusted')}</span>}
      </div>
      <div className={styles.bubble}>
        {message.reply_to && message.status !== 'redacted' && <blockquote className={styles.parent}>
          {parent && parent.status !== 'redacted' ? messageExcerpt(parent) || t('m2.chat.referenced') : t('m2.chat.referenced')}
        </blockquote>}
        {message.status === 'redacted' ? <em>{t('m2.chat.redacted')}</em> : message.content.map((block, index) =>
          <ContentBlock key={`${String(block.type)}:${index}`} block={block} message={message} archived={archived} />)}
        {message.status === 'streaming' && <small className={styles.streaming}>{t('m2.chat.thinking')}</small>}
        {message.status === 'failed' && <small className={styles.streaming}>{t('m2.chat.failed')}</small>}
      </div>
      {!archived && message.status === 'complete' && <button type="button" className={styles.reply}
        onClick={() => onReply(message)} aria-label={`${t('m2.chat.replyTo')} · ${messageExcerpt(message)}`}>
        <Reply size={13} />{t('m2.chat.quote')}
      </button>}
    </div>
  </article>
})

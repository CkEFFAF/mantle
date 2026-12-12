import Markdown from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'
import ui from './viewer.module.css'

export function Markup({ text }: { text: string }) {
  return <article className={ui.markup}>
    <Markdown skipHtml
      allowedElements={['blockquote', 'br', 'code', 'del', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr',
        'li', 'ol', 'p', 'pre', 'span', 'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul']}
      unwrapDisallowed remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}>
      {text}
    </Markdown>
  </article>
}

export function Code({ text, language }: { text: string; language?: string }) {
  if (!language || !/^[a-z0-9]+$/i.test(language)) return <pre className={ui.plain}>{text}</pre>
  // A longer fence keeps file contents inside the code block, including Markdown syntax.
  const fence = '~'.repeat(Math.max(3, ...(text.match(/~{3,}/g) ?? []).map((run) => run.length + 1)))
  return <div className={ui.code}>
    <Markdown skipHtml rehypePlugins={[rehypeHighlight]}>{fence + language + '\n' + text + '\n' + fence}</Markdown>
  </div>
}

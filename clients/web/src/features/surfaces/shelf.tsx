import { use, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowRight, Plus, Search, X } from 'lucide-react'
import { QueryStatus } from '../../ui/workspace'
import { Study } from '../learning/panels'
import { readLesson } from '../learning/lesson'
import { useItems } from './items'
import s from './studio.module.css'

export function Shelf({ library }: { library: () => void }) {
  const study = use(Study)
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const [filter, search] = useState('')
  const [category, choose] = useState(0)
  const [guide, show] = useState(true)
  const items = useItems('org.mantle.learning.course')
  if (!study) return null
  const { catalog, send, browse } = study
  const now = new Date()
  const categories = zh ? ['全部','面试','科研入门','兴趣','生成中'] : ['All','Interview','Research','Interests','Generating']
  const cards = [...items.rows.map(row => {
    const lesson = readLesson(row.body.lesson)
    return { name: String(row.body.title), id: row.id, kind: lesson ? Number(row.body.category) || 3 : 4, date: new Date(row.created_at),
      description: lesson?.chapters[0]?.text || (zh ? '打开生成工坊查看回复并校对课程。' : 'Open studio to review the reply.'),
      count: lesson?.quiz.length ?? 0, done: Number(row.body.score) || 0, note: lesson ? lesson.chapters.length + (zh ? ' 章 · 小测 ' : ' chapters · ') : '',
      open: () => browse(lesson ? 'documents' : 'tasks', row.id) }
  }), ...(catalog?.items ?? []).map(course => ({
    name: course.name, id: course.id, kind: course.id === 'mysql' ? 1 : course.personal ? 3 : 2, date: undefined,
    description: course.id === 'mysql' ? zh ? '从磁盘读写出发，串讲 B+ 树、回表、MVCC、redo/binlog 两阶段提交和间隙锁。' : 'Connect B+ trees, MVCC, logging and locks.'
      : course.id === 'transformer' ? zh ? '从词向量出发，理解位置编码、多头注意力、残差连接与前馈网络。' : 'Embeddings, positional encoding, attention and feed-forward layers.'
        : zh ? '从你的材料出发，阅读章节、挂接知识点并安排复习。' : 'Read, map and review your own material.',
    done: course.linked, count: course.total, note: course.edges + (zh ? ' 条联系 · 已读 ' : ' links · '),
    open: () => send('topic', course.id, 'lib'),
  })).sort((a,b) => a.kind - b.kind)]
  const filtered = cards.filter(c => (!category || c.kind === category) && c.name.toLowerCase().includes(filter.trim().toLowerCase()))
  return <div className={s.sheet + ' ' + s.collection}>
    <header>
      <div><strong>{zh ? '学习收纳' : 'Study shelf'}</strong>
        <p>{zh ? '想学什么，交给 Bot 整理成你自己的教材。读、听、练，把知识点接进知识网。' : 'Build a course with your tutor. Read, listen, practise and connect concepts.'}</p>
      </div>
      <button className={s.mainAction} onClick={() => browse('tasks','new')}><Plus size={16}/>{zh ? '学一个新东西' : 'New course'}</button>
    </header>
    {guide && <section className={s.guide}>
      <button onClick={study.import}><b>{zh ? '① 说想学什么，给资料' : '① Add your material'}</b>
        <small>{zh ? '对话、文字、文件、资料库都行' : 'Chat, text, files or library'}</small></button>
      <ArrowRight size={16}/>
      <button onClick={() => browse('tasks')}><b>{zh ? '② Bot 生成教材' : '② Build a course'}</b>
        <small>{zh ? '整理、写作、出题，等你校对确认' : 'Review chapters and questions'}</small></button>
      <ArrowRight size={16}/>
      <button onClick={() => browse('documents')}><b>{zh ? '③ 读、听、练' : '③ Practise'}</b>
        <small>{zh ? '目录＋正文、动图讲解＋小测，复习进度随账号同步' : 'Read and check your progress'}</small></button>
      <button aria-label={zh ? '关闭引导' : 'Dismiss guide'} onClick={() => show(false)}><X size={14}/></button>
    </section>}
    <div className={s.filters}>
      <div>{categories.map((label,i) => <button key={label} aria-pressed={category === i} onClick={() => choose(i)}>{label}
        {i === 4 && <small>{cards.filter(c => c.kind === i).length}</small>}</button>)}</div>
      <label><Search size={13}/><input type="search" placeholder={zh ? '搜索' : 'Search'} value={filter} onChange={e => search(e.target.value)}/></label>
    </div>
    <QueryStatus {...items.query} />
    <div className={s.timeline}>
      <div>{now.getFullYear()} · {now.getMonth()+1} {zh ? '月' : ''}</div>
      {filtered.map(c => <button key={c.id} onClick={c.open}>
        <time>{c.date ? (c.date.getMonth()+1) + '-' + c.date.getDate() : zh ? '在读' : 'Read'}</time>
        <span className={s.cover} aria-hidden="true">
          <small>MANTLE · {zh ? '学习' : 'STUDY'}</small>
          <b>{c.name}</b>
          <svg width="94" height="68" viewBox="0 0 94 68" fill="none" stroke="currentColor" strokeWidth="1.3">
            {c.kind === 1 ? <path d="M34 4h26v10H34zM47 14v9L17 42h-10v10h20V42H17M47 23l30 19h10v10H67V42h10M47 23v19H37v10h20V42H47"/> : <>
              <path d="m10 21 32-12 38 22-21 23H24L10 21l49 33M42 9l17 45M24 54l56-23"/>
              {[[10,21],[42,9],[80,31],[59,54],[24,54]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="4" fill="var(--cover)"/>)}</>}
          </svg>
          <i/>
        </span>
        <div>
          <small>{categories[c.kind]} · {c.kind === 4 ? '' : c.done === c.count ? zh ? '已完成' : 'Complete' : zh ? '学习中' : 'Reading'}</small>
          <strong>{c.name}</strong>
          <p>{c.description}</p>
          {!!c.count && <div>{c.note}{c.done}/{c.count} <progress value={c.done} max={c.count}/></div>}
          <footer><span>{zh ? '知识网' : 'Map'}</span><span>{zh ? '章节学习' : 'Chapters'}</span><span>{zh ? '复习' : 'Review'}</span></footer>
        </div>
      </button>)}
    </div>
    {!filtered.length && catalog && <p>{zh ? '没有匹配的学习空间' : 'No matching courses'}</p>}
    <div className={s.switcher}>
      <button onClick={library}>{t('library.title')}</button>
      <button onClick={study.import}>{zh ? '导入' : 'Import'}</button>
      <button onClick={() => send('new', undefined, 'graph')}>{zh ? '新建学习空间' : 'Create space'}</button>
      <button onClick={() => browse('experiments')}>{zh ? '图形库' : 'Visuals'}</button>
      {items.query.hasNextPage && <button onClick={() => void items.query.fetchNextPage()}>{zh ? '更多' : 'More'}</button>}
    </div>
  </div>
}

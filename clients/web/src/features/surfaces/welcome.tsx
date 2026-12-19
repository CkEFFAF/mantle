import { hashKey, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { ArrowRight, BookOpen, CalendarDays, Check, CheckSquare, ChevronRight, FileText, FlaskConical, FolderOpen,
  GraduationCap, Images, Network, Layers, ListChecks, Microscope, PanelsTopLeft, Plus } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { Brand } from '../../ui/brand'
import { Appearance } from '../../ui/theme'
import { useAction } from '../../ui/use-action'
import { ActionError } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { layoutsQuery, saveLayout } from '../layouts/data'
import type { Saved } from '../layouts/data'
import { choices, finishWelcome, starterLayout, starterName } from './choices'
import type { Choice } from './choices'
import { rememberLive } from './preference'
import { ProfileButton } from './tools'
import styles from './welcome.module.css'

export const words = {
  zh: {
    title: '从哪种工作面开始？', note: '选择常用的布局，之后可以自由拖动、增减面板。',
    research: ['科研', '对照论文、实验记录和运行队列，与项目 Bot 讨论'],
    daily: ['个人日常', '查看日历与收件箱，跟进目标、待办和例程'],
    learning: ['学习', '从学习收纳进入章节、图解和知识网'],
    books: '知识库', visuals: '图形库', graph: '知识网',
    focus: ['自由布局', '从单个总览面板开始，按需添加工具'],
    setup: '工作面初始化', save: '保存并进入', skip: '暂时跳过', back: '返回工作面',
    preview: '布局预览', loading: '正在保存…', example: '体验示例', explain: '设为默认布局，保留其他已保存布局。',
    noteTitle: '群聊', tasks: '日历', data: '论文阅读', lab: '实验看板', overview: '总览', rows: '日程',
    choose: '选择布局', more: '添加面板', mobile: '手机上逐个切换面板，电脑上可分屏查看。',
  },
  en: {
    title: 'Choose your first workspace', note: 'Start with a layout. Move, add or close panels at any time.',
    research: ['Research', 'Read papers alongside experiments and project chat.'],
    daily: ['Personal', 'Check your calendar, inbox, goals and routines.'],
    learning: ['Learning', 'Read and explore diagrams alongside a knowledge map.'],
    books: 'Reading', visuals: 'Visuals', graph: 'Knowledge map',
    focus: ['Custom', 'Start with an overview, then add your own panels.'],
    setup: 'Workspace setup', save: 'Save and open', skip: 'Skip for now', back: 'Back to workspace',
    preview: 'Layout preview', loading: 'Saving…', example: 'Explore examples', explain: 'Set as default and keep other saved layouts.',
    noteTitle: 'Group chat', tasks: 'Week', data: 'Papers', lab: 'Experiments', overview: 'Overview', rows: 'Agenda',
    choose: 'Choose a layout', more: 'Add panel', mobile: 'Switch panels on your phone and view them side by side on desktop.',
  },
}

export const icons = { research: Microscope, daily: ListChecks, learning: GraduationCap, focus: PanelsTopLeft }
type Text = typeof words.zh

export function Preview({ value, copy }: { value: Choice; copy: Text }) {
  return <div className={styles.preview} role="img" aria-label={copy.preview + ' · ' + copy[value][1]}>
    <div className={styles.frame} aria-hidden="true" key={value}>
      <div className={styles.miniRail}><Brand compact /><PanelsTopLeft /><BookOpen /><Layers /></div>
      <div className={styles.miniBar}>{copy[value][0]}<i /><Plus size={13} /></div>
      <div className={styles.screen} data-layout={value}>
        {value === 'research' && <>
          <div className={styles.books}>
            <b><FolderOpen />{copy.data}</b>
            {[0, 1, 2, 3].map(n => <div className={styles.paper} key={n}><FileText /><i /><i /></div>)}
          </div>
          <div className={styles.chart}>
            <b><FlaskConical />{copy.lab}</b>
            <svg viewBox="0 0 160 60" fill="none" preserveAspectRatio="none">
              <path d="M0 15H160 M0 32H160 M0 49H160" stroke="currentColor" opacity=".12" />
              <path d="M0 51L14 46L25 41L40 42L55 32L73 31L89 19L103 23L112 15L129 16L142 9L159 6" stroke="currentColor" strokeWidth="2.4" />
              <path d="M0 55L19 49L31 50L42 43L61 40L75 32L91 35L107 31L128 26L140 27L159 20" stroke="#25a489" strokeWidth="1.6" />
            </svg>
          </div>
        </>}
        {value === 'daily' && <>
          <div className={styles.week}><b><CalendarDays />{copy.tasks}</b>
            <div>{[2, 0, 3, 1, 4, 2, 0].map((row, index) => <i key={index} style={{ gridRow: row + 1, gridColumn: index + 1 }} />)}</div>
          </div>
          <div className={styles.tasks}><b><ListChecks />{copy.rows}</b>
            {[0, 1, 2].map(n => <div key={n}><CheckSquare /><i /></div>)}</div>
        </>}
        {value === 'learning' && <>
          <div className={styles.books}>
            <b><BookOpen />{copy.books}<Images />{copy.visuals}</b>
            {[0, 1, 2, 3].map(n => <div className={styles.paper} key={n}><BookOpen /><i /><i /></div>)}
          </div>
          <div className={styles.graph}>
            <b><Network />{copy.graph}</b>
            <svg viewBox="0 0 152 180" fill="none" stroke="currentColor">
              <path d="M26 28 85 54 113 19M85 54 50 100 26 28M50 100 120 116 85 54M50 100 76 156 120 116" opacity=".5" />
              {[[26,28],[85,54],[113,19],[50,100],[120,116],[76,156]].map(([x, y], i) =>
                <circle key={i} cx={x} cy={y} r={i === 3 ? 9 : 6} fill={i === 3 ? 'currentColor' : 'var(--surface)'} />)}
            </svg>
          </div>
        </>}
        {(value === 'daily' || value === 'research') && <div className={styles.note}>
          <b><FileText />{copy.noteTitle}</b>
          <i /><i /><i /><i />
        </div>}
        {value === 'focus' && <div className={styles.focus}><b><PanelsTopLeft />{copy.overview}</b>
          <span><Plus size={18} />{copy.more}</span></div>}
      </div>
    </div>
  </div>
}

export function Welcome({ saved, returning }: { saved: Saved[]; returning: boolean }) {
  const { i18n } = useTranslation()
  const copy = i18n.language.startsWith('zh') ? words.zh : words.en
  const { profile } = useViewer()
  const user = profile.user_id
  const navigate = useNavigate()
  const client = useQueryClient()
  const [choice, select] = useState<Choice>(() => {
    const active = saved.find(row => row.is_default)
    return choices.find(key => hashKey([active?.tree]) === hashKey([starterLayout(key)])) ?? 'research'
  })
  const attempt = useRef<{ payload: string; id: string } | null>(null)
  const save = useAction()
  function enter(layout?: string) {
    finishWelcome(user)
    rememberLive(user)
    return navigate({ to: '/workspace', search: { view: 'live', space: !layout || choice === 'focus' ? 'home' : choice, layout }, replace: true })
  }
  function commit() {
    void save.action(async () => {
      const tree = starterLayout(choice)
      const match = saved.find(row => hashKey([row.tree]) === hashKey([tree]))
      const draft = { tree, name: match?.name ?? starterName(copy[choice][0] ?? choice, saved), is_default: true }
      const payload = JSON.stringify([draft, match?.id, match?.version])
      if (attempt.current?.payload !== payload) attempt.current = { payload, id: uuidv7() }
      const result = match?.is_default ? match : await saveLayout(draft, attempt.current.id, match)
      await client.invalidateQueries({ queryKey: layoutsQuery(user).queryKey })
      await enter(result.id)
    })
  }
  return <div className={styles.page} data-welcome="">
    <header className={styles.header}><Brand /><span /><Appearance /><ProfileButton welcome /></header>
    <section className={styles.stage} aria-labelledby="welcome-title">
      <h1 id="welcome-title">{copy.title}</h1>
      <p>{copy.note}</p>
      <div className={styles.body}>
        <fieldset className={styles.list} aria-label={copy.choose} disabled={save.busy}>
          {choices.map(key => {
            const Icon = icons[key]
            return <label key={key} data-kind={key} className={styles.option}>
              <input type="radio" name="layout" value={key} checked={choice === key}
                onChange={() => { select(key); save.setError(null) }} />
              <span className={styles.badge}><Icon size={21} /></span>
              <span><strong>{copy[key][0]}</strong><small>{copy[key][1]}</small></span>
              <span className={styles.check}>{choice === key && <Check size={14} strokeWidth={3} />}</span>
            </label>
          })}
        </fieldset>
        <Preview value={choice} copy={copy} />
      </div>
      <p className={styles.explain}>{copy.explain}<span> {copy.mobile}</span></p>
      <ActionError error={save.error} />
      <footer className={styles.actions}>
        {import.meta.env.DEV && <Link to="/workspace" search={{ view: 'example' }}><BookOpen size={16} />{copy.example}<ChevronRight size={14} /></Link>}
        <button disabled={save.busy} onClick={() => void enter()}>{returning ? copy.back : copy.skip}</button>
        <button className={styles.primary} disabled={save.busy} onClick={commit}>
          {save.busy ? copy.loading : copy.save}<ArrowRight size={16} />
        </button>
      </footer>
    </section>
  </div>
}

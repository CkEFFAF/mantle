import { useQuery } from '@tanstack/react-query'
import { workspaceFeatures } from '../auth/features'
import { questionsQuery } from '../memory/data'
import { Review } from '../memory/review'
import { useStudyAction } from './shortcuts'
import { Bell, BellOff, Check, ChevronDown, ChevronLeft, ChevronRight, EyeOff, FlaskConical, House, ListChecks,
  MessageCircle, Maximize2, Minimize2, Pause, Play, Plus, RefreshCw, Search, Settings2, SlidersHorizontal, Timer, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import { useViewer } from '../auth/viewer'
import { BotForm, CreateBotForm } from '../bots/pages'
import type { Experiment } from '../experiments/queries'
import { TaskComposer } from '../tasks/create'
import { TaskCard } from '../tasks/page'
import forms from '../tasks/tasks.module.css'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { conversationList } from '../workbench/queries'
import type { Bot, Task } from '../workbench/queries'
import { Ask, Note, Shortcuts } from './quick-actions'
import { Pending, Notices } from './quick-feed'
import { Capture } from './capture'
import type { Destination, Shortcut } from './state'
import { Cameo, characters } from './animal'
import { chatFor, QuickChat } from './quick-chat'
import { ExperimentDetail, ExperimentSetup } from './quick-experiment'
import type { Notice } from './updates'
import styles from './quick.module.css'

type Result<T> = {
  data?: T; error: unknown; isError: boolean; isPending: boolean; isFetching: boolean
  refetch: () => Promise<{ data?: T }>
}
type PanelProps = {
  title: string; id: string; dismiss: () => void; reset: () => void; target?: string; scope: string
  tasks: Result<Task[]>; bots: Result<Bot[]>; labs: Result<{ pages: { items: Experiment[] }[] }>
  duration: string; finished: boolean; notice?: Notice; enabled: boolean; pending?: number; unread?: number
}
type Screen =
  | { name: 'home' | 'tasks' | 'experiments' | 'connect' | 'preferences' | 'timer' | 'search' | 'createBot' }
  | { name: 'bot' | 'edit' | 'experiment' | 'task'; id: string }
  | { name: 'chat'; id: string; private?: boolean; text?: string; image?: File }
  | { name: 'note' | 'approvals' | 'inspect' | 'memoryReview' }
  | { name: 'ask' | 'agent'; text?: string; image?: File }
  | { name: 'createTask'; bot?: string }

function shortcutScreen(key?: Destination): Screen | undefined {
  switch (key) {
    case 'ask': case 'agent': case 'approvals': case 'inspect': case 'note': return { name: key }
    case 'task': return { name: 'createTask' }
    case 'bot': return { name: 'createBot' }
  }
}

const active = (task: Task) => ['queued', 'running', 'waiting'].includes(task.status)
const openTask = (task: Task) => active(task) || task.status === 'paused'

export function QuickPanel({ id, title, dismiss, reset, target, scope, tasks, labs, bots, duration, finished, notice, pending, unread, enabled }: PanelProps) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const { companion, connection, openTool } = useWorkbench()
  const { prefs, update } = companion
  const study = useStudyAction()
  const memory = useQuery(workspaceFeatures).data?.memory
  const queue = useQuery({ ...questionsQuery(user), enabled: !!memory, retry: false })
  const questions = memory && queue.isFetchedAfterMount && queue.isSuccess ? queue.data : []
  const total = (pending ?? 0) + questions.length
  const destination = companion.target?.destination
  const [wide, resize] = useState(false)
  const [tab, switchTab] = useState<'now' | 'notifications' | 'shortcuts'>(() =>
    destination === 'notifications' || destination === 'shortcuts' ? destination : 'now')
  const [stack, navigate] = useState<Screen[]>(() => {
    const draft = companion.target?.draft
    if (target && draft) return [{ name: 'home' }, { name: 'chat', id: target, text: draft, private: true }]
    const first = target ? { name: 'bot' as const, id: target } : shortcutScreen(destination)
    return first ? [{ name: 'home' }, first] : [{ name: 'home' }]
  })
  const screen = stack.at(-1) ?? { name: 'home' as const }
  const home = screen.name === 'home'
  const [term, search] = useState('')
  const [filter, choose] = useState<'all' | 'active' | 'ended'>('all')
  const [minutes, setMinutes] = useState(String(prefs.focusMinutes ?? 25))
  const [feedback, tell] = useState('')
  const panel = useRef<HTMLElement>(null)
  const request = useRef(0)
  const chats = useQuery({ ...conversationList(user), staleTime: 15000, enabled: screen.name === 'bot' })
  const members = bots.data ?? []
  const project = scope.startsWith('user:' + user + '/') && scope.includes('/project:') ? scope : undefined
  const bot = 'id' in screen ? members.find(member => member.id === screen.id) : undefined
  const currentProject = bot?.projects.find(p => p === project)
  const chat = bot && chatFor(bot, chats.data ?? [], user, currentProject)
  const rows = tasks.data ?? []
  const experiments = labs.data?.pages.flatMap(p => p.items) ?? []
  const running = rows.filter(active)
  const trials = experiments.filter(item => item.status === 'running')
  const latestTask = rows.find(item => item.id === notice?.id && notice.kind === 'task')
    ?? running.find(item => item.status === 'waiting') ?? running[0] ?? rows[0]
  const latestLab = experiments.find(item => item.id === notice?.id && notice.kind === 'lab') ?? trials[0] ?? experiments[0]
  const selectedTask = screen.name === 'task' ? rows.find(row => row.id === screen.id) : undefined
  const selectedLab = screen.name === 'experiment' ? experiments.find(row => row.id === screen.id) : undefined
  const memberTasks = rows.filter(task => task.bot_id === bot?.id && openTask(task))
  const keyword = term.toLocaleLowerCase().trim()
  const matches = (value: string) => value.toLocaleLowerCase().includes(keyword)
  const taskRows = rows.filter(item => matches(item.title) && (screen.name === 'search' || filter === 'all' || openTask(item) === (filter === 'active')))
  const labRows = experiments.filter(item => matches(item.name + ' ' + item.project))
  const botRows = members.filter(b => matches(b.name + ' ' + b.role))
  const names = zh ? { mantle: '小章鱼', research: '猫头鹰', lab: '兔子', code: '狐狸', chat: '小猫' }
    : { mantle: 'Octopus', research: 'Owl', lab: 'Rabbit', code: 'Fox', chat: 'Kitten' }
  const labels = {
    memoryReview: zh ? '记忆待确认' : 'Review memories',
    note: zh ? '记一条' : 'New note', approvals: zh ? '待审批' : 'Approvals', inspect: zh ? '截图提问' : 'Capture',
    ask: zh ? '选择对话 Bot' : 'Pick a bot', agent: zh ? '交给代理' : 'Device agent',
    home: title, preferences: zh ? '助手设置' : 'Assistant settings', timer: zh ? '专注时长' : 'Focus length',
    tasks: zh ? '后台任务' : 'Background tasks', task: zh ? '任务详情' : 'Task details',
    createTask: zh ? '新建任务' : 'New task', experiments: t('experiments.title'),
    experiment: zh ? '实验详情' : 'Run details', connect: zh ? '接入实验' : 'Connect experiment',
    createBot: zh ? '创建 Bot' : 'Create bot', bot: bot?.name ?? 'Bot', edit: zh ? 'Bot 设置' : 'Bot settings',
    chat: zh ? '快捷对话' : 'Quick chat', search: t('commands.button'),
  }
  const quiet = prefs.quiet ? zh ? '开启气泡提醒' : 'Turn on bubbles' : zh ? '静音气泡' : 'Mute bubbles'
  const appearance = zh ? '选择助手形象' : 'Choose assistant'
  const restore = zh ? '回到默认位置' : 'Reset position'
  const backLabel = zh ? '返回上一级' : 'Go back'
  const focusMinutes = prefs.focusMinutes ?? 25
  const timerLabel = duration ? zh ? '结束专注' : 'Stop focus' : finished ? zh ? '知道了' : 'Done'
    : zh ? '专注 ' + focusMinutes + ' 分钟' : 'Focus ' + focusMinutes + ' min'
  const unavailable = zh ? '内容已更新，请返回列表重试。' : 'The list has changed. Go back and retry.'

  useLayoutEffect(() => {
    const node = panel.current
    if (!node) return
    node.scrollTop = 0
    if (!home) (node.querySelector<HTMLElement>('[data-search]') ?? node).focus({ preventScroll: true })
    return () => { request.current++ }
  }, [home, screen])

  function go(next: Screen, replace = false) {
    if (next.name === 'search' || next.name === 'tasks' || next.name === 'experiments') {
      search('')
      choose('all')
    }
    tell('')
    navigate(previous => [...(replace ? previous.slice(0, -1) : previous), next])
  }
  function back() {
    tell('')
    navigate(previous => previous.slice(0, -1))
  }
  async function checkRuns() {
    const token = ++request.current
    const result = await labs.refetch()
    if (token !== request.current) return
    if (result.data?.pages.some(page => page.items.length)) {
      if (stack.at(-2)?.name === 'experiments') back()
      else go({ name: 'experiments' }, true)
    }
    else tell(zh ? '暂未收到实验数据，请检查 SDK 配置。' : 'No runs received. Check the SDK configuration.')
  }
  function timer() {
    if (duration || finished) companion.stop()
    else companion.start()
  }
  function run(key: Shortcut) {
    if (key === 'notifications') switchTab('notifications')
    else if (key === 'focus') {
      if (!duration) companion.start()
      dismiss()
    } else if (key === 'import' || key === 'review') {
      dismiss()
      study.start(key)
    } else {
      const next = shortcutScreen(key)
      if (next) go(next)
    }
  }
  function suggest(id: string, text: string) {
    go({ name: 'chat', id, text, private: true })
  }
  function taskLine(item: Task) {
    return <button className={styles.line} key={item.id} onClick={() => go({ name: 'task', id: item.id })}>
      <ListChecks size={16} /><span>{item.title}</span>
      <small className={styles.status} data-status={item.status}>{t('m2.task.state.' + item.status)}</small>
      <ChevronRight size={14} />
    </button>
  }
  function labLine(item: Experiment) {
    return <button className={styles.line} key={item.id} onClick={() => go({ name: 'experiment', id: item.id })}>
      <FlaskConical size={16} /><span>{item.name}<small>{item.project}</small></span>
      <small className={styles.status} data-status={item.status}>{t('experiments.state.' + item.status)}</small>
      <ChevronRight size={14} />
    </button>
  }

  function content() {
    switch (screen.name) {
      case 'memoryReview': return <div className={styles.review}>
        <QueryStatus {...queue} />
        {questions.map(question => <Review key={question.id} user={user} question={question} disabled={queue.isFetching} />)}
        {queue.isSuccess && !questions.length && <p className={styles.muted}>{t('memory.noQuestions')}</p>}
      </div>
      case 'note': return <Note scope={project} done={() => { back(); tell(zh ? '笔记已保存' : 'Note saved') }} />
      case 'inspect': return <Capture choose={image => go({ name: 'ask', image })} />
      case 'approvals': return enabled && <Pending members={members} edit={suggest} />
      case 'agent':
      case 'ask': {
        const options = members.filter(item => (screen.name !== 'agent' || item.runtime?.kind === 'acp')
          && (!project || item.projects.includes(project)))
        return <div className={styles.stack}>
          <QueryStatus {...bots} />
          {options.map(item => <button className={styles.line} key={item.id}
            onClick={() => go({ name: 'chat', id: item.id, text: screen.text, image: screen.image })}>
            <BotAvatar bot={item} /><span>{item.name}</span><small>{item.role}</small><ChevronRight size={14} />
          </button>)}
          {!options.length && bots.data && (screen.name === 'agent'
            ? <button className={styles.secondary} onClick={() => { dismiss(); openTool({ view: 'agents' }) }}>
              {zh ? '连接设备上的代理' : 'Connect an agent'}</button>
            : <button className={styles.primary} onClick={() => go({ name: 'createBot' })}>{labels.createBot}</button>)}
        </div>
      }
      case 'home': return tab === 'notifications' ? <Notices members={members} dismiss={dismiss} />
        : tab === 'shortcuts' ? <Shortcuts enabled={enabled} run={run} /> : <>
        {enabled && !!pending && <Pending members={members} edit={suggest} more={() => go({ name: 'approvals' })} />}
        {!!questions.length && <button className={styles.queue} onClick={() => go({ name: 'memoryReview' })}>
          {labels.memoryReview} · {questions.length}{questions.length === 50 ? '+' : ''}<ChevronRight size={15} />
        </button>}
        <div className={styles.tiles}>
          <button onClick={() => go({ name: 'tasks' })}>
            <span><ListChecks size={17} />{t('m2.tasks')}<b>{running.length || <ChevronRight size={14} />}</b></span>
            <small>{tasks.isError ? t('m2.connection.offline') : tasks.isPending ? t('loading') :
              latestTask?.title || (zh ? '暂无任务' : 'No tasks')}</small>
          </button>
          <button onClick={() => go({ name: !labs.isError && labs.data && !experiments.length ? 'connect' : 'experiments' })}>
            <span><FlaskConical size={17} />{labels.experiments}<b>{trials.length || <ChevronRight size={14} />}</b></span>
            <small>{labs.isError ? t('m2.connection.offline') : labs.isPending ? t('loading') : latestLab?.name || labels.connect}</small>
          </button>
        </div>
        {running.length > 0 && <div className={styles.progress}>
          {running.slice(0, 2).map((task, index) => {
            const percent = task.progress?.percent
            return typeof percent === 'number' && <button key={task.id} aria-label={(zh ? '查看任务进度 ' : 'Task progress ') + (index + 1)} onClick={() => go({ name: 'task', id: task.id })}>
              <span>{task.title}</span>{Math.round(percent)}%<progress value={percent} max={100} />
            </button>
          })}
        </div>}
        {!!study.due && <button className={styles.queue} onClick={() => run('review')}>
          {zh ? '今日复习 · ' + study.due + ' 个知识点' : 'Review today · ' + study.due}<ChevronRight size={15} />
        </button>}
        <div className={styles.timer} data-active={!!duration || undefined}>
          <Timer size={17} />
          <strong>{finished ? zh ? '专注结束' : 'Time’s up' : zh ? '专注' : 'Focus'}</strong>
          {duration ? <time>{duration}</time> : !finished &&
            <button aria-label={labels.timer} onClick={() => go({ name: 'timer' })}>
              {focusMinutes} {zh ? '分钟' : 'min'}<ChevronDown size={12} />
            </button>}
          {!!duration && <button onClick={companion.pause}>
            {prefs.remaining ? zh ? '继续' : 'Resume' : zh ? '暂停' : 'Pause'}
          </button>}
          <button aria-label={timerLabel} onClick={timer}>
            {duration ? <Pause size={13} /> : finished ? <Check size={13} /> : <Play size={12} fill="currentColor" />}
            {duration ? zh ? '结束' : 'End' : finished ? timerLabel : zh ? '开始' : 'Start'}
          </button>
        </div>
        <QueryStatus {...bots} />
        {!!members.length && <div className={styles.subhead}>
          <strong>{zh ? '我的 Bot' : 'My bots'}</strong>
          <button className={styles.text} onClick={() => go({ name: 'createBot' })}><Plus size={14} />{labels.createBot}</button>
        </div>}
        {members.length > 0 ? <div className={styles.bots}>
          {members.map(b => <button key={b.id} title={b.name} onClick={() => go({ name: 'bot', id: b.id })}>
            <BotAvatar bot={b} working={running.some(row => row.bot_id === b.id)} /><span>{b.name}</span>
          </button>)}
        </div> : !bots.isPending && !bots.isError && <button className={styles.invite} onClick={() => go({ name: 'createBot' })}>
          <span><Cameo kind="research" /></span>
          <strong>{labels.createBot}</strong><Plus size={16} />
        </button>}
      </>
      case 'preferences': return <div className={styles.stack}>
        <div className={styles.skins} role="group" aria-label={appearance}>
          {characters.map(kind => <button key={kind} aria-pressed={(prefs.character ?? 'mantle') === kind}
            onClick={() => update({ character: kind })}><Cameo kind={kind} /><span>{names[kind]}</span></button>)}
        </div>
        <div className={styles.subhead} role="group" aria-label={zh ? '动作节奏' : 'Motion speed'}>
          <strong>{zh ? '动作节奏' : 'Motion speed'}</strong>
          <div className={styles.tabs}>
            <button aria-pressed={!prefs.slow} onClick={() => update({ slow: false })}>{zh ? '舒缓' : 'Gentle'}</button>
            <button aria-pressed={!!prefs.slow} onClick={() => update({ slow: true })}>{zh ? '更慢' : 'Slower'}</button>
          </div>
        </div>
        <div className={styles.list}>
          <button className={styles.line} onClick={() => update({ quiet: !prefs.quiet })} aria-pressed={prefs.quiet}>
            {prefs.quiet ? <BellOff size={16} /> : <Bell size={16} />}<span>{quiet}</span>
          </button>
          <button className={styles.line} onClick={reset}><House size={16} /><span>{restore}</span></button>
          <button className={styles.line} onClick={companion.toggle}><EyeOff size={16} />
            <span>{zh ? '隐藏桌面助手' : 'Hide assistant'}</span></button>
        </div>
      </div>
      case 'timer': return <form className={styles.stack} onSubmit={event => {
        event.preventDefault()
        const value = Number(minutes)
        if (!Number.isInteger(value) || value < 1 || value > 180) return
        update({ focusMinutes: value })
        back()
      }}>
        <div className={styles.tabs}>
          {[15, 25, 45, 60].map(n => <button type="button" key={n} aria-pressed={Number(minutes) === n}
            onClick={() => setMinutes(String(n))}>{n} {zh ? '分' : 'min'}</button>)}
        </div>
        <label>{zh ? '自定义时长（分钟）' : 'Custom duration (minutes)'}
          <input type="number" min={1} max={180} required value={minutes} onChange={e => setMinutes(e.target.value)} /></label>
        <button className={styles.primary}>{t('m2.save')}</button>
      </form>
      case 'tasks': return <div className={styles.stack}>
        <div className={styles.tabs}>
          {(['all', 'active', 'ended'] as const).map((key, i) => <button key={key}
            aria-pressed={filter === key} onClick={() => choose(key)}>
            {(zh ? ['全部', '未结束', '已结束'] : ['All', 'Open', 'Closed'])[i]}</button>)}
        </div>
        <QueryStatus {...tasks} />
        {!!taskRows.length && <div className={styles.list}>{taskRows.map(taskLine)}</div>}
        {!taskRows.length && tasks.data && <p className={styles.muted}>
          {rows.length ? t('m2.emptyFilter') : zh ? '还没有任务。可以直接交给 Bot 一件事。' : 'No tasks yet. Give your bot one below.'}</p>}
        <button className={styles.primary} onClick={() => go({ name: 'createTask' })}><Plus size={16} />{labels.createTask}</button>
      </div>
      case 'task': return selectedTask ? <TaskCard task={selectedTask} inline
        bot={members.find(b => b.id === selectedTask.bot_id)} /> : <p className={styles.muted}>{unavailable}</p>
      case 'createTask': return <TaskComposer initialBot={screen.bot} scope={project} onCreated={task => {
        if (stack.at(-2)?.name === 'tasks') { back(); choose('all') }
        else go({ name: 'tasks' }, true)
        tell((zh ? '已创建任务' : 'Task created') + ' · ' + task.title)
      }} />
      case 'experiments': return <div className={styles.stack}>
        <QueryStatus {...labs} />
        {labRows.length ? <div className={styles.list}>{labRows.map(labLine)}</div>
          : labs.data && <p className={styles.muted}>{t('experiments.none')}</p>}
        <button className={styles.secondary} onClick={() => go({ name: 'connect' })}><Plus size={15} />{labels.connect}</button>
      </div>
      case 'connect': return <ExperimentSetup refresh={() => void checkRuns()} />
      case 'experiment': return selectedLab ? <ExperimentDetail item={selectedLab} /> : <p>{unavailable}</p>
      case 'createBot': return <div className={forms.editor}>
        <CreateBotForm project={project} onCreated={b => go({ name: 'bot', id: b.id }, true)} />
      </div>
      case 'bot': return bot ? <div className={styles.stack}>
        <div className={styles.bio}>
          <BotAvatar bot={bot} large working={memberTasks.some(task => task.status === 'running')} />
          <div><strong>{bot.role}</strong><small>{t('m2.botSettings.' + bot.status)} · {memberTasks.length} {zh ? '个未结束任务' : 'open tasks'}</small></div>
          <button className={styles.icon} onClick={() => go({ name: 'edit', id: bot.id })}
            aria-label={zh ? '查看 Bot 设置' : 'Bot settings'}><Settings2 size={16} /></button>
        </div>
        <div className={styles.actions}>
          {(['memory', 'channels', 'connectors'] as const).map(view => <button key={view} className={styles.secondary}
            onClick={() => { dismiss(); openTool({ view, scope: bot.scope_id }) }}>
            {view === 'memory' ? t('memory.nav') : view === 'channels' ? zh ? '通道' : 'Channels' : zh ? '连接器' : 'Connectors'}
          </button>)}
        </div>
        {bot.instructions && <p className={styles.instructions}>{bot.instructions}</p>}
        {memberTasks.length > 0 && <div className={styles.list}>{memberTasks.slice(0, 3).map(taskLine)}</div>}
        <div className={styles.actions}>
          <button className={styles.secondary} onClick={() => go({ name: 'createTask', bot: bot.id })}><Plus size={15} />{labels.createTask}</button>
          <button className={styles.primary} onClick={() => go({ name: 'chat', id: bot.id })}>
            <MessageCircle size={15} />{chat ? zh ? '继续对话' : 'Continue chat' : t('m2.newConversation')}</button>
        </div>
      </div> : bots.data ? <p className={styles.muted}>{unavailable}</p> : <QueryStatus {...bots} />
      case 'edit': return bot && <div className={forms.editor}>
        <BotForm bot={bot} onSaved={() => { back(); tell(zh ? '设置已保存' : 'Settings saved') }} />
      </div>
      case 'chat': return bot && <QuickChat bot={bot} project={screen.private ? undefined : currentProject} draft={screen.text} image={screen.image} />
      case 'search': return <div className={styles.stack}>
        <input type="search" data-search="" value={term} onChange={e => search(e.target.value)}
          placeholder={zh ? '搜索 Bot、任务和实验' : 'Search bots, tasks and experiments'} aria-label={labels.search} />
        <div className={styles.list}>
          {botRows.map(b => <button key={b.id} className={styles.line} onClick={() => go({ name: 'bot', id: b.id })}>
            <BotAvatar bot={b} /><span>{b.name}</span><small>Bot</small></button>)}
          {taskRows.map(taskLine)}
          {labRows.map(labLine)}
          {!botRows.length && !taskRows.length && !labRows.length && <p className={styles.muted}>{t('m2.emptyFilter')}</p>}
        </div>
      </div>
    }
  }

  const source = screen.name === 'tasks' || screen.name === 'task' ? tasks
    : screen.name === 'experiments' || screen.name === 'experiment' ? labs : null
  return <section className={styles.panel} id={id} ref={panel} tabIndex={-1} aria-label={title} data-quick={screen.name} data-wide={wide || undefined}
    onKeyDown={event => {
      if (event.key === 'Escape' && !home && !event.nativeEvent.isComposing) {
        event.preventDefault()
        event.stopPropagation()
        back()
      }
    }}>
    <header className={styles.header}>
      {home ? <img src="/mantle.svg" width={20} height={20} alt="" /> :
        <button className={styles.icon} aria-label={backLabel} title={backLabel} onClick={back}><ChevronLeft size={18} /></button>}
      <strong>{labels[screen.name]}</strong>
      {source && <button className={styles.icon} disabled={source.isFetching} title={t('m2.refresh')} aria-label={t('m2.refresh')}
        onClick={() => void source.refetch()}><RefreshCw size={15} /></button>}
      {home && <>
        <small className={styles.live} data-online={connection === 'live'}>{t('m2.connection.' + connection)}</small>
        <button className={styles.icon} aria-label={wide ? zh ? '缩小助手' : 'Shrink assistant' : zh ? '展开助手' : 'Expand assistant'}
          onClick={() => resize(!wide)}>{wide ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>
        <button className={styles.icon} title={labels.search} aria-label={labels.search} onClick={() => go({ name: 'search' })}><Search size={16} /></button>
        <button className={styles.icon} title={labels.preferences} aria-label={labels.preferences}
          onClick={() => go({ name: 'preferences' })}><SlidersHorizontal size={16} /></button>
      </>}
      <button className={styles.icon} aria-label={zh ? '关闭助手气泡' : 'Close assistant'} onClick={dismiss}><X size={17} /></button>
    </header>
    {home && <div className={styles.nav}>
      <button aria-pressed={tab === 'now'} onClick={() => switchTab('now')}>
        {zh ? '现在' : 'Now'}{(pending != null || !!questions.length) && ' · ' + total}</button>
      <button aria-pressed={tab === 'notifications'} onClick={() => switchTab('notifications')}>
        {zh ? '通知' : 'Inbox'}{unread != null && ' · ' + unread}</button>
      <button aria-pressed={tab === 'shortcuts'} onClick={() => switchTab('shortcuts')}>{zh ? '快捷' : 'Shortcuts'}</button>
    </div>}
    <div className={styles.body} key={screen.name + tab}>
      {connection === 'offline' && <p className={styles.muted} role="status">{t('m2.connection.offline')}</p>}
      {feedback && <p role="status" className={styles.feedback}>{feedback}</p>}
      {content()}
    </div>
    {home && <Ask enabled={enabled} run={run} ask={text => go({ name: 'ask', text })} />}
  </section>
}

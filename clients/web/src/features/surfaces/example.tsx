import { Link } from '@tanstack/react-router'
import { ArrowRight, BookOpen, Bot, FolderPlus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useViewer } from '../auth/viewer'
import workbench from './workbench.html?url&no-inline'
import sampleUrl from './example.html?url&no-inline'
import { ProjectDialog } from './project'
import styles from './surfaces.module.css'

import { rememberLive } from './preference'

export function Examples({ initial }: { initial?: string }) {
  const { profile } = useViewer()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const [project, setProject] = useState(false)
  const [start, setStart] = useState(initial ?? '')
  const title = zh ? '示例工作面' : 'Example workspace'
  return <div className={styles.examples} data-example-workspace="">
    <header className={styles.banner}>
      <div className={styles.status} title={zh ? '示例数据仅在本页有效，刷新重置' : 'Sample data resets on reload'}>
        <BookOpen size={15} /><strong>{title}</strong>
        <span>{zh ? '示例数据 · 刷新重置' : 'Sample data · Resets on reload'}</span>
      </div>
      <select aria-label={zh ? '切换示例' : 'Switch example'} value={start} onChange={event => setStart(event.target.value)}>
        <option value="">{zh ? '三个工作面' : 'Workspaces'}</option>
        <option value="entries">{zh ? '全部入口' : 'All actions'}</option>
        <option value="gpu">{zh ? '多卡监控' : 'GPU monitor'}</option>
        <option value="collaboration">{zh ? '群聊邀请' : 'Invitations'}</option>
      </select>
      <span className={styles.flex} />
      <button onClick={() => setProject(true)} aria-label={zh ? '在我的账户新建项目' : 'Create a project in my account'}>
        <FolderPlus size={15} />{zh ? '新建项目' : 'New project'}
      </button>
      <Link to="/bots/new" className={styles.liveBot} onClick={() => rememberLive(profile.user_id)}><Bot size={15} />{zh ? '创建 Bot' : 'Create bot'}</Link>
      <Link to="/workspace" search={{ view: 'live' }} className={styles.enter}
        onClick={() => rememberLive(profile.user_id)}>
        {zh ? '我的工作面' : 'My workspace'}<ArrowRight size={14} />
      </Link>
    </header>
    <iframe title={title} className={styles.exampleFrame} key={start}
      referrerPolicy="no-referrer" sandbox="allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox"
      src={(start ? sampleUrl : workbench) + (start ? '#' + start : '')} />
    {project && <ProjectDialog close={() => setProject(false)} />}
  </div>
}

import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { adminEn, adminZh } from './admin'
import { toolsEn, toolsZh } from './tools'
import { startEn, startZh } from './start'
import { authEn, authZh } from './auth'
import { devicesEn, devicesZh } from './devices'
import { experimentsEn, experimentsZh } from './experiments'
import { mobileEn, mobileZh } from './mobile'
import { m2En, m2Zh } from './m2'
import { importsEn, importsZh } from './imports'
import { autoEn, autoZh } from './automation'
import { panelsEn, panelsZh } from './panels'
import { continuityEn, continuityZh } from './continuity'
import { actionsEn, actionsZh } from './actions'
import { workflowsEn, workflowsZh } from './workflows'
import { channelsEn, channelsZh } from './channels'
import { inboxEn, inboxZh } from './inbox'
import { commandsEn, commandsZh } from './commands'
import { libraryEn, libraryZh } from './library'
import { commentsEn, commentsZh } from './comments'
import { documentsEn, documentsZh } from './documents'
import { viewerEn, viewerZh } from './viewer'
import { layoutsEn, layoutsZh } from './layouts'
import { memoryEn, memoryZh } from './memory'
import { securityEn, securityZh, workspaceEn, workspaceZh } from './workspace'

const en = {
  loading: 'Connecting to Mantle…',
  ready: 'Mantle is online',
  tools: toolsEn,
  start: startEn,
  auth: authEn,
  admin: adminEn,
  devices: devicesEn,
  security: securityEn,
  workspace: workspaceEn,
  m2: m2En, mobile: mobileEn,
  memory: memoryEn,
  imports: importsEn,
  layouts: layoutsEn,
  panels: panelsEn, auto: autoEn,
  commands: commandsEn, inbox: inboxEn, channels: channelsEn, workflows: workflowsEn, actions: actionsEn, continuity: continuityEn,
  library: libraryEn,
  comments: commentsEn,
  documents: documentsEn,
  viewer: viewerEn,
  experiments: experimentsEn,
  retry: 'Retry',
  errors: {
    generic: 'The request could not be completed.',
    unauthenticated: 'Sign in to continue.',
    validation_failed: 'Check the information you entered.',
    not_found: 'This item is unavailable.',
    rate_limited: 'Too many attempts. Wait and try again.',
    service_unavailable: 'Mantle is temporarily unavailable.',
    step_up_required: 'Confirm your identity to continue.',
    slider_required: 'Complete the verification puzzle.',
    slider_failed: 'The verification puzzle did not pass. Try a new one.',
    locked: 'Sign-in is temporarily locked.',
    forbidden: 'Your account or this instance’s policy disallows this action.',
    mfa_required: 'Complete two-factor authentication to continue.',
    device_hash_timeout: 'The source device did not finish checking the file in 60 seconds. Check the device or try a smaller file.',
    upload_changed: 'This file differs from the partial upload. Cancel it before starting over.',
    quota_exceeded: 'Your library storage limit has been reached.',
    already_exists: 'This item already exists.',
    state_conflict: 'The item changed. Refresh and try again.',
    version_conflict: 'The item changed. Refresh and try again.',
  },
}
const zh = {
  loading: '正在连接 Mantle…',
  ready: 'Mantle 已上线',
  tools: toolsZh,
  start: startZh,
  auth: authZh,
  admin: adminZh,
  devices: devicesZh,
  security: securityZh,
  workspace: workspaceZh,
  m2: m2Zh, mobile: mobileZh,
  memory: memoryZh,
  imports: importsZh,
  layouts: layoutsZh,
  panels: panelsZh, auto: autoZh,
  commands: commandsZh, inbox: inboxZh, channels: channelsZh, workflows: workflowsZh, actions: actionsZh, continuity: continuityZh,
  library: libraryZh,
  comments: commentsZh,
  documents: documentsZh,
  viewer: viewerZh,
  experiments: experimentsZh,
  retry: '重试',
  errors: {
    generic: '操作未完成，请重试。',
    unauthenticated: '请先登录。',
    validation_failed: '请检查输入信息。',
    not_found: '该项目不可用。',
    rate_limited: '尝试次数过多，请稍后再试。',
    service_unavailable: 'Mantle 暂时不可用。',
    step_up_required: '请确认身份后继续。',
    slider_required: '请完成拼图验证。',
    slider_failed: '拼图验证失败，请更换拼图后重试。',
    locked: '登录暂时锁定。',
    forbidden: '当前账户或实例策略不允许此操作。',
    mfa_required: '请先完成二次验证。',
    device_hash_timeout: '源设备未能在 60 秒内核对完文件。请检查设备状态或尝试较小的文件。',
    upload_changed: '文件与已上传的分块不一致，请取消本次上传后重新开始。',
    quota_exceeded: '资料库剩余空间不足，请检查未完成的上传及历史版本。',
    already_exists: '该项目已存在。',
    state_conflict: '该项目已发生变化，请刷新后重试。',
    version_conflict: '该项目已发生变化，请刷新后重试。',
  },
}

const language = navigator.language.startsWith('zh') ? 'zh-CN' : 'en'
void i18n.use(initReactI18next).init({
  lng: language,
  fallbackLng: 'en',
  resources: { en: { translation: en }, 'zh-CN': { translation: zh } },
  interpolation: { escapeValue: false },
})
document.documentElement.lang = language

export default i18n

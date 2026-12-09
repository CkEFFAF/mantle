import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

const en = {
  loading: 'Connecting to Mantle…',
  ready: 'Mantle is online',
  retry: 'Retry',
  errors: {
    generic: 'The request could not be completed.',
    unauthenticated: 'Sign in to continue.',
    validation_failed: 'Check the information you entered.',
    not_found: 'This item is unavailable.',
    rate_limited: 'Too many attempts. Wait and try again.',
    service_unavailable: 'Mantle is temporarily unavailable.',
    step_up_required: 'Confirm your identity to continue.',
  },
}
const zh = {
  loading: '正在连接 Mantle…',
  ready: 'Mantle 已上线',
  retry: '重试',
  errors: {
    generic: '操作未完成，请重试。',
    unauthenticated: '请先登录。',
    validation_failed: '请检查输入信息。',
    not_found: '该项目不可用。',
    rate_limited: '尝试次数过多，请稍后再试。',
    service_unavailable: 'Mantle 暂时不可用。',
    step_up_required: '请确认身份后继续。',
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

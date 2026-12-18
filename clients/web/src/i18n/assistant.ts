export const assistantZh = {
  name: '小墨', open: '小墨：打开快捷入口', closeMenu: '小墨：收起快捷入口', pending: '{{count}} 件事等你处理',
  closeWindow: '关闭小窗',
  bubble: { ask: '问一句', res: '资源', focus: '专注', appr: '审批', note: '通知', more: '更多' },
  ask: {
    hint: '先写下想问的，小墨会带着它新建对话，由你选择交给哪个 Bot。',
    label: '想问什么', placeholder: '例如：现在跑什么最便宜？', send: '带着这句新建对话',
  },
  res: {
    hint: '点图钉可以把这张卡钉到顶栏。', none: '还没有可显示用量的模型供应商。', all: '查看用量',
    pin: '钉到顶栏', unpin: '从顶栏取下', reset: '{{time}}后重置', switch: '{{time}}后切换',
    balance: '余额', days: '约 {{days}} 天',
  },
  appr: { empty: '没有要你批的事。', all: '全部审批' },
  note: { empty: '没有未读通知。', all: '打开收件箱' },
  more: { hint: '记忆、设备、模型、资料库在「全部工具」里（Ctrl / ⌘ K）。', chat: '新对话', tasks: '任务', inbox: '收件箱', auto: '自动化', exp: '实验', memory: '记忆', usage: '用量', tools: '全部工具' },
  focus: { on: '专注模式：侧栏已收起，按 Esc 或再点「专注」退出', off: '已退出专注模式' },
  auto: { schedule: '定时', remind: '提醒', event: '事件唤醒', summary: '{{count}} 个自动任务' },
}

export const assistantEn: typeof assistantZh = {
  name: 'Mo', open: 'Mo: open shortcuts', closeMenu: 'Mo: close shortcuts', pending: '{{count}} items need you',
  closeWindow: 'Close window',
  bubble: { ask: 'Ask', res: 'Resources', focus: 'Focus', appr: 'Approvals', note: 'Notices', more: 'More' },
  ask: {
    hint: 'Write your question; Mo starts a conversation with it and you pick the bot.',
    label: 'Your question', placeholder: 'For example: what is cheapest to run now?', send: 'Start a conversation',
  },
  res: {
    hint: 'Pin a card to keep it in the top bar.', none: 'No provider reports usage yet.', all: 'Open usage',
    pin: 'Pin to top bar', unpin: 'Unpin from top bar', reset: 'resets in {{time}}', switch: 'switches in {{time}}',
    balance: 'Balance', days: 'about {{days}} days',
  },
  appr: { empty: 'Nothing needs your approval.', all: 'All approvals' },
  note: { empty: 'No unread notices.', all: 'Open inbox' },
  more: { hint: 'Memory, devices, models and the library are in All tools (Ctrl / ⌘ K).', chat: 'New chat', tasks: 'Tasks', inbox: 'Inbox', auto: 'Automation', exp: 'Experiments', memory: 'Memory', usage: 'Usage', tools: 'All tools' },
  focus: { on: 'Focus mode: side bars hidden. Press Esc or Focus again to leave', off: 'Focus mode off' },
  auto: { schedule: 'Scheduled', remind: 'Reminders', event: 'Event wake-ups', summary: '{{count}} automations' },
}

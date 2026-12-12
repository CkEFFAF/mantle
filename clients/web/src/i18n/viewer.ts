export const viewerZh = {
  open: '预览「{{name}}」', preview: '预览', close: '关闭预览', device: '设备文件 · 只读预览',
  library: '资料库 · 只读版本', content: '文件内容', loading: '正在读取文件…', empty: '文件为空。',
  previous: '上一页', next: '下一页', page: '第 {{page}} / {{total}} 页', rendered: '预览', source: '源码', pagedSource: '长文档按源码分页显示',
  follow: '跟随日志', stop: '暂停跟随', paused: '已暂停', restart: '返回开头', live: '正在跟随文件末尾', smaller: '缩小', larger: '放大', reset: '重置缩放',
  filter: '筛选行', sort: '按 {{name}} 列排序', sheet: '工作表', rows: '{{rows}} / {{total}} 行 · {{cols}} 列',
  noRows: '没有符合条件的行。', cells: '{{total}} 个单元格', cell: '单元格 {{index}}', output: '输出', html: '隔离的 HTML 输出',
  omitted: '此输出需要交互或执行代码，已略过。', pdfPage: 'PDF 第 {{page}} 页',
  large: '文件超过安全预览限制，请下载后在本地打开。', binary: '无法按 UTF-8 文本预览，请下载后在本地打开。',
  changed: '文件在读取过程中发生变化，请重新打开最新版本。', encrypted: '此 PDF 受密码保护，请下载后在本地打开。',
  invalid: '无法读取文件。请检查格式、权限或设备连接后重试。',
  kind: { text: '文本', code: '代码', markdown: 'Markdown', log: '日志', pdf: 'PDF', image: '图片', table: '表格', notebook: 'Jupyter 笔记本' },
}

export const viewerEn = {
  open: 'Preview “{{name}}”', preview: 'Preview', close: 'Close preview', device: 'Device file · Read only',
  library: 'Library version · Read only', content: 'File contents', loading: 'Loading preview…', empty: 'This file is empty.',
  previous: 'Previous page', next: 'Next page', page: 'Page {{page}} of {{total}}', rendered: 'Preview', source: 'Source', pagedSource: 'Showing paged source for this long document',
  follow: 'Follow log', stop: 'Pause log', paused: 'Paused', restart: 'Back to start', live: 'Following the end of the file', smaller: 'Zoom out', larger: 'Zoom in', reset: 'Reset zoom',
  filter: 'Filter rows', sort: 'Sort column {{name}}', sheet: 'Sheet', rows: '{{rows}} of {{total}} rows · {{cols}} columns',
  noRows: 'No matching rows.', cells: '{{total}} cells', cell: 'Cell {{index}}', output: 'Output', html: 'Isolated HTML output',
  omitted: 'Interactive and executable outputs are hidden.', pdfPage: 'PDF page {{page}}',
  large: 'This file exceeds the preview limit. Download it to open it locally.', binary: 'This file is not UTF-8 text. Download it to open it locally.',
  changed: 'The file changed during reading. Reopen the latest version.', encrypted: 'This PDF is password protected. Download it to open it locally.',
  invalid: 'Cannot read this file. Check the format, access and device connection, then retry.',
  kind: { text: 'Text', code: 'Code', markdown: 'Markdown', log: 'Log', pdf: 'PDF', image: 'Image', table: 'Spreadsheet', notebook: 'Jupyter notebook' },
}

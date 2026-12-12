export const libraryZh = {
  title: '资料库', all: '根目录', back: '返回资料库', up: '上一级', trash: '回收站',
  trashHint: '删除的内容保留 30 天。恢复文件夹时会一起恢复当时包含的内容。',
  noTrash: '回收站为空', empty: '这里还没有资料', emptyHint: '上传文件、新建文件夹，或保存一个网页链接。',
  upload: '上传文件', newFolder: '新建文件夹', newLink: '保存链接', name: '名称', url: '网址',
  tags: '标签', tagHint: '多个标签用逗号分隔', search: '搜索本目录的名称和正文',
  rename: '名称与标签', move: '移动', moving: '为「{{name}}」选择目标文件夹', moveHere: '移动到这里',
  remove: '移至回收站', removeHint: '将「{{name}}」及其内容移至回收站，30 天内可以恢复。',
  restored: '从历史版本恢复', restore: '恢复', toRoot: '恢复到根目录', options: '管理「{{name}}」', download: '下载「{{name}}」', visit: '打开链接「{{name}}」',
  history: '版本历史', current: '当前版本', newVersion: '上传新版本', downloadVersion: '下载此版本',
  revert: '恢复此版本', revertHint: '将以此版本的内容创建新版本，已有历史会保留。',
  uploaded: '已保存「{{name}}」', progress: '上传进度', pause: '暂停', resume: '继续上传',
}

export const libraryEn = {
  title: 'Library', all: 'Root folder', back: 'Back to library', up: 'Up one folder', trash: 'Trash',
  trashHint: 'Items stay in trash for 30 days. Restoring a folder also restores its contents.',
  noTrash: 'Trash is empty', empty: 'This folder is empty', emptyHint: 'Upload a file, create a folder or save a web link.',
  upload: 'Upload file', newFolder: 'New folder', newLink: 'Save link', name: 'Name', url: 'Web address',
  tags: 'Tags', tagHint: 'Separate tags with commas', search: 'Search names and text in this folder',
  rename: 'Name and tags', move: 'Move', moving: 'Choose a destination for “{{name}}”', moveHere: 'Move here',
  remove: 'Move to trash', removeHint: 'Move “{{name}}” and its contents to trash? You can restore them for 30 days.',
  restored: 'Restored from an earlier version', restore: 'Restore', toRoot: 'Restore to root', options: 'Manage “{{name}}”', download: 'Download “{{name}}”', visit: 'Visit “{{name}}”',
  history: 'Version history', current: 'Current version', newVersion: 'Upload new version', downloadVersion: 'Download this version',
  revert: 'Restore this version', revertHint: 'This creates a new version using the older contents and keeps the history.',
  uploaded: 'Saved “{{name}}”', progress: 'Upload progress', pause: 'Pause', resume: 'Resume upload',
} satisfies Record<keyof typeof libraryZh, string>

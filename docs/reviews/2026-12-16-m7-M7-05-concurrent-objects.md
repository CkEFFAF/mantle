# M7-05 并发归档评审（2026-12-16）

**评审人** Codex 独立评审代理。变更由 Codex 主模型编写。本次评审使用同一模型系列的独立会话。

**范围** 分支 `m7/M7-05-concurrent-objects` 上从 `61d884259a9239424ed8405a42c1ab7420927c9e` 到 `9fba590ea515f4aa1c354f9c7f8fb4a3e4602573` 的 3 个文件。核对了仓库约定、路线图、m16 和离线备份操作文档。

**结论** Blocked

## 摘要

改动让并发归档独立暂存对象，再把校验完毕的文件发布到按摘要命名的路径。Windows 取消覆盖后，另一次运行仍可能在该路径已可见时读取失败。POSIX 路径新增了硬链接要求，影响已有本地备份目的地。

## 阻塞

### 🔴 Windows 仍可能在读取刚发布的对象时遇到权限错误

`src/mantle/ops/backup.py:288`、`src/mantle/ops/backup.py:341`

Windows 上的 `Path.rename` 调用 `MoveFileExW`。目标名称可以在系统关闭有删除权限的重命名句柄之前出现。在这段时间内，已有目标的分支和发布遇到冲突后的分支都会直接调用 `_sha256(target)`。其中的普通只读打开可能收到 `ERROR_SHARING_VIOLATION`（Python 中的 `PermissionError`）。该异常会结束备份并清理这次运行，另一份归档即使已经发布正确对象，也无法让两次运行都成功。 [CPython 的 Windows 重命名实现](https://github.com/python/cpython/blob/3.12/Modules/posixmodule.c#L5172-L5206) [微软对重命名可见时机和共享冲突的说明](https://devblogs.microsoft.com/oldnewthing/20211022-00/?p=105822/)

建议让两个复用分支共用只读校验，在 Windows 上对打开时的短暂共享冲突做有界重试，或用允许 `FILE_SHARE_DELETE` 的方式打开。持续无法读取时应报告备份失败，成功打开后仍须验证摘要。可以参考本仓库 M4 的 `_open_winner`。用确定性的故障注入覆盖两个入口，令首次打开返回共享冲突，并检查重试后两个运行均成功且对象只新增一次。 [M4 并发发布评审](2026-12-15-m4-M4-03-windows-verify.md)

## 主要问题

### 🟠 POSIX 的硬链接要求会使原先可用的本地盘停止接收增量备份

`src/mantle/ops/backup.py:284`、`docs/development/m7-backup-restore.md:32`

改动前用同目录 `replace` 发布对象。改动后，POSIX 目的地必须支持 `os.link`。例如挂载到 Linux 或 macOS 的 exFAT 备份盘可以重命名文件，但没有硬链接。旧运行仍可校验，已有对象也仍可复用，直到下一次备份包含新对象才会以通用的 `Cannot publish a backup object` 失败。操作文档列出了新要求，路线图和 m16 未规定本地目的地必须支持硬链接。 [Microsoft 文件系统功能对照](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison/)

建议保留能够在这类目的地上使用的安全发布路径，例如用该卷支持的跨进程锁协调之后检查目标并在同目录重命名。如果要收窄支持范围，建议将其作为兼容性决定确认，提供可识别的错误和现有备份目录的迁移说明。

## 优点

- 每次归档使用独立暂存文件，在发布前校验字节。并发失去发布机会的运行必须核对已存对象的摘要才可复用。
- 新增用例检查已存在的损坏对象不能被并发发布覆盖。并发用例还检查两个运行的新增对象总数以及清单完整性。

## 测试覆盖

线程屏障保证两个运行都进入发布函数，但未控制 Windows 中重命名后句柄尚未关闭的时序，也未独立覆盖发现目标已存在后的共享冲突。缺少对不支持硬链接的卷的兼容性验证。已通过 `git diff --check` 静态检查。本次评审未运行测试。

## 修复核对

修复后两个复用分支都经由同一读取函数，瞬时占用有界重试，持续占用仍失败。POSIX 使用目录锁和同目录重命名，去掉了硬链接要求。增加强制并发、旧对象损坏拒绝、短暂与持续占用回归。

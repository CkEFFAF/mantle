# Studio 部署（原型界面上线）

- 源：`docs/design/prototypes/research-workspace.html`（界面契约）。`python3 clients/studio/build.py` 生成 `clients/studio/dist/`（`index.html`、`app.js`、`app.css`、`boot.js`）。
- 服务器：文件放 `/var/www/mantle-studio/`，由 Caddy 直接提供（与 API 同源，会话 Cookie 生效）。
- `boot.js` 检查 `/v1/auth/session`，未登录跳 `/login`。React 应用的 `/workspace`（无 `handoff` 参数）跳到 `/studio/`。
- Caddy（`/etc/caddy/Caddyfile` 的 `mantle.effaf.me` 站点）：

```
redir /studio /studio/ 308
handle_path /studio/* {
    root * /var/www/mantle-studio
    header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob: data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    # 带版本的静态文件长期缓存；`file` 排除不存在的文件，否则回退的首页会被缓存一年。
    @versioned {
        query v=*
        path *.js *.css *.woff2 *.webp *.svg
        file
    }
    @katex {
        path /katex-*
        file
    }
    @fresh {
        not {
            query v=*
            path *.js *.css *.woff2 *.webp *.svg
            file
        }
        not {
            path /katex-*
            file
        }
    }
    header @versioned Cache-Control "public, max-age=31536000, immutable"
    header @katex Cache-Control "public, max-age=31536000, immutable"
    header @fresh Cache-Control "no-cache"
    header X-Content-Type-Options "nosniff"
    header Referrer-Policy "no-referrer"
    encode zstd gzip
    try_files {path} /index.html
    file_server
}
@workspace_page {
    path /workspace
    not query handoff=*
}
redir @workspace_page /studio/ 302
handle {
    reverse_proxy 127.0.0.1:18780 {
        lb_try_duration 30s
        lb_try_interval 500ms
    }
}
```

发版会重启服务约 20 秒。`lb_try_duration` 让代理在这段时间等住请求，服务恢复后再送达。请求已送出后连接断开时，只重发 GET，不重发写操作。

`style-src 'unsafe-inline'` 只用于 `/studio/`：原型大量使用行内样式属性；脚本仍只允许同源文件。随着各面板改为组件渲染，逐步收紧。
回滚：恢复 `/etc/caddy/Caddyfile.bak.<时间>` 并 `systemctl reload caddy`；React 端回滚见 `snapshots/web-before-<时间>.tgz`。

## 后端发版（不含迁移时）

1. 本地：`uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run pytest tests/unit`；`uv build --wheel`。
2. 服务器 `/root/mantle-build-00NN/`：`Dockerfile` 以上一个镜像为基础（`FROM mantle-cloud:studio-00MM`），`uv pip install --no-deps --reinstall` 新的 `mantle` wheel，构建时断言 `SCHEMA_HEAD` 并导入 `create_app`；标签 `mantle-cloud:studio-00NN`。
3. 发版：`pg_dump` 快照到 `snapshots/db-<时间>/`，备份 `release.yaml`，替换镜像标签，`./live up -d --no-build --pull never --no-deps mantle-server mantle-worker`，轮询 `/v1/ready` 120 秒；失败自动恢复 `release.yaml` 并重启旧镜像。
4. 含迁移时：迁移文件不在 wheel 里，镜像要额外 `COPY` 到 `/opt/release/migrations/versions/`；先把快照恢复到一次性库里跑 `upgrade head → downgrade <上一版> → upgrade head`，再切换：快照 → 换标签 → `./live run --rm -T --no-deps migrate` → 重启 server / worker → `/v1/ready`。

| 版本 | 内容 |
| --- | --- |
| studio-0097 | 迁移 0096（论文）、0097（定期考核）；论文导入 / 解析 / 翻译 / 批注、听读与板书、设备概览与实时推送、设置真实数据、静态文件长期缓存。镜像新增 `pypdfium2` |
| studio-0059 | 迁移 0056（`daily_calendar_feeds` + `mantle_calendar_feed()`、`daily_goal_checkins`）；日历订阅 / 导入、目标风险字段、`/v1/daily/checkins`、`/v1/daily/goals/{id}/ask` |
| studio-0058 | 无迁移。触发器任务模板可带 `conversation_id`（Bot 须在该群）；`/v1/daily/routine-templates`、`POST /v1/daily/routines/parse`；Bot 读工具 `daily.calendar.list`、`daily.todos.list`、`daily.inbox.list`；例程面板接真数据 |
| studio-0057 | 无迁移。`/v1/daily/doc-templates`、`POST /v1/daily/doc-jobs`（把选中的已确认、非私密行交给日常群聊里的 Bot 写文档）；「用数据生成文档」接真数据 |
| studio-0056 | 迁移 0055（集合：`daily_collections`、`daily_fields`、`daily_rows`、`daily_row_versions`；捕获可提 `row`）；`/v1/daily/collection-templates`、`/v1/daily/collections*`、`/v1/daily/rows*`（查看私密需二次验证）；Bot 工具 `daily.collection.query`；集合面板接真数据 |
| studio-0055 | 迁移 0054（收件箱：`daily_captures`、`daily_route_rules`）；`/v1/daily/captures*`、`/v1/daily/route-rules*`、总览 `inbox_pending`；Bot 工具 `daily.capture`（只给项目在 `/domain:` 下的工作面 Bot）；收件箱面板接真数据 |
| studio-0054 | 迁移 0053（日常计划：日程、待办、目标、里程碑、关键结果、日标记）；`/v1/daily/*`；原型「个人日常」日历 / 待办 / 目标 / 日标记 / 一句话添加接真数据（无数据时保留示例教程）。迁移在快照副本上演练过升级 → 降级 → 升级 |
| studio-0053 | `/v1/workspaces`、`/v1/workspaces/bootstrap`（三个工作面、13 个专职 Bot、群聊）；作用域列表 200 条的 500 修复 |

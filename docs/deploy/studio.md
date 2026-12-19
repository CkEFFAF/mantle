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
    header Cache-Control "no-cache"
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
    reverse_proxy 127.0.0.1:18780
}
```

`style-src 'unsafe-inline'` 只用于 `/studio/`：原型大量使用行内样式属性；脚本仍只允许同源文件。随着各面板改为组件渲染，逐步收紧。
回滚：恢复 `/etc/caddy/Caddyfile.bak.<时间>` 并 `systemctl reload caddy`；React 端回滚见 `snapshots/web-before-<时间>.tgz`。

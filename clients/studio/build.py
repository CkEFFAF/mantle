"""Build the studio app from the interactive prototype.

The prototype (docs/design/prototypes/research-workspace.html) is the UI contract. This build splits it
into files that run under a strict script CSP (no inline script) and adds the session gate.
Output: clients/studio/dist contains the app shell, learning workspace, settings modules and visual player.
"""

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent.parent / "docs/design/prototypes/research-workspace.html"
DIST = ROOT / "dist"
PDFJS = "6.5.438"  # vendor/pdfjs-<version>: pdf.min.mjs and its worker, fonts and character maps.
XTERM = (
    "6.0.0"  # vendor/xterm-<version>: @xterm/xterm and its fit add-on as modules, and the style.
)
KATEX = "0.19.1"  # vendor/katex-<version>: the MIT npm package's script, style and woff2 fonts.


# Whole-line notes stay in the source: every first visit would download them otherwise.
LINE_NOTE = re.compile(r"^[ \t]*//.*\n", re.M)
BLOCK_NOTE = re.compile(r"^/\*[^@].*?\*/[ \t]*\n", re.M | re.S)
LEARNING_BLOCK = re.compile(r"/\*@START_LEARNING@\*/(.*?)/\*@END_LEARNING@\*/", re.S)


def lean(source: str) -> str:
    return BLOCK_NOTE.sub("", LINE_NOTE.sub("", source))


def split_learning(source: str) -> tuple[str, str]:
    return LEARNING_BLOCK.sub("", source), "\n".join(LEARNING_BLOCK.findall(source))


def main() -> None:
    html = SOURCE.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    styles = re.findall(r"<style>(.*?)</style>", html, flags=re.S)
    if len(scripts) != 1 or not styles:
        raise SystemExit(
            "prototype layout changed: expected one inline <script> and <style> blocks"
        )
    body = re.sub(r"<script>.*?</script>", "", html, flags=re.S)
    body = re.sub(r"<style>.*?</style>", "", body, flags=re.S)
    # Google Fonts are unreachable for many users; the font stacks fall back to system fonts.
    body = re.sub(r"<link[^>]+fonts\.googleapis\.com[^>]*>\s*", "", body)
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    # Editable sources: the prototype markup stays the contract; script and styles come from src/ (which
    # started as exact copies of the prototype) plus the live data layer injected inside the same IIFE.
    css = "\n".join(
        (ROOT / "src" / name).read_text(encoding="utf-8") for name in ("app.css", "phone.css")
    )
    # Notes stay in the source; every first visit would download them otherwise.
    css = re.sub(r"/\*.*?\*/\s*", "", css, flags=re.S)
    js = (ROOT / "src/app.js").read_text(encoding="utf-8")
    if "/*@LIVE@*/" not in js:
        raise SystemExit("src/app.js lost the /*@LIVE@*/ marker")
    layers = (
        "research-kept.js",
        "settings-cache.js",
        "settings-wait.js",
        "live.js",
        "workspaces.js",
        "chat-loader.js",
        "side-loader.js",
        "desk-loader.js",
        "automation.js",
        "connector-loader.js",
        "channel-loader.js",
        "usage-loader.js",
        "library-loader.js",
        "admin-loader.js",
        "memory-loader.js",
        "account-loader.js",
        "bot-editor-loader.js",
        "model-settings-loader.js",
        "settings-prefetch.js",
        "research-notices.js",
        "research-queue.js",
        "research-auto.js",
        "research-stops.js",
        "research-knowledge.js",
        "research-refs-loader.js",
        "research-audit.js",
        "research-permissions.js",
        "research-candidates.js",
        "research-management.js",
        "research-reminders.js",
        "research-report.js",
        "research-library.js",
        "research-draft.js",
        "research-code.js",
        "research-record-fold.js",
        "research-edit.js",
        "research-evaluations.js",
        "research-board.js",
        "research-baseline.js",
        "research-subscription.js",
        "research-tabs.js",
        "research-gpu.js",
        "research.js",
        "papers-loader.js",
        "files-loader.js",
        "remote-loader.js",
        "learning-loader.js",
        "phone.js",
    )
    learning_layers = (
        "learning-reader.js",
        "learning-visuals.js",
        "learning-figures.js",
        "learning-shelf.js",
        "learning-workshop.js",
        "learning-player.js",
        "learning-notes.js",
        "learning-marks.js",
        "learning-edits.js",
        "learning-inquiry.js",
        "learning-listen.js",
        "learning-progress.js",
        "learning-due.js",
        "learning-practice.js",
        "learning-quiz.js",
        "learning-exam-plans.js",
        "learning-exam.js",
        "learning-overview.js",
        "learning-site.js",
        "learning-research.js",
    )
    live = "\n".join((ROOT / "src" / layer).read_text(encoding="utf-8") for layer in layers)
    tag = lambda text: hashlib.sha256(text.encode()).hexdigest()[:10]  # noqa: E731
    subprocess.run(["node", str(ROOT / "build-player.mjs")], check=True)
    frame = (DIST / "visual-player.html").read_text(encoding="utf-8")
    access = (ROOT / "src/memory-access.js").read_text(encoding="utf-8")
    access += "\n" + (ROOT / "src/memory-spaces.js").read_text(encoding="utf-8")
    access += "\n" + (ROOT / "src/memory-governance.js").read_text(encoding="utf-8")
    session = (ROOT / "src/settings-session.js").read_text(encoding="utf-8")
    inbox = (ROOT / "src/daily-inbox.js").read_text(encoding="utf-8") + "\n" + session
    (DIST / "daily-inbox.js").write_text(inbox, encoding="utf-8", newline="\n")
    live = live.replace("__DAILY_INBOX_TAG__", tag(inbox))
    routine = (ROOT / "src/routine-preview.js").read_text(encoding="utf-8") + "\n" + session
    (DIST / "routine-preview.js").write_text(routine, encoding="utf-8", newline="\n")
    live = live.replace("__ROUTINE_PREVIEW_TAG__", tag(routine))
    access += "\n" + session
    (DIST / "memory-access.js").write_text(access, encoding="utf-8", newline="\n")
    moving = (ROOT / "src/desk-windows.js").read_text(encoding="utf-8")
    chat = (ROOT / "src/chat-activity.js").read_text(encoding="utf-8")
    for part in ("chat-team.js", "chat-jobs.js"):
        chat += "\n" + (ROOT / "src" / part).read_text(encoding="utf-8")
    chat = lean(chat.replace("__WINDOWS_TAG__", tag(moving)))
    (DIST / "chat-activity.js").write_text(chat, encoding="utf-8", newline="\n")
    live = live.replace("__ACTS_TAG__", tag(chat))
    channels = "\n".join(
        [
            (ROOT / "src/channels.js").read_text(encoding="utf-8"),
            (ROOT / "src/zone-picker.js").read_text(encoding="utf-8"),
            session,
        ]
    )
    (DIST / "channels.js").write_text(channels, encoding="utf-8", newline="\n")
    live = live.replace("__CHANNEL_TAG__", tag(channels))
    usage = (ROOT / "src/usage.js").read_text(encoding="utf-8") + "\n" + session
    (DIST / "usage.js").write_text(usage, encoding="utf-8", newline="\n")
    live = live.replace("__USAGE_TAG__", tag(usage))
    admin = (ROOT / "src/admin-settings.js").read_text(encoding="utf-8") + "\n" + session
    (DIST / "admin-settings.js").write_text(admin, encoding="utf-8", newline="\n")
    live = live.replace("__ADMIN_TAG__", tag(admin))
    connectors = (ROOT / "src/connectors.js").read_text(encoding="utf-8")
    (DIST / "connectors.js").write_text(connectors, encoding="utf-8", newline="\n")
    pairing = (ROOT / "src/device-pairing.js").read_text(encoding="utf-8")
    account = (ROOT / "src/account-devices.js").read_text(encoding="utf-8")
    account = account.replace("./device-pairing.js'", f"./device-pairing.js?v={tag(pairing)}'")
    files = (ROOT / "src/device-files.js").read_text(encoding="utf-8")
    (DIST / "device-files.js").write_text(files, encoding="utf-8", newline="\n")
    for name, mark in (
        ("account-manage.js", "__MANAGE_TAG__"),
        ("account-manage.css", "__MANAGE_CSS__"),
    ):
        text = (ROOT / "src" / name).read_text(encoding="utf-8")
        text = text.replace("__FILES_TAG__", tag(files))
        (DIST / name).write_text(text, encoding="utf-8", newline="\n")
        account = account.replace(mark, tag(text))
    (DIST / "device-pairing.js").write_text(pairing, encoding="utf-8", newline="\n")
    (DIST / "account-devices.js").write_text(account, encoding="utf-8", newline="\n")
    live = live.replace("__ACCOUNT_TAG__", tag(account))
    pages_css = (ROOT / "src/settings-pages.css").read_text(encoding="utf-8")
    (DIST / "settings-pages.css").write_text(pages_css, encoding="utf-8", newline="\n")
    live = live.replace("__PAGES_CSS__", tag(pages_css))
    plan = lean((ROOT / "src/learning-plan.js").read_text(encoding="utf-8"))
    plan = plan.replace("__WINDOWS_TAG__", tag(moving))
    (DIST / "learning-plan.js").write_text(plan, encoding="utf-8", newline="\n")
    live = live.replace("__PLAN_TAG__", tag(plan))
    council = lean((ROOT / "src/review-council.js").read_text(encoding="utf-8"))
    (DIST / "review-council.js").write_text(council, encoding="utf-8", newline="\n")
    markdown = (ROOT / "src/markdown.js").read_text(encoding="utf-8")
    kb_css = (ROOT / "src/library-view.css").read_text(encoding="utf-8")
    chat_md = (ROOT / "src/chat-markdown.js").read_text(encoding="utf-8")
    chat_md = lean(chat_md.replace("/*@MARKDOWN@*/", markdown).replace("__KATEX__", KATEX))
    study = lean((ROOT / "src/learning-council.js").read_text(encoding="utf-8"))
    for mark, text in (
        ("__WINDOWS_TAG__", moving),
        ("__COUNCIL_TAG__", council),
        ("__CHAT_MD_TAG__", chat_md),
        ("__KB_CSS__", kb_css),
        ("__VISUAL_TAG__", frame),
    ):
        study = study.replace(mark, tag(text))
    (DIST / "learning-council.js").write_text(study, encoding="utf-8", newline="\n")
    draft = (ROOT / "src/draft-view.js").read_text(encoding="utf-8")
    draft = lean(draft.replace("__CHAT_MD_TAG__", tag(chat_md)).replace("__KB_CSS__", tag(kb_css)))
    (DIST / "draft-view.js").write_text(draft, encoding="utf-8", newline="\n")
    live = live.replace("__DRAFT_TAG__", tag(draft))
    live = live.replace("__LEARN_COUNCIL_TAG__", tag(study))
    notices = (ROOT / "src/notices.js").read_text(encoding="utf-8")
    notices = notices.replace("__LEARN_COUNCIL_TAG__", tag(study))
    notices = lean(notices.replace("__PLAN_TAG__", tag(plan)))
    (DIST / "notices.js").write_text(notices, encoding="utf-8", newline="\n")
    live = live.replace("__NOTICES_TAG__", tag(notices))
    marks = (ROOT / "src/marks.js").read_text(encoding="utf-8")
    # The names of the tools are kept once, with the switches that turn them on.
    tools = re.search(
        r"^const toolGroups = \[\n.*?^\];$",
        (ROOT / "src/bot-controls.js").read_text(encoding="utf-8"),
        flags=re.S | re.M,
    )
    if tools is None:
        raise SystemExit("src/bot-controls.js lost toolGroups")
    marks = lean(marks.replace("/*@TOOLS@*/", tools.group()))
    (DIST / "marks.js").write_text(marks, encoding="utf-8", newline="\n")
    live = live.replace("__MARKS_TAG__", tag(marks))
    places = lean((ROOT / "src/keep-place.js").read_text(encoding="utf-8"))
    (DIST / "keep-place.js").write_text(places, encoding="utf-8", newline="\n")
    live = live.replace("__PLACES_TAG__", tag(places))
    refs = (ROOT / "src/research-refs.js").read_text(encoding="utf-8")
    diff = (ROOT / "src/line-diff.js").read_text(encoding="utf-8")
    hand = (ROOT / "src/research-hand.js").read_text(encoding="utf-8").replace("/*@DIFF@*/", diff)
    refs = refs.replace("/*@MARKDOWN@*/", markdown).replace("/*@HAND@*/", hand)
    moving = (ROOT / "src/desk-windows.js").read_text(encoding="utf-8")
    cites = lean((ROOT / "src/research-cites.js").read_text(encoding="utf-8"))
    (DIST / "research-cites.js").write_text(cites, encoding="utf-8", newline="\n")
    refs = refs.replace("__CITES_TAG__", tag(cites))
    refs = lean(refs.replace("__KATEX__", KATEX).replace("__WINDOWS_TAG__", tag(moving)))
    (DIST / "research-refs.js").write_text(refs, encoding="utf-8", newline="\n")
    live = live.replace("__REFS_TAG__", tag(refs))
    why = (ROOT / "src/research-why.js").read_text(encoding="utf-8")
    record = (ROOT / "src/research-record.js").read_text(encoding="utf-8")
    record = record.replace("/*@WHY@*/", why, 1)
    record = lean(
        "export function mountRecord({API,esc,ic,toast,uiState,stepUp,researchId,boardColor,"
        "boardCurve,boardNumber,loadRecord,grantBot}) {\n"
        + record
        + "\nreturn {recordDetail,recordAttachments,recordOpen,recordFile};\n}\n"
    )
    (DIST / "research-record.js").write_text(record, encoding="utf-8", newline="\n")
    live = live.replace("__RECORD_TAG__", tag(record))
    chat_css = (ROOT / "src/group-chat.css").read_text(encoding="utf-8")
    chat_css = re.sub(r"/\*.*?\*/\n?", "", chat_css, flags=re.S)
    for name, mark in (("group-chat.js", "__CHAT_TAG__"), ("bots-page.js", "__BOTS_TAG__")):
        text = (ROOT / "src" / name).read_text(encoding="utf-8")
        if name == "group-chat.js":
            for part, spot in (
                ("chat-asks.js", "__ASKS_TAG__"),
                ("chat-files.js", "__CHAT_FILES_TAG__"),
                ("chat-markdown.js", "__CHAT_MD_TAG__"),
                ("chat-own.js", "__OWN_TAG__"),
            ):
                piece = (ROOT / "src" / part).read_text(encoding="utf-8")
                piece = lean(piece.replace("/*@MARKDOWN@*/", markdown).replace("__KATEX__", KATEX))
                (DIST / part).write_text(piece, encoding="utf-8", newline="\n")
                text = text.replace(spot, tag(piece))
            text = lean(text)
        if name == "bots-page.js":
            for part in ("bot-controls.js", "agent-quota.js"):
                text += "\n" + (ROOT / "src" / part).read_text(encoding="utf-8")
        (DIST / name).write_text(text, encoding="utf-8", newline="\n")
        live = live.replace(mark, tag(text))
    kb = (ROOT / "src/library-view.js").read_text(encoding="utf-8")
    office = lean((ROOT / "src/office.js").read_text(encoding="utf-8"))
    (DIST / "office.js").write_text(office, encoding="utf-8", newline="\n")
    panel_css = (ROOT / "src/files-panel.css").read_text(encoding="utf-8")
    (DIST / "files-panel.css").write_text(panel_css, encoding="utf-8", newline="\n")
    panel = "\n".join(
        (ROOT / "src" / part).read_text(encoding="utf-8")
        for part in (
            "file-viewer.js",
            "files-panel.js",
            "file-review.js",
            "pick-folder.js",
            "library-window.js",
        )
    )
    panel = panel.replace("/*@MARKDOWN@*/", markdown).replace("__OFFICE_TAG__", tag(office))
    panel = lean(panel.replace("__KATEX__", KATEX).replace("__PDFJS__", PDFJS))
    (DIST / "files-panel.js").write_text(panel, encoding="utf-8", newline="\n")
    live = live.replace("__FILES_PANEL_TAG__", tag(panel))
    live = live.replace("__FILES_PANEL_CSS__", tag(panel_css))
    windows = (ROOT / "src/desk-windows.js").read_text(encoding="utf-8")
    board = (ROOT / "src/board-view.js").read_text(encoding="utf-8")
    for mark, name in (
        ("/*@CHARTS@*/", "board-charts.js"),
        ("/*@EDITOR@*/", "board-editor.js"),
        ("/*@LAB@*/", "research-lab.js"),
    ):
        board = board.replace(mark, (ROOT / "src" / name).read_text(encoding="utf-8"), 1)
    board = lean(board.replace("/*@WHY@*/", why, 1))
    board_css = (ROOT / "src/board.css").read_text(encoding="utf-8")
    (DIST / "board-view.js").write_text(board, encoding="utf-8", newline="\n")
    (DIST / "board.css").write_text(board_css, encoding="utf-8", newline="\n")
    live = live.replace("__BOARD_TAG__", tag(board)).replace("__BOARD_CSS__", tag(board_css))
    live = live.replace("__WINDOWS_TAG__", tag(windows))
    distant_css = (ROOT / "src/remote.css").read_text(encoding="utf-8")
    distant = lean((ROOT / "src/remote.js").read_text(encoding="utf-8"))
    distant = distant.replace("__XTERM__", XTERM).replace("__WINDOWS_TAG__", tag(windows))
    (DIST / "remote.js").write_text(distant, encoding="utf-8", newline="\n")
    (DIST / "remote.css").write_text(distant_css, encoding="utf-8", newline="\n")
    live = live.replace("__REMOTE_TAG__", tag(distant)).replace("__REMOTE_CSS__", tag(distant_css))
    library = "\n".join(
        [
            (ROOT / "src" / part).read_text(encoding="utf-8")
            for part in ("library-settings.js", "library-storage.js")
        ]
        + [session]
    )
    for mark, text in (
        ("__FILES_PANEL_TAG__", panel),
        ("__FILES_PANEL_CSS__", panel_css),
        ("__WINDOWS_TAG__", windows),
    ):
        library = library.replace(mark, tag(text))
    (DIST / "library-settings.js").write_text(library, encoding="utf-8", newline="\n")
    live = live.replace("__LIBRARY_TAG__", tag(library))
    kb = kb.replace("/*@MARKDOWN@*/", markdown).replace("/*@DIFF@*/", diff)
    kb = lean(kb.replace("__KATEX__", KATEX).replace("__KB_CSS__", tag(kb_css)))
    kb = kb.replace("__COUNCIL_TAG__", tag(council))
    (DIST / "library-view.js").write_text(kb, encoding="utf-8", newline="\n")
    (DIST / "library-view.css").write_text(kb_css, encoding="utf-8", newline="\n")
    live = live.replace("__KB_TAG__", tag(kb))
    (DIST / "group-chat.css").write_text(chat_css, encoding="utf-8", newline="\n")
    live = live.replace("__CHAT_CSS__", tag(chat_css))
    for name, mark in (
        ("side-tools.js", "__SIDE_TAG__"),
        ("side-tools.css", "__SIDE_CSS__"),
        ("desk.js", "__DESK_TAG__"),
        ("desk.css", "__DESK_CSS__"),
    ):
        text = (ROOT / "src" / name).read_text(encoding="utf-8")
        if name == "side-tools.js":
            menus = (ROOT / "src/right-click.js").read_text(encoding="utf-8")
            (DIST / "right-click.js").write_text(menus, encoding="utf-8", newline="\n")
            text = text.replace("__RIGHT_TAG__", tag(menus))
        if name == "desk.js":
            (DIST / "desk-windows.js").write_text(windows, encoding="utf-8", newline="\n")
            text = text.replace("__WINDOWS_TAG__", tag(windows))
            style = (ROOT / "src/agent-quota.css").read_text(encoding="utf-8")
            (DIST / "agent-quota.css").write_text(style, encoding="utf-8", newline="\n")
            quota = "\n".join(
                (ROOT / "src" / part).read_text(encoding="utf-8")
                for part in ("agent-quota-view.js", "agent-quota.js")
            ).replace("__QUOTA_CSS__", tag(style))
            (DIST / "agent-quota-view.js").write_text(quota, encoding="utf-8", newline="\n")
            text = text.replace("__QUOTA_TAG__", tag(quota))
        (DIST / name).write_text(text, encoding="utf-8", newline="\n")
        live = live.replace(mark, tag(text))
    editor = (ROOT / "src/bot-editor.js").read_text(encoding="utf-8")
    controls = "\n" + (ROOT / "src/bot-controls.js").read_text(encoding="utf-8")
    controls += "\n" + (ROOT / "src/agent-quota.js").read_text(encoding="utf-8")
    editor += controls + "\n" + (ROOT / "src/bot-capabilities.js").read_text(encoding="utf-8")
    (DIST / "bot-editor.js").write_text(editor, encoding="utf-8", newline="\n")
    live = live.replace("__BOT_EDITOR_TAG__", tag(editor))
    accounts = (ROOT / "src/model-accounts.js").read_text(encoding="utf-8")
    models = (ROOT / "src/model-settings.js").read_text(encoding="utf-8")
    models = models.replace("./model-accounts.js'", f"./model-accounts.js?v={tag(accounts)}'")
    (DIST / "model-accounts.js").write_text(accounts, encoding="utf-8", newline="\n")
    (DIST / "model-settings.js").write_text(models, encoding="utf-8", newline="\n")
    live = live.replace("__MODEL_SETTINGS_TAG__", tag(models))
    papers_css = (ROOT / "src/papers.css").read_text(encoding="utf-8")
    papers_css = re.sub(r"/\*.*?\*/\s*", "", papers_css, flags=re.S)
    papers = (ROOT / "src/papers.js").read_text(encoding="utf-8")
    papers = papers.replace("__KATEX__", KATEX).replace("__PAPERS_CSS__", tag(papers_css))
    papers = lean(papers)
    (DIST / "papers.js").write_text(papers, encoding="utf-8", newline="\n")
    (DIST / "papers.css").write_text(papers_css, encoding="utf-8", newline="\n")
    live = live.replace("__PAPERS_TAG__", tag(papers))
    shutil.copytree(ROOT / f"vendor/xterm-{XTERM}", DIST / f"xterm-{XTERM}")
    shutil.copytree(ROOT / f"vendor/katex-{KATEX}", DIST / f"katex-{KATEX}")
    shutil.copytree(ROOT / f"vendor/pdfjs-{PDFJS}", DIST / f"pdfjs-{PDFJS}")
    js, learning_prototype = split_learning(js)
    live, learning_live = split_learning(live)
    if not learning_prototype or not learning_live:
        raise SystemExit("missing Studio learning split markers")
    learning_sources = (learning_prototype, learning_live) + tuple(
        (ROOT / "src" / layer).read_text(encoding="utf-8") for layer in learning_layers
    )
    learning = (ROOT / "src/learning-surface.js").read_text(encoding="utf-8")
    learning = learning.replace("/*@LEARNING@*/", "\n".join(learning_sources), 1)
    learning = learning.replace("__VISUAL_TAG__", tag(frame))
    learning_tag = tag(learning)
    (DIST / f"learning-surface-{learning_tag}.js").write_text(
        learning, encoding="utf-8", newline="\n"
    )
    js = js.replace("/*@LIVE@*/", live.replace("__LEARNING_TAG__", learning_tag), 1)
    queue = lean((ROOT / "src/queue-parts.js").read_text(encoding="utf-8"))
    (DIST / "queue-parts.js").write_text(queue, encoding="utf-8", newline="\n")
    js = js.replace("__QUEUE_TAG__", tag(queue))
    level = lean((ROOT / "src/research-level.js").read_text(encoding="utf-8"))
    (DIST / "research-level.js").write_text(level, encoding="utf-8", newline="\n")
    js = js.replace("__LEVEL_TAG__", tag(level))
    weekly = lean((ROOT / "src/weekly-report.js").read_text(encoding="utf-8"))
    (DIST / "weekly-report.js").write_text(weekly, encoding="utf-8", newline="\n")
    js = js.replace("__WEEKLY_TAG__", tag(weekly))
    asking = lean((ROOT / "src/ask.js").read_text(encoding="utf-8"))
    (DIST / "ask.js").write_text(asking, encoding="utf-8", newline="\n")
    js = (
        js.replace("__ASK_TAG__", tag(asking))
        .replace("__MEMORY_TAG__", tag(access))
        .replace("__CONNECTOR_TAG__", tag(connectors))
    )
    (DIST / "app.css").write_text(css, encoding="utf-8")
    (DIST / "app.js").write_text(lean(js), encoding="utf-8")
    (DIST / "boot.js").write_text((ROOT / "boot.js").read_text(encoding="utf-8"), encoding="utf-8")
    boot = (ROOT / "boot.js").read_text(encoding="utf-8")
    body = re.sub(r"<title>.*?</title>\s*", "", body, flags=re.S)
    page = (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<meta name="theme-color" content="#F6F8FD">\n<title>Mantle</title>\n'
        '<link rel="icon" href="/mantle.svg" type="image/svg+xml">\n'
        f'<link rel="stylesheet" href="/studio/app.css?v={tag(css)}">\n'
        f'<script src="/studio/boot.js?v={tag(boot)}"></script>\n'
        "</head>\n<body>\n"
        + body.strip()
        + f'\n<script src="/studio/app.js?v={tag(js)}"></script>\n</body>\n</html>\n'
    )
    body = page
    (DIST / "index.html").write_text(body, encoding="utf-8")
    print("built", sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file()), "bytes")


if __name__ == "__main__":
    main()

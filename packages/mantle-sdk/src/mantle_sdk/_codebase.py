"""Codebase cards and open-source export (m32 §4.17). Standard library only.

    python -m mantle_sdk codebase scan [--path .] [--push] [--repo NAME]
    python -m mantle_sdk codebase export --out ../release [--idea edge-pool] [--license MIT --holder "Lab"]

``scan`` reads the repository with ``ast`` (nothing is imported or executed) and finds what a
newcomer needs before discussing changes: datasets (``Dataset`` subclasses), model architecture
(``nn.Module`` subclasses with their sub-modules and ``forward`` inputs), losses, training entry
points and their command-line flags, configs, dependencies, license, layout. Short excerpts of
the key classes can be shared with the server so bots can read them.

``export`` builds a clean release folder: the entry points plus every repository module they
import, configs (secret-looking values redacted), requirements and license, a README generated
from the card (and optionally the experiment record's results), and EXPORT_REPORT.md listing
anything that still looks private (absolute home paths, internal addresses, key-like strings).
Source files are copied unchanged; nothing is rewritten silently.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    ".hg",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "build",
    "dist",
    "wandb",
    "outputs",
    "runs",
    "checkpoints",
    "ckpt",
    "logs",
    ".idea",
    ".vscode",
}
FRAMEWORKS = {
    "torch": "PyTorch",
    "lightning": "Lightning",
    "pytorch_lightning": "Lightning",
    "tensorflow": "TensorFlow",
    "keras": "Keras",
    "jax": "JAX",
    "flax": "Flax",
    "transformers": "Transformers",
    "torch_geometric": "PyG",
    "dgl": "DGL",
    "timm": "timm",
    "sklearn": "scikit-learn",
    "numpy": "NumPy",
    "mmcv": "MMCV",
    "detectron2": "Detectron2",
}
MODEL_BASES = ("Module", "LightningModule", "PreTrainedModel", "Model", "Layer")
DATA_BASES = ("Dataset", "IterableDataset", "LightningDataModule", "DataModule")
CONFIG_EXT = {".yaml", ".yml", ".json", ".toml", ".cfg", ".ini"}
SECRET_KEY = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|credential|access[_-]?key)")
PRIVATE = [
    (
        re.compile(
            r"(/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+|[A-Z]:\\\\Users\\\\[A-Za-z0-9_.-]+)"
        ),
        "本机绝对路径",
    ),
    (
        re.compile(
            r"https?://(10\.\d+|192\.168\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+|[A-Za-z0-9-]+\.(internal|corp|lan|local))"
        ),
        "内网地址",
    ),
    (
        re.compile(
            r"(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,})"
        ),
        "疑似密钥",
    ),
]
MAX_FILES = 3000
MAX_EXCERPT_LINES = 200


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, timeout=5, check=False
        )  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _files(root: Path) -> list[Path]:
    out: list[Path] = []
    for here, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            out.append(Path(here) / name)
            if len(out) >= MAX_FILES:
                return out
    return out


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return _name(node.func)
    if isinstance(node, ast.Subscript):
        return _name(node.value)
    return ""


def _short(node: ast.expr, limit: int = 70) -> str:
    try:
        text = ast.unparse(node)
    except Exception:  # noqa: BLE001
        return _name(node)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _doc(node: ast.AST) -> str:
    doc = (
        ast.get_docstring(node)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Module))
        else None
    )
    return (doc or "").strip().splitlines()[0][:200] if doc else ""


def _model_parts(cls: ast.ClassDef) -> tuple[list[list[str]], list[str]]:
    subs: list[list[str]] = []
    args: list[str] = []
    for item in cls.body:
        if isinstance(item, ast.FunctionDef) and item.name == "__init__":
            for node in ast.walk(item):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    for target in node.targets:
                        if (
                            isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == "self"
                        ):
                            subs.append([target.attr, _short(node.value)])
        if isinstance(item, ast.FunctionDef) and item.name in ("forward", "call", "__call__"):
            args = [a.arg for a in item.args.args if a.arg != "self"]
    return subs[:30], args


def scan(root: Path, *, excerpts: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    """The card and the excerpts of a repository."""
    root = root.resolve()
    card: dict[str, Any] = {
        "language": "python",
        "frameworks": [],
        "entry": [],
        "datasets": [],
        "models": [],
        "losses": [],
        "configs": [],
        "files": [],
        "deps": [],
        "license": None,
        "tree": [],
        "warnings": [],
    }
    card["commit"] = _git(root, "rev-parse", "HEAD")
    card["branch"] = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    shared: dict[str, Any] = {}
    budget = [0]
    frameworks: set[str] = set()
    card["tree"] = sorted(
        p.name + ("/" if p.is_dir() else "")
        for p in root.iterdir()
        if p.name not in SKIP_DIRS and not p.name.startswith(".")
    )[:60]
    for path in _files(root):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix == ".py":
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(source)
            except (OSError, SyntaxError, ValueError):
                continue
            lines = source.splitlines()
            roles: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = (
                        [a.name for a in node.names]
                        if isinstance(node, ast.Import)
                        else [node.module or ""]
                    )
                    for n in names:
                        top = n.split(".")[0]
                        if top in FRAMEWORKS:
                            frameworks.add(FRAMEWORKS[top])
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    bases = [_name(b).split(".")[-1] for b in node.bases]
                    methods = [b.name for b in node.body if isinstance(b, ast.FunctionDef)]
                    eid = f"{rel}:{node.name}"
                    entry: dict[str, Any] = {
                        "name": node.name,
                        "path": rel,
                        "line": node.lineno,
                        "bases": bases,
                        "doc": _doc(node),
                        "excerpt": eid,
                    }
                    kind = None
                    if any(b.endswith(DATA_BASES) for b in bases) or (
                        node.name.endswith("Dataset") and "__getitem__" in methods
                    ):
                        init = next(
                            (
                                b
                                for b in node.body
                                if isinstance(b, ast.FunctionDef) and b.name == "__init__"
                            ),
                            None,
                        )
                        entry["init_args"] = (
                            [a.arg for a in init.args.args if a.arg != "self"] if init else []
                        )
                        entry["methods"] = [
                            m
                            for m in methods
                            if not m.startswith("_") or m in ("__getitem__", "__len__", "__iter__")
                        ][:20]
                        card["datasets"].append(entry)
                        kind = "dataset"
                    elif any(b in MODEL_BASES or b.endswith("Module") for b in bases):
                        subs, fargs = _model_parts(node)
                        entry["submodules"], entry["forward_args"] = subs, fargs
                        if "loss" in node.name.lower():
                            card["losses"].append(entry)
                            kind = "loss"
                        else:
                            card["models"].append(entry)
                            kind = "model"
                    elif "loss" in node.name.lower():
                        card["losses"].append(entry)
                        kind = "loss"
                    if kind:
                        roles.append(kind)
                        if excerpts and len(shared) < 120 and budget[0] < 460_000:
                            end = getattr(node, "end_lineno", node.lineno) or node.lineno
                            stop = min(end, node.lineno + MAX_EXCERPT_LINES - 1)
                            code = "\n".join(lines[node.lineno - 1 : stop])[:20000]
                            budget[0] += len(code) + 200
                            shared[eid] = {
                                "path": rel,
                                "name": node.name,
                                "start": node.lineno,
                                "end": stop,
                                "code": code,
                            }
                elif isinstance(node, ast.FunctionDef) and "loss" in node.name.lower():
                    card["losses"].append(
                        {
                            "name": node.name,
                            "path": rel,
                            "line": node.lineno,
                            "doc": _doc(node),
                            "args": [a.arg for a in node.args.args],
                        }
                    )
                    roles.append("loss")
            is_main = any(
                isinstance(n, ast.If)
                and "__name__" in ast.unparse(n.test)
                and "__main__" in ast.unparse(n.test)
                for n in tree.body
            )
            flags = [
                c.args[0].value
                for c in ast.walk(tree)
                if isinstance(c, ast.Call)
                and _name(c.func).endswith("add_argument")
                and c.args
                and isinstance(c.args[0], ast.Constant)
                and isinstance(c.args[0].value, str)
            ]
            if is_main:
                low = rel.lower()
                kind = (
                    "train"
                    if "train" in low
                    else "eval"
                    if any(w in low for w in ("eval", "test", "infer", "predict"))
                    else "script"
                )
                card["entry"].append(
                    {"path": rel, "kind": kind, "flags": flags[:40], "doc": _doc(tree)}
                )
                roles.append(kind)
            if roles:
                card["files"].append(
                    {"path": rel, "roles": sorted(set(roles)), "lines": len(lines)}
                )
        elif (
            suffix in CONFIG_EXT
            and path.stat().st_size < 512_000
            and path.name not in ("package.json", "package-lock.json", "tsconfig.json")
        ):
            text = path.read_text(encoding="utf-8", errors="replace")
            keys: list[str] = []
            if suffix == ".json":
                try:
                    data = json.loads(text)
                    keys = list(data)[:40] if isinstance(data, dict) else []
                except ValueError:
                    pass
            else:
                keys = re.findall(r"^([A-Za-z_][\w.-]*)\s*[:=]", text, re.M)[:40]
            if (
                rel.startswith(("config", "configs", "conf", "cfg", "experiments"))
                or "config" in path.name.lower()
                or path.name in ("pyproject.toml", "setup.cfg")
            ):
                card["configs"].append({"path": rel, "keys": keys})
            for key in keys:
                if SECRET_KEY.search(key):
                    card["warnings"].append(
                        {"path": rel, "kind": "配置里有疑似密钥字段", "key": key}
                    )
        elif re.fullmatch(r"requirements.*\.txt", path.name) or path.name in (
            "environment.yml",
            "environment.yaml",
        ):
            card["deps"] += [
                ln.strip()
                for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip() and not ln.startswith("#")
            ][:200]
        elif path.name.upper().startswith(("LICENSE", "COPYING")) and card["license"] is None:
            head = path.read_text(encoding="utf-8", errors="replace")[:600]
            card["license"] = next(
                (
                    name
                    for pat, name in [
                        (r"MIT License", "MIT"),
                        (r"Apache License", "Apache-2.0"),
                        (r"BSD", "BSD"),
                        (r"GNU GENERAL PUBLIC LICENSE", "GPL"),
                        (r"Mozilla Public", "MPL-2.0"),
                    ]
                    if re.search(pat, head)
                ),
                "other",
            )
    card["frameworks"] = sorted(frameworks)
    for key in ("datasets", "models", "losses", "entry", "configs", "files"):
        card[key] = card[key][:80]
    return card, shared


def results_table(record: dict[str, Any]) -> str:
    """Markdown results from an experiment record (``GET /ideas/{id}/record``)."""
    table = record.get("table") or {}
    spec = table.get("spec") or {}
    rows, metrics = spec.get("rows") or [], spec.get("metrics") or []
    if not rows or not metrics:
        return ""
    value: dict[tuple[int, str], float] = {}
    for cell in table.get("cells") or []:
        if isinstance(cell.get("row"), int) and isinstance(cell.get("value"), (int, float)):
            value[(cell["row"], cell.get("metric"))] = float(cell["value"])
    best = table.get("best") or {}
    head = (
        "| 方法 | "
        + " | ".join(
            f"{m.get('label') or m['key']} {'↑' if m.get('goal', 'max') == 'max' else '↓'}"
            for m in metrics
        )
        + " |"
    )
    out = [head, "|" + "---|" * (len(metrics) + 1)]
    for i, r in enumerate(rows):
        cells = []
        for m in metrics:
            v = value.get((i, m["key"]))
            text = "—" if v is None else f"{v:.4g}"
            cells.append(
                f"**{text}**" if v is not None and best.get(m["key"]) == r.get("id") else text
            )
        out.append(f"| {r.get('label') or r.get('id')} | " + " | ".join(cells) + " |")
    return "\n".join(out)


# ------------------------------------------------------------------ export
def _module_file(root: Path, module: str) -> Path | None:
    base = root / Path(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(root: Path, path: Path) -> set[Path]:
    """Repository modules imported by ``path`` (absolute and relative imports)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return set()
    found: set[Path] = set()
    package = path.parent
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                anchor = package
                for _ in range(node.level - 1):
                    anchor = anchor.parent
                mod = (node.module or "").split(".") if node.module else []
                base = anchor.joinpath(*mod) if mod else anchor
                for cand in [base.with_suffix(".py"), base / "__init__.py"] + [
                    base / f"{a.name}.py" for a in node.names
                ]:
                    if cand.is_file() and root in cand.resolve().parents:
                        found.add(cand.resolve())
                continue
            names = [node.module or ""] + [
                f"{node.module}.{a.name}" for a in node.names if node.module
            ]
        for name in names:
            hit = _module_file(root, name)
            if hit is not None:
                found.add(hit.resolve())
    # packages along the way need their __init__.py
    for f in list(found):
        parent = f.parent
        while parent != root and root in parent.parents:
            init = parent / "__init__.py"
            if init.is_file():
                found.add(init.resolve())
            parent = parent.parent
    return found


def _redact_config(text: str, suffix: str) -> str:
    if suffix == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return text

        def walk(v: Any) -> Any:
            if isinstance(v, dict):
                return {
                    k: ("<REDACTED>" if SECRET_KEY.search(str(k)) else walk(x))
                    for k, x in v.items()
                }
            if isinstance(v, list):
                return [walk(x) for x in v]
            return v

        return json.dumps(walk(data), indent=2, ensure_ascii=False) + "\n"
    return re.sub(
        r"(?im)^(\s*[A-Za-z_][\w.-]*(?:token|secret|password|passwd|api[_-]?key|credential|access[_-]?key)[\w.-]*\s*[:=]\s*).+$",
        r"\1<REDACTED>",
        text,
    )


def _readme(card: dict[str, Any], summary: str, results: str, title: str) -> str:
    out = [f"# {title}", ""]
    if summary:
        out += [summary.strip(), ""]
    if card.get("frameworks"):
        out += [f"框架：{'、'.join(card['frameworks'])}", ""]
    if card.get("datasets"):
        out += (
            ["## 数据", ""]
            + [
                f"- `{d['name']}`（`{d['path']}`）{('：' + d['doc']) if d.get('doc') else ''}"
                for d in card["datasets"]
            ]
            + [""]
        )
    if card.get("models"):
        out += ["## 模型结构", ""]
        for m in card["models"]:
            out.append(f"### `{m['name']}`（`{m['path']}`）")
            if m.get("doc"):
                out.append(m["doc"])
            for name, call in m.get("submodules", [])[:20]:
                out.append(f"- `{name}` = `{call}`")
            if m.get("forward_args"):
                out.append(f"- 输入：`forward({', '.join(m['forward_args'])})`")
            out.append("")
    trains = [e for e in card.get("entry", []) if e.get("kind") == "train"] or card.get(
        "entry", []
    )[:1]
    if trains:
        e = trains[0]
        cfg = next(
            (
                c["path"]
                for c in card.get("configs", [])
                if c["path"].endswith((".yaml", ".yml", ".json"))
            ),
            None,
        )
        flag = next(
            (
                f
                for f in e.get("flags", [])
                if f.lstrip("-") in ("cfg", "config", "config_file", "config-file")
            ),
            None,
        )
        cmd = f"python {e['path']}" + (f" {flag} {cfg}" if flag and cfg else "")
        out += ["## 训练", "", "```bash", "pip install -r requirements.txt", cmd, "```", ""]
    if results:
        out += ["## 结果", "", results.strip(), ""]
    out += ["## 许可", "", f"见 `LICENSE`（{card.get('license') or '请补充许可'}）。", ""]
    return "\n".join(out)


MIT = """MIT License

Copyright (c) {year} {holder}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def export(
    root: Path,
    out: Path,
    *,
    card: dict[str, Any] | None = None,
    summary: str = "",
    results: str = "",
    license_name: str | None = None,
    holder: str = "",
    title: str | None = None,
    extra: list[str] | None = None,
) -> dict[str, Any]:
    root, out = root.resolve(), out.resolve()
    if out == root or root in out.parents:
        raise ValueError("export into a folder outside the repository")
    card = card or scan(root, excerpts=False)[0]
    start = [root / e["path"] for e in card.get("entry", [])] + [
        root / x["path"]
        for x in card.get("datasets", []) + card.get("models", []) + card.get("losses", [])
    ]
    keep: set[Path] = set()
    todo = [p.resolve() for p in start if p.is_file()]
    while todo:
        p = todo.pop()
        if p in keep:
            continue
        keep.add(p)
        todo += [q for q in _imports(root, p) if q not in keep]
    for c in card.get("configs", []):
        keep.add((root / c["path"]).resolve())
    for name in os.listdir(root):
        if re.fullmatch(
            r"requirements.*\.txt|environment\.ya?ml|setup\.py|setup\.cfg|pyproject\.toml|LICENSE.*|COPYING.*|NOTICE.*|CITATION.*",
            name,
        ):
            keep.add((root / name).resolve())
    for pattern in extra or []:
        keep |= {p.resolve() for p in root.glob(pattern) if p.is_file()}
    out.mkdir(parents=True, exist_ok=True)
    findings: list[tuple[str, str, int]] = []
    copied: list[str] = []
    for src in sorted(keep):
        if not src.is_file():
            continue
        rel = src.relative_to(root)
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() in CONFIG_EXT:
            dst.write_text(
                _redact_config(
                    src.read_text(encoding="utf-8", errors="replace"), src.suffix.lower()
                ),
                encoding="utf-8",
            )
        else:
            shutil.copy2(src, dst)
        copied.append(rel.as_posix())
        try:
            for no, line in enumerate(
                dst.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                for pat, what in PRIVATE:
                    if pat.search(line):
                        findings.append((rel.as_posix(), what, no))
        except OSError:
            continue
    if license_name and not any(re.match(r"LICENSE|COPYING", c) for c in copied):
        if license_name.upper() == "MIT":
            import datetime as _dt

            (out / "LICENSE").write_text(
                MIT.format(year=_dt.date.today().year, holder=holder or "<copyright holder>"),
                encoding="utf-8",
            )
            copied.append("LICENSE")
            card = {**card, "license": "MIT"}
    if not (out / "README.md").exists() or not (root / "README.md").exists():
        (out / "README.md").write_text(
            _readme(card, summary, results, title or root.name), encoding="utf-8"
        )
        copied.append("README.md")
    report = [
        "# 导出报告",
        "",
        f"来源提交：{card.get('commit') or '未知'}",
        f"共 {len(copied)} 个文件。",
        "",
    ]
    report += (
        ["## 需要检查的地方（未自动修改源代码）", ""]
        + ([f"- `{p}` 第 {n} 行：{w}" for p, w, n in findings[:300]] or ["- 没有发现"])
        + [""]
    )
    report += ["## 包含的文件", ""] + [f"- `{c}`" for c in copied]
    (out / "EXPORT_REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    return {
        "out": str(out),
        "files": copied,
        "findings": [{"path": p, "kind": w, "line": n} for p, w, n in findings],
    }

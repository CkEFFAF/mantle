"""Build v2 declarations from one Python module, without importing it."""

import ast
import json
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import ValidationError

from .manifest import (
    MAX_MANIFEST_BYTES,
    Manifest,
    ManifestError,
    Runtime,
    parse_manifest,
    read_manifest,
    read_regular,
)

_ALLOWED = {
    "records.get": ("records", "kind"),
    "records.put": ("records", "kind"),
    "records.list": ("records", "kind"),
    "tools.invoke": ("tools", "name"),
    "events.subscribe": ("events", "name"),
    "http.fetch": ("network", "url"),
}
_PRIVATE = {"storage.get", "storage.put", "storage.delete"}
_DECORATORS = {"record_schema", "tool", "on_event"}


@dataclass(frozen=True)
class Project:
    manifest: Manifest
    filename: str
    source: bytes


def module_name(manifest: Manifest) -> str:
    module, _, _ = manifest.runtime.entry.partition(":")
    if manifest.runtime.kind != "python" or "." in module:
        raise ManifestError("Build requires one top-level Python module")
    return module + ".py"


def _fail(node: ast.expr | ast.stmt, message: str) -> ManifestError:
    return ManifestError(f"Line {node.lineno}: {message}")


def _string(node: ast.expr) -> str:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        raise _fail(node, "Expected a literal string")
    return node.value


def _requirements(handler: ast.AsyncFunctionDef, *, event: bool) -> set[tuple[str, str]]:
    args = handler.args.posonlyargs + handler.args.args
    if not args:
        raise _fail(handler, "The first argument must be the host context")
    if any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(handler)):
        raise _fail(handler, "Handlers must be coroutines without yield")
    if event:
        if (
            (len(args) < 2 and handler.args.vararg is None)
            or len(args) - len(handler.args.defaults) > 2
            or None in handler.args.kw_defaults
        ):
            raise _fail(handler, "Event handlers must accept (context, event)")
    elif len(handler.args.posonlyargs) > 1:
        raise _fail(handler, "Tool arguments after the context must accept keywords")
    ctx = args[0].arg
    allowed_refs: set[ast.Name] = set()
    required: set[tuple[str, str]] = set()
    for call in ast.walk(handler):
        if not isinstance(call, ast.Call):
            continue
        parts = []
        ref = call.func
        while isinstance(ref, ast.Attribute):
            parts.append(ref.attr)
            ref = ref.value
        if not isinstance(ref, ast.Name) or ref.id != ctx:
            continue
        allowed_refs.add(ref)
        method = ".".join(reversed(parts))
        if method in _PRIVATE:
            continue
        if method in ("memory.recall", "notify"):
            required.add(("tools", method))
            continue
        if method not in _ALLOWED:
            raise _fail(call, "Unsupported context method")
        group, key = _ALLOWED[method]
        values = call.args[:1] + [kw.value for kw in call.keywords if kw.arg == key]
        if len(values) != 1:
            raise _fail(call, "Declare exactly one permission target")
        value = _string(values[0])
        if group == "network":
            Runtime(kind="http", entry=value)
            value = urlsplit(value).netloc
        required.add((group, value))
    for node in ast.walk(handler):
        if isinstance(node, ast.Name) and node.id == ctx and node not in allowed_refs:
            raise _fail(node, "Use direct context calls without aliasing")
    return required


def _declarations(base: Manifest, tree: ast.Module) -> Manifest:
    entry = base.runtime.entry.partition(":")[2]
    imported: set[str] = set()
    model_imported = False
    declarations: dict[str, tuple[ast.Call, ast.stmt]] = {}
    registration: list[str] | None = None
    bound: set[str] = set()
    for stmt in tree.body:
        names: list[str] = []
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [stmt.name]
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            names = [alias.asname or alias.name.partition(".")[0] for alias in stmt.names]
        elif isinstance(stmt, ast.Assign):
            names = [target.id for target in stmt.targets if isinstance(target, ast.Name)]
            if len(names) != 1 or len(stmt.targets) != 1:
                raise _fail(stmt, "Use one name per top-level assignment")
        elif not isinstance(stmt, ast.Expr):
            raise _fail(stmt, "Unsupported top-level Python statement")
        if "*" in names or len(names) != len(set(names)) or bound.intersection(names):
            raise _fail(stmt, "Use distinct module names and explicit imports")
        bound.update(names)
        if isinstance(stmt, ast.ImportFrom) and not stmt.level:
            explicit = {alias.name for alias in stmt.names if not alias.asname}
            if stmt.module == "mantle_plugin":
                imported.update(explicit)
            if stmt.module == "pydantic" and "BaseModel" in explicit:
                model_imported = True
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for d in stmt.decorator_list:
                if (
                    not isinstance(d, ast.Call)
                    or not isinstance(d.func, ast.Name)
                    or d.func.id not in _DECORATORS
                ):
                    continue
                if (
                    registration is not None
                    or stmt.name in declarations
                    or len(stmt.decorator_list) != 1
                    or d.func.id not in imported
                ):
                    raise _fail(stmt, "Use one imported SDK decorator before the plugin entry")
                if d.func.id == "record_schema" and not (
                    model_imported
                    and isinstance(stmt, ast.ClassDef)
                    and len(stmt.bases) == 1
                    and isinstance(stmt.bases[0], ast.Name)
                    and stmt.bases[0].id == "BaseModel"
                ):
                    raise _fail(stmt, "Records must directly inherit pydantic.BaseModel")
                declarations[stmt.name] = (d, stmt)
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == entry for t in stmt.targets
        ):
            call = stmt.value
            if (
                registration is not None
                or len(stmt.targets) != 1
                or not isinstance(call, ast.Call)
                or not isinstance(call.func, ast.Name)
                or call.func.id != "Plugin"
                or "Plugin" not in imported
                or call.keywords
            ):
                raise _fail(stmt, "Expected a single Plugin(...) entry")
            registration = []
            for arg in call.args:
                if (
                    not isinstance(arg, ast.Name)
                    or arg.id not in declarations
                    or arg.id in registration
                ):
                    raise _fail(arg, "Register each decorated definition once")
                registration.append(arg.id)

    if not registration or set(registration) != set(declarations):
        raise ManifestError("Plugin entry must list all decorated definitions exactly once")
    records: list[dict[str, object]] = []
    tools: list[dict[str, object]] = []
    events: set[str] = set()
    required: set[tuple[str, str]] = set()
    for name in registration:
        decorator, item = declarations[name]
        assert isinstance(decorator.func, ast.Name)
        kind = decorator.func.id
        if len(decorator.args) != 1:
            raise _fail(decorator, "Expected a single contribution name")
        public_name = _string(decorator.args[0])
        options = decorator.keywords
        if kind == "record_schema":
            if (
                not isinstance(item, ast.ClassDef)
                or len(options) != 1
                or options[0].arg != "version"
                or not isinstance(options[0].value, ast.Constant)
            ):
                raise _fail(item, "Expected a record class and literal version")
            records.append({"name": public_name, "version": options[0].value.value})
            continue
        if not isinstance(item, ast.AsyncFunctionDef):
            raise _fail(item, "Handlers must be async functions")
        required.update(_requirements(item, event=kind == "on_event"))
        if kind == "tool":
            if len(options) != 1 or options[0].arg != "action_class":
                raise _fail(item, "Expected action_class")
            tools.append({"name": public_name, "action_class": _string(options[0].value)})
        else:
            if options or public_name in events:
                raise _fail(item, "Duplicate or invalid event subscription")
            events.add(public_name)
            required.add(("events", public_name))
    data = base.model_dump(mode="json")
    data["contributes"].update(record_schemas=records, tools=tools)
    manifest = Manifest.model_validate(data)
    requested = manifest.requested()
    for group, target in sorted(required):
        if target not in getattr(requested, group):
            raise ManifestError(f"Missing declaration in permissions.{group}")
    return manifest


def from_source(manifest: Manifest, source: bytes) -> Manifest:
    if len(source) > MAX_MANIFEST_BYTES:
        raise ManifestError("Plugin source exceeds 256 KiB")
    for line in source.splitlines()[:2]:
        coding = re.search(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)", line)
        if coding and coding[1].lower() not in (b"utf8", b"utf-8", b"utf_8"):
            raise ManifestError("Use UTF-8 plugin source")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            tree = ast.parse(source.decode("utf-8"), filename="<plugin>")
            compile(tree, "<plugin>", "exec", dont_inherit=True)
        return _declarations(manifest, tree)
    except ManifestError:
        raise
    except (
        ValueError,
        ValidationError,
        SyntaxError,
        SyntaxWarning,
        OverflowError,
        RecursionError,
        TypeError,
    ):
        raise ManifestError("Invalid Python source or plugin declaration") from None


def build(root: Path, *, check: bool = False) -> Project:
    base = read_manifest(root / "mantle-plugin.toml")
    filename = module_name(base)
    source = read_regular(root / filename, MAX_MANIFEST_BYTES)
    actual = from_source(base, source)
    if check and actual != base:
        raise ManifestError("Manifest does not match the registered contributions")
    return Project(actual, filename, source)


def render(manifest: Manifest) -> bytes:
    data = manifest.model_dump(mode="json")

    def table(fields: dict[str, object]) -> list[str]:
        return [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items()]

    lines = table({k: data[k] for k in ("id", "version", "mantle")})
    for section in ("runtime", "permissions"):
        lines.extend(["", f"[{section}]", *table(data[section])])
    for group, entries in data["contributes"].items():
        for entry in entries:
            lines.extend(["", f"[[contributes.{group}]]", *table(entry)])
    result = ("\n".join(lines) + "\n").encode("utf-8")
    if parse_manifest(result) != manifest:
        raise ManifestError("Generated manifest did not round-trip")
    return result

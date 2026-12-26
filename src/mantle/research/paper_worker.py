"""One paper, one process: ``python -I -m mantle.research.paper_worker <directory>``.

The parent puts ``source`` (a LaTeX archive) and/or ``pdf`` in a private directory. This process
has no credentials, no network code and hard limits on memory, CPU time and file size, because
both formats come from strangers. It writes ``out.json`` and numbered WebP pictures, and prints
progress as ``stage done total`` lines. A failure is a fixed code, never text from the document.
"""

import io
import json
import math
import sys
import traceback
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from PIL import Image

from .paper_blocks import Raw, RawPaper, Unreadable, build, check, clean
from .paper_latex import Files, read_latex, unpack
from .paper_pdf import SCALE, read_pdf

MAX_IMAGES = 60
MAX_TOTAL = 20_000_000
MAX_IMAGE = 2_000_000
WIDTH = 1600
Image.MAX_IMAGE_PIXELS = 80_000_000


def _limits() -> None:
    if sys.platform == "win32":  # Windows development machines have no rlimits.
        return
    try:
        import resource
    except ImportError:
        return
    for kind, value in (
        (resource.RLIMIT_AS, 2_000_000_000),
        (resource.RLIMIT_CPU, 150),
        (resource.RLIMIT_FSIZE, 64_000_000),
        (resource.RLIMIT_CORE, 0),
    ):
        try:
            resource.setrlimit(kind, (value, value))
        except (ValueError, OSError):
            continue


def _say(stage: str, done: int, total: int) -> None:
    print(stage, done, total, flush=True)


def _fault(error: BaseException) -> str:
    """Where the reader broke, for the log: type, file and line, never the message or the text."""
    frames = traceback.extract_tb(error.__traceback__)
    ours = [f for f in frames if "mantle" in Path(f.filename).parts] or frames
    where = f" {Path(ours[-1].filename).name}:{ours[-1].lineno}" if ours else ""
    return f"{type(error).__name__}{where}"


def _open(name: str, data: bytes) -> Image.Image | None:
    try:
        if name.lower().endswith(".pdf") or data[:4] == b"%PDF":
            document = pdfium.PdfDocument(data)
            page = document[0]
            width, height = page.get_size()
            scale = min(WIDTH / max(1, width), 2 * WIDTH / max(1, height), 4)
            drawn: Image.Image = page.render(scale=scale).to_pil()
            return drawn.convert("RGB")
        picture = Image.open(io.BytesIO(data), formats=("PNG", "JPEG"))
        picture.draft("RGB", (WIDTH, 2 * WIDTH))
        if "A" in picture.getbands() or "transparency" in picture.info:
            layer = picture.convert("RGBA")
            white = Image.new("RGBA", layer.size, "white")
            return Image.alpha_composite(white, layer).convert("RGB")
        return picture.convert("RGB")
    except Exception:  # noqa: BLE001 - a picture that cannot be drawn is a missing picture.
        return None


def _shrink(picture: Image.Image, width: int = WIDTH) -> Image.Image:
    picture.thumbnail((width, 2 * WIDTH), Image.Resampling.LANCZOS)
    return picture


def _sheet(parts: list[Image.Image]) -> Image.Image:
    """Panels of one figure on one sheet: side by side while they fit, then a new row."""
    if len(parts) == 1:
        return _shrink(parts[0])
    columns = 2 if len(parts) in (2, 4) else 3 if len(parts) < 10 else 4
    cell = WIDTH // columns
    parts = [_shrink(p, cell - 12) for p in parts]
    rows = [parts[i : i + columns] for i in range(0, len(parts), columns)]
    height = sum(max(p.height for p in row) + 12 for row in rows)
    sheet, y = Image.new("RGB", (WIDTH, height), "white"), 0
    for row in rows:
        tall, x = max(p.height for p in row), (WIDTH - cell * len(row)) // 2
        for p in row:
            sheet.paste(p, (x + (cell - p.width) // 2, y + (tall - p.height) // 2))
            x += cell
        y += tall + 12
    return _shrink(sheet)


class _Pictures:
    def __init__(self, folder: Path) -> None:
        self.folder, self.total = folder, 0
        self.saved: dict[str, dict[str, object]] = {}

    def save(self, picture: Image.Image | None) -> str | None:
        if picture is None or len(self.saved) >= MAX_IMAGES or min(picture.size) < 2:
            return None
        for quality in (86, 70, 50):
            buffer = io.BytesIO()
            picture.save(buffer, "WEBP", quality=quality, method=4)
            if buffer.tell() <= MAX_IMAGE:
                break
            picture = _shrink(picture, picture.width * 3 // 4)
        data = buffer.getvalue()
        if len(data) > MAX_IMAGE or self.total + len(data) > MAX_TOTAL:
            return None
        self.total += len(data)
        key = str(len(self.saved))
        (self.folder / f"{key}.webp").write_bytes(data)
        self.saved[key] = {"width": picture.width, "height": picture.height}
        return key


def _latex(files: Files, pictures: _Pictures) -> RawPaper:
    paper = read_latex(files)
    check(build(paper))
    drawn = [x for x in paper.items if x.image]
    for n, item in enumerate(drawn, 1):
        parts = []
        for name in (item.image or "").split("\n")[:12]:
            picture = _open(name, files.get(name, b""))
            if picture is not None:
                parts.append(picture)
        try:
            item.image = pictures.save(_sheet(parts)) if parts else None
        except Exception:  # noqa: BLE001 - the text is worth more than one figure.
            item.image = None
        if item.image is None:
            item.confidence = min(item.confidence, 0.5)
        _say("structure", n, len(drawn))
    return paper


def _pdf(
    data: bytes, pictures: _Pictures, want: set[tuple[str, str]] | None
) -> tuple[RawPaper, list[int]]:
    """Read the PDF. ``want`` limits the pictures cut from it to these (kind, number) pairs."""
    paper, reader = read_pdf(data, lambda done, total: _say("extract", done, total))
    if want is None:
        check(build(paper))
    cuts = [x for x in paper.items if x.image]
    # Figures and tables first: when the picture limit is reached, formulas keep their text.
    cuts.sort(key=lambda x: x.kind == "equation")
    for n, item in enumerate(cuts, 1):
        number, box = reader.images[item.image or ""]
        item.image = None
        if want is not None and (item.kind, item.number or "") not in want:
            continue
        try:
            page = reader.pdf[number - 1]
            width, height = page.get_size()
            crop = (max(0, box[0]), max(0, height - box[3]), max(0, width - box[2]), max(0, box[1]))
            picture = page.render(scale=SCALE, crop=crop).to_pil().convert("RGB")
            item.image = pictures.save(_shrink(picture))
        except Exception:  # noqa: BLE001 - the text is worth more than one figure.
            continue
        _say("structure", n, len(cuts))
    return paper, reader.skipped


def _merge(paper: RawPaper, pdf: RawPaper) -> None:
    """LaTeX decides the text; the PDF adds page numbers and drawings TeX would have made."""
    paper.page_count = pdf.page_count
    cut = {(x.kind, x.number): x for x in pdf.items if x.number}
    pages: list[tuple[int, str]] = []
    for x in pdf.items:
        if x.page and x.text:
            pages.append((x.page, "".join(c for c in x.text.lower() if c.isalpha())))
    at = 0
    for item in paper.items:
        twin = cut.get((item.kind, item.number)) if item.number else None
        if twin is not None:
            item.page, item.bbox = twin.page, twin.bbox
            if item.image is None and twin.image is not None and not (item.cells or item.latex):
                item.image, item.confidence = twin.image, 0.8
        elif item.kind in ("para", "heading", "footnote", "reference"):
            key = "".join(c for c in item.text.split("$")[0].lower() if c.isalpha())[:36]
            if len(key) >= 8:
                for n in range(at, min(len(pages), at + 60)):
                    if key in pages[n][1]:
                        item.page, at = pages[n][0], n
                        break
    last = None
    for item in paper.items:
        last = item.page or last
        item.page = item.page or last


def run(folder: Path) -> dict[str, object]:
    source, pdf = folder / "source", folder / "pdf"
    pictures, faults = _Pictures(folder), list[str]()
    attempts: list[dict[str, object]] = []
    paper: RawPaper | None = None
    code = "no_source"
    _say("extract", 0, 1)
    if source.is_file():
        try:
            paper = _latex(unpack(source.read_bytes()), pictures)
            attempts.append({"route": "latex", "result": "ok"})
        except Unreadable as error:
            code = str(error)
            attempts.append({"route": "latex", "result": code})
        except Exception as error:  # noqa: BLE001 - the PDF may still be readable.
            code = "internal"
            attempts.append({"route": "latex", "result": code})
            faults.append(_fault(error))
    if paper is None:
        pictures = _Pictures(folder)
    if pdf.is_file():
        want: set[tuple[str, str]] | None = None
        if paper is not None:
            want = {
                (x.kind, x.number)
                for x in paper.items
                if x.number and x.image is None and not x.cells and not x.latex
            }
        try:
            second, skipped = _pdf(pdf.read_bytes(), pictures, want)
            if paper is None:
                paper = second
                done: dict[str, object] = {"route": "pdf_layout", "result": "ok"}
                attempts.append({**done, "skipped_pages": skipped} if skipped else done)
            else:
                _merge(paper, second)
        except Unreadable as error:
            if paper is None:
                code = str(error)
                attempts.append({"route": "pdf_layout", "result": code})
        except Exception as error:  # noqa: BLE001 - a failure here must not lose the LaTeX text.
            faults.append(_fault(error))
            if paper is None:
                code = "internal"
                attempts.append({"route": "pdf_layout", "result": code})
    if paper is None:
        return {"error": code, "attempts": attempts, "faults": faults}
    return {
        "attempts": attempts,
        "faults": faults,
        "parser": paper.parser,
        "title": paper.title,
        "authors": paper.authors,
        "page_count": paper.page_count,
        "items": [asdict(x) for x in paper.items],
        "images": pictures.saved,
    }


def _box(value: list[float] | None) -> tuple[float, float, float, float] | None:
    if not value or len(value) != 4 or not all(map(math.isfinite, value)):
        return None
    return value[0], value[1], value[2], value[3]


def load(data: Mapping[str, object]) -> RawPaper:
    """Rebuild the raw paper in the parent; ``build`` validates every anchor and length again."""
    items = data["items"]
    assert isinstance(items, list)
    pieces = [Raw(**{**x, "bbox": _box(x["bbox"])}) for x in items]
    count = data.get("page_count")
    return RawPaper(
        data["parser"],  # type: ignore[arg-type]
        str(data.get("title") or ""),
        [str(a)[:200] for a in data.get("authors") or ()],  # type: ignore[attr-defined]
        pieces,
        count if isinstance(count, int) else None,
    )


def main() -> None:
    _limits()
    folder = Path(sys.argv[1])
    try:
        out = json.dumps(clean(run(folder)), ensure_ascii=False).encode()
    except Exception as error:  # noqa: BLE001 - say where it broke instead of dying silently.
        out = json.dumps({"error": "internal", "faults": [_fault(error)]}).encode()
    (folder / "out.json").write_bytes(out)


if __name__ == "__main__":
    main()

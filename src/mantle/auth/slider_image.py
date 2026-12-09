"""Render the first-party account challenge without external assets."""

from base64 import b64encode
from io import BytesIO
from random import Random

from PIL import Image, ImageDraw, ImageOps

WIDTH = 320
HEIGHT = 160
PIECE_WIDTH = 44


def _png(image: Image.Image) -> str:
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        return b64encode(buffer.getvalue()).decode("ascii")


def render_slider(x: int, y: int, seed: int) -> tuple[str, str]:
    """Return a background with a cutout and a transparent piece, both as PNGs."""
    rng = Random(seed)
    size = (WIDTH, HEIGHT)
    gradient = Image.linear_gradient("L").rotate(90).resize(size)
    light = tuple(rng.randrange(130, 240) for _ in range(3))
    dark = tuple(rng.randrange(35, 115) for _ in range(3))
    background = ImageOps.colorize(gradient, dark, light)
    drawing = ImageDraw.Draw(background)
    for _ in range(16):
        left, top = rng.randrange(WIDTH), rng.randrange(HEIGHT)
        length = rng.randrange(10, 70)
        fill = tuple(rng.randrange(70, 210) for _ in range(3))
        bounds = (left, top, left + length, top + length)
        if rng.randrange(2):
            drawing.ellipse(bounds, fill=fill)
        else:
            drawing.rectangle(bounds, fill=fill)
    noise = Image.effect_noise(size, 24).convert("RGB")
    background = Image.blend(background, noise, 0.14)

    mask = Image.new("L", (PIECE_WIDTH, PIECE_WIDTH), 0)
    outline = ImageDraw.Draw(mask)
    outline.rectangle((4, 7, 34, 39), fill=255)
    outline.ellipse((14, 0, 27, 14), fill=255)
    outline.ellipse((28, 16, 43, 30), fill=255)
    outline.ellipse((0, 17, 11, 30), fill=0)
    piece = background.crop((x, y, x + PIECE_WIDTH, y + PIECE_WIDTH)).convert("RGBA")
    piece.putalpha(mask)
    shade = Image.new("RGB", mask.size, (17, 23, 35))
    background.paste(shade, (x, y), mask.point(lambda value: value * 3 // 4))
    return _png(background), _png(piece)

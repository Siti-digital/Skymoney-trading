"""Draws the app icon: three candles stepping up."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle((32, 32, S - 32, S - 32), 200, fill="#101312")
for x, wick, body, color in ((250, (470, 850), (560, 780), "#d9583f"), (512, (330, 740), (410, 660), "#2f9e78"), (774, (170, 600), (240, 520), "#d6a648")):
    d.rounded_rectangle((x - 13, *[wick[0]], x + 13, wick[1]), 13, fill=color)
    d.rounded_rectangle((x - 75, body[0], x + 75, body[1]), 22, fill=color)
here = Path(__file__).parent
im.resize((256, 256), Image.LANCZOS).save(here / "skymoney.png")
im.save(here / "skymoney.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])

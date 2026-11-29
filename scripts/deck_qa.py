"""Render a generated deck through PowerPoint and lay its slides out on a contact sheet.

This is the visual half of deck QA. Validation upstream proves a deck has the right
structure; it cannot prove the slides look right. Text that overflows its box, an
image squashed out of proportion, a diagram whose labels collide: those exist only in
the rendered output, so this renders the real thing and puts every slide on one sheet
for a person (or a reviewing model) to inspect.

It also runs a cheap automatic check that needs no judgement: any slide whose
rendered pixels touch the outer edge band of the slide almost certainly has content
running off it.

Usage:
    python scripts/deck_qa.py <deck.pptx> <output-dir> [--columns 4]
"""
import argparse
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent


def render(deck: Path, out: Path, width: int = 1600) -> list[Path]:
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(HERE / "render_deck.ps1"), "-Deck", str(deck), "-Out", str(out),
         "-Width", str(width)],
        check=True, capture_output=True, text=True,
    )
    return sorted(out.glob("slide-*.png"))


def edge_contact(image: Image.Image, band: int = 6, background_tolerance: int = 18) -> bool:
    """True when non-background pixels reach the outermost `band` pixels of the slide.

    A full-bleed background colour is not content, so the background is sampled from
    the corner and only pixels clearly different from it count.
    """
    rgb = image.convert("RGB")
    w, h = rgb.size
    bg = rgb.getpixel((2, 2))

    def differs(px):
        return any(abs(a - b) > background_tolerance for a, b in zip(px, bg))

    strips = [(0, 0, w, band), (0, h - band, w, h), (0, 0, band, h), (w - band, 0, w, h)]
    for box in strips:
        region = rgb.crop(box)
        hits = sum(1 for px in region.getdata() if differs(px))
        if hits > 0.02 * region.size[0] * region.size[1]:
            return True
    return False


def contact_sheet(slides: list[Path], destination: Path, columns: int = 4,
                  thumb_width: int = 640) -> Path:
    thumbs = []
    for path in slides:
        img = Image.open(path).convert("RGB")
        ratio = thumb_width / img.width
        thumbs.append(img.resize((thumb_width, int(img.height * ratio)), Image.LANCZOS))
    th = thumbs[0].height
    gap, label = 18, 28
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * (thumb_width + gap) + gap,
                              rows * (th + gap + label) + gap), (60, 64, 70))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for index, thumb in enumerate(thumbs):
        r, c = divmod(index, columns)
        x = gap + c * (thumb_width + gap)
        y = gap + r * (th + gap + label)
        draw.text((x, y), f"{index + 1}", fill=(230, 230, 230), font=font)
        sheet.paste(thumb, (x, y + label))
    sheet.save(destination)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("deck", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--columns", type=int, default=4)
    args = parser.parse_args()

    slides = render(args.deck.resolve(), args.out.resolve())
    if not slides:
        print("PowerPoint exported no slides", file=sys.stderr)
        return 1
    sheet = contact_sheet(slides, args.out / "contact-sheet.png", args.columns)
    flagged = [p.name for p in slides if edge_contact(Image.open(p))]
    print(f"slides: {len(slides)}")
    print(f"contact sheet: {sheet}")
    print(f"edge contact (possible overflow): {flagged or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

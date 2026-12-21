"""Compose eight existing motion-comic panels into private, reusable manga pages."""

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

INK = "#101e2b"
GOLD = "#ffbf34"
PAPER = "#fff7e4"
WIDTH = 2048
CELL = 512
HEIGHT = 910


def font(size):
    for face in (
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(face, size)
        except OSError:
            continue
    raise RuntimeError("Install a bold TrueType font for manga pages")


def fit(text, width, height, maximum=34):
    for size in range(maximum, 15, -1):
        face = font(size)
        lines = []
        for word in text.split():
            if face.getlength(word) > width:
                break
            if not lines or face.getlength(lines[-1] + " " + word) > width:
                lines.append(word)
            else:
                lines[-1] += " " + word
        else:
            if lines and len(lines) * (size + 8) <= height:
                return lines, face
    raise ValueError("Caption cannot fit without clipping")


def jpeg(image):
    buf = BytesIO()
    image.save(buf, "JPEG", quality=90, optimize=True)
    return buf.getvalue()


def compose(title, n, story, panels):
    if len(panels) != 8 or len(story["lines"]) != 8:
        raise ValueError("A comic page needs eight panels and eight lines")
    grid = Image.new("RGB", (WIDTH, 2 * HEIGHT), INK)
    page = Image.new("RGB", (WIDTH, 2460), INK)
    d = ImageDraw.Draw(page)
    d.rectangle((0, 0, WIDTH, 12), fill=GOLD)
    d.text(
        (30, 28),
        "ZINKER   /   ORIGINALS      +      " + title.upper(),
        font=font(28),
        fill=GOLD,
    )
    heading, face = fit(story["title"], 1670, 88, 76)
    d.multiline_text((26, 69), "\n".join(heading), font=face, fill=PAPER, spacing=4)
    d.polygon([(1770, 12), (2048, 12), (2048, 144), (1724, 144)], fill=GOLD)
    d.text((1895, 78), f"#{n:02}", font=font(72), fill=INK, anchor="mm")
    for i, (raw, caption) in enumerate(zip(panels, story["lines"], strict=True)):
        x = i % 4 * CELL
        y = i // 4 * HEIGHT
        top = 170 + i // 4 * 1140
        with Image.open(BytesIO(raw)) as source:
            if source.width >= source.height:
                raise ValueError("Expected a vertical panel")
            # Keep the complete shot, filling any narrow margins in ink.
            tile = ImageOps.contain(
                source.convert("RGB"), (CELL - 8, HEIGHT - 8), Image.Resampling.LANCZOS
            )
            left = x + (CELL - tile.width) // 2
            inset = (HEIGHT - tile.height) // 2
            grid.paste(tile, (left, y + inset))
            page.paste(tile, (left, top + inset))
        d.rectangle(
            (x + 4, top + HEIGHT, x + CELL - 5, top + 1125),
            fill=PAPER if i < 7 else GOLD,
        )
        lines, face = fit(caption, CELL - 46, 194)
        d.multiline_text(
            (x + 22, top + HEIGHT + 12),
            "\n".join(lines),
            font=face,
            fill=INK,
            spacing=6,
        )
    return jpeg(grid), jpeg(page)


def panel_paths(n):
    ext = "png" if n == 1 else "jpg"
    return [f"e{n:03}/p{i}.{ext}" for i in range(8)]


def ensure_page(vault, season, n, story, panels=None):
    base = f"e{n:03}/"
    marker = base + "comic.json"
    saved = vault.read(marker)
    if saved:
        return saved
    paths = panel_paths(n)
    if panels is None:
        panels = [vault.get(key) for key in paths]
    if not all(panels):
        raise RuntimeError("Missing stored illustration")
    grid, page = compose(season["title"], n, story, panels)
    # The original pilot sheet is already archived at its original resolution.
    art = "storyboard.png" if n == 1 else base + "grid.jpg"
    if n == 1:
        grid = vault.get(art)
        if not grid:
            raise RuntimeError("Missing original pilot sheet")
    else:
        vault.put(art, grid, replace=True)
    vault.put(base + "page.jpg", page, replace=True)
    entry = dict(
        number=n,
        title=story["title"],
        grid=art,
        page=base + "page.jpg",
        panels=paths,
        sha256=hashlib.sha256(page).hexdigest(),
        grid_sha256=hashlib.sha256(grid).hexdigest(),
    )
    vault.put(marker, entry)
    return entry


def sync(vault, season, rows, closed=()):
    """Append published episodes. Recover missing pages without changing upload state."""
    from zinker.manga.season import read_story, validate

    index = "published/comic.json"
    pages = vault.read(index, [])
    if len(pages) > len(rows):
        raise ValueError("Publication history is shorter than the stored collection")
    for n, row in enumerate(rows, 1):
        if row["number"] != n or row["key"] != f"e{n:03}" or not row.get("video"):
            raise ValueError("Missing or out-of-sequence publication")
        if n <= len(pages):
            if pages[n - 1]["number"] != n:
                raise ValueError("Invalid stored order")
            continue
        story = validate(read_story(vault, n))
        page = ensure_page(vault, season, n, story)
        if page["number"] != n:
            raise ValueError("Wrong episode in comic index")
        pages.append(page)
        vault.put(index, pages, replace=True)
    for i, week in enumerate(closed, 1):
        path = f"part{i:02}/comic.json"
        entries = [pages[row["number"] - 1] for row in week]
        if vault.read(path) != entries:
            vault.put(path, entries, replace=True)
    return pages


def export(vault, pages, output, clean=False):
    # Stored JPEG and PNG streams are already compressed. A CBZ only adds the index.
    field = "grid" if clean else "page"
    digest = "grid_sha256" if clean else "sha256"
    temp = output.with_suffix(".cbz.tmp")
    with ZipFile(temp, "w") as archive:
        for page in pages:
            key = page[field]
            data = vault.get(key)
            if not data or hashlib.sha256(data).hexdigest() != page[digest]:
                raise ValueError("Invalid page in Supabase")
            archive.writestr(f"{page['number']:03}" + Path(key).suffix, data)
    temp.replace(output)


def main():
    from zinker.manga.storage import connect

    parser = argparse.ArgumentParser()
    parser.add_argument("--export", type=Path)
    parser.add_argument("--clean", action="store_true")
    args = parser.parse_args()
    vault = connect()
    season = vault.read("season.json")
    rows = vault.read("progress.json")["episodes"]
    pages = sync(vault, season, rows)
    if not pages:
        raise ValueError("No published manga yet")
    if args.export:
        if args.export.suffix.lower() != ".cbz":
            parser.error("Use a .cbz filename")
        export(vault, pages, args.export, args.clean)
    print("Verified comic inventory", len(pages))


if __name__ == "__main__":
    main()

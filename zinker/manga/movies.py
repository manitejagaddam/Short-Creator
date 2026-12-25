"""Landscape comic strips from existing panels, narration and captions. No AI calls."""

import subprocess

from core.long_helpers import verify_16x9_video
from zinker.manga.render import duration


def assemble(vault, folder, rows):
    pieces = []
    chapters = ["Zinker Originals • The Last Bench Genius", ""]
    elapsed = 0
    for row in rows:
        key = row["key"]
        target = folder / (key + ".mp4")
        # One immutable, playable landscape segment per episode. Every edition
        # reuses this ordered set, including the complete season.
        archive_key = key + "/landscape.mp4"
        existing = vault.get(archive_key)
        if existing:
            target.write_bytes(existing)
        else:
            src = folder / "source.mp4"
            short_bytes = vault.get(key + "/short.mp4")
            if short_bytes is None:
                raise RuntimeError(f"Missing short video in vault: {key}/short.mp4")
            src.write_bytes(short_bytes)
            panels = []
            for i in (0, 1):
                ext = "png" if row["number"] == 1 else "jpg"
                panel_key = f"{key}/p{i}.{ext}"
                panel_bytes = vault.get(panel_key)
                if panel_bytes is None:
                    raise RuntimeError(f"Missing panel artwork in vault: {panel_key}")
                p = folder / f"side{i}.{ext}"
                p.write_bytes(panel_bytes)
                panels.extend(["-i", str(p)])
            layout = (
                "[0:v]scale=-2:1080,setsar=1,pad=1920:1080:(ow-iw)/2:0:color=0x131c2e[c];"
                "[1:v]scale=640:1080:force_original_aspect_ratio=increase,crop=640:1080,eq=brightness=-0.17[l];"
                "[2:v]scale=640:1080:force_original_aspect_ratio=increase,crop=640:1080,eq=brightness=-0.17[r];"
                "[c][l]overlay=0:0[cl];[cl][r]overlay=1280:0,format=yuv420p[v]"
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(src),
                    *panels,
                    "-filter_complex",
                    layout,
                    "-map",
                    "[v]",
                    "-map",
                    "0:a:0",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "22",
                    "-maxrate",
                    "680k",
                    "-bufsize",
                    "1500k",
                    "-c:a",
                    "copy",
                    str(target),
                ],
                check=True,
            )
            length = duration(src)
            ok, why = verify_16x9_video(
                target,
                duration_range=(length - 0.5, length + 0.5),
                allowed_resolutions=((1920, 1080),),
            )
            if not ok:
                raise ValueError(why)
            vault.put(archive_key, target.read_bytes())
        minutes, sec = divmod(int(elapsed), 60)
        chapters.append(f"{minutes:02}:{sec:02} {row['title']}")
        elapsed += duration(target)
        pieces.append(target)
    manifest = folder / "order.txt"
    manifest.write_text("".join(f"file '{p.name}'\n" for p in pieces), encoding="utf8")
    movie = folder / "movie.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            str(manifest),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(movie),
        ],
        check=True,
    )
    ok, why = verify_16x9_video(
        movie,
        duration_range=(elapsed - 2, elapsed + 2),
        allowed_resolutions=((1920, 1080),),
    )
    if not ok:
        raise ValueError(why)
    return movie, "\n".join(chapters)[:4900]

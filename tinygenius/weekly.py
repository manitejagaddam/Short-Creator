"""Sunday editions and a resumable, size-bounded Cloudinary master per book."""

import datetime as dt
import hashlib
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from core.publishing.hashtags import tagged_title
from core.shared.youtube_core import clip_description
from core.shared.ai_quota import workload
from core.shared.cloudinary_client import (
    delete_from_cloudinary,
    parse_cloudinary_url,
    upload_to_cloudinary,
)
from core.shared.util import atomic_write_json
from tinygenius import compilations as films
from tinygenius.devotional_series import chapter
from tinygenius.story_library import morning, playlist

IST = ZoneInfo("Asia/Kolkata")
LIMIT = 90_000_000
PREFIX = "tiny_genius/library/"


def airdate(ep):
    stamp = (
        ep.get("youtube_scheduled_at")
        or ep.get("youtube_uploaded_at")
        or ep.get("last_uploaded_at")
        or ep["scheduled_date"]
    )
    when = dt.datetime.fromisoformat(stamp)
    return (when.astimezone(IST) if when.tzinfo else when).date()


def groups(episodes, today):
    books = {}
    for ep in episodes:
        if not morning(ep) or not ep.get("youtube_url") or airdate(ep) > today:
            continue
        item = chapter(ep)
        group = books.setdefault(item["arc"], {})
        if item["position"] in group:
            raise ValueError("Duplicate serial position")
        group[item["position"]] = ep
    for key, group in books.items():
        parts = []
        seen = set()
        for n in range(1, len(group) + 1):
            if n not in group:
                break
            ep = group[n]
            if ep["youtube_url"] in seen:
                raise ValueError("Duplicate serial receipt")
            seen.add(ep["youtube_url"])
            day = airdate(ep)
            sunday = day + dt.timedelta(days=6 - day.weekday())
            if sunday > today:
                break
            if not parts or parts[-1][0] != sunday:
                parts.append((sunday, []))
            parts[-1][1].append(ep)
        if parts:
            yield key, [part for _, part in parts]


def verify(path, seconds):
    ok, reason = films.lh.verify_16x9_video(
        path,
        duration_range=(seconds - 2, seconds + 2),
        allowed_resolutions=((1920, 1080),),
    )
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(asset, path, cloud):
    url = urlsplit(asset["url"])
    if (
        url.hostname != "res.cloudinary.com"
        or not url.path.startswith("/" + cloud["cloud_name"] + "/video/upload/")
        or not url.path.endswith("/" + asset["id"] + ".mp4")
    ):
        raise ValueError("Unexpected archive origin")
    films.fetch_clip(
        {
            "series_cloudinary_url": asset["url"],
            "topic_reference": {"chapter": {"index": asset["id"]}},
        },
        path,
        None,
    )
    if digest(path) != asset["sha256"]:
        raise ValueError("Archive checksum mismatch")
    verify(path, asset["seconds"])
    return path


def extend(book, key, clips, cloud, folder):
    # Repack only the last section. Earlier sealed sections never need re-encoding.
    assets = list(book.get("assets", []))
    retired = []
    if assets and assets[-1]["bytes"] + clips[0][0].stat().st_size < LIMIT:
        tail = assets.pop()
        clips = [(download(tail, folder / "tail.mp4", cloud), tail["seconds"])] + clips
        retired.append(tail["id"])
    batches = []
    size = 0
    for path, seconds in clips:
        length = path.stat().st_size
        if not batches or size + length > LIMIT:
            batches.append([])
            size = 0
        batches[-1].append((path, seconds))
        size += length
    changed = []
    for i, batch in enumerate(batches):
        output = folder / f"section{i}.mp4"
        films.assemble([p for p, _ in batch], output)
        duration = sum(t for _, t in batch)
        verify(output, duration)
        checksum = digest(output)
        pid = f"{PREFIX}{key}/{checksum}"
        url, returned = upload_to_cloudinary(output, cloud, public_id=pid)
        if returned != pid:
            raise ValueError("Cloudinary returned wrong asset")
        asset = dict(
            url=url,
            id=pid,
            sha256=checksum,
            seconds=duration,
            bytes=output.stat().st_size,
        )
        download(asset, folder / "checked.mp4", cloud)
        assets.append(asset)
        changed.append(pid)
    return dict(assets=assets, retired=retired, verify_ids=changed)


def cleanup(book, key, rows, cloud, folder):
    # Only called on a later invocation, after persistence of the new receipt.
    pending = book.get("cleanup")
    if not pending:
        return False
    if not book["parts"][-1].get("youtube_url"):
        raise ValueError("Missing weekly publication")
    assets = {a["id"]: a for a in book["assets"]}
    if not book["verify_ids"]:
        raise ValueError("Missing archive receipt")
    if any(rows[i].get("status") != "uploaded" for i in pending):
        raise ValueError("Retaining library clips until platform uploads finish")
    for pid in book["verify_ids"]:
        download(assets[pid], folder / "checked.mp4", cloud)
    targets = []
    for ep_id in pending:
        ep = rows[ep_id]
        item = chapter(ep)
        expected = f"tiny_genius/series/chapter_{item['index']:04d}/ep_{ep_id}"
        if (
            not morning(ep)
            or item["arc"] != key
            or ep_id not in book["parts"][-1]["source_ids"]
            or not ep.get("youtube_url")
        ):
            raise ValueError("Archive membership changed")
        url = ep.get("series_cloudinary_url")
        if not url:
            continue
        if book["parts"][-1]["source_urls"].get(str(ep_id)) != url:
            raise ValueError("Source was replaced after compilation")
        # Relay cleanup can clear the redundant public ID. Recover identity
        # only from the exact URL saved with the published, verified master.
        source = urlsplit(url)
        public_id = ep.get("cloudinary_public_id")
        prefix = "/" + cloud["cloud_name"] + "/video/upload/"
        if (
            (public_id and public_id != expected)
            or (not public_id and not ep.get("instagram_url"))
            or source.scheme != "https"
            or source.netloc != "res.cloudinary.com"
            or not source.path.startswith(prefix)
            or not re.fullmatch(r"(?:v[0-9]+/)?" + re.escape(expected) + r"\.mp4", source.path[len(prefix):])
        ):
            raise ValueError("Unexpected source ID")
        targets.append((ep, expected))
    for pid in book["retired"]:
        if pid in assets or not pid.startswith(PREFIX + key + "/"):
            raise ValueError("Refusing to delete current or unrelated archive")
        targets.append((None, pid))
    for ep, pid in targets:
        if not delete_from_cloudinary(pid, cloud):
            raise RuntimeError("Archive cleanup will retry")
        if ep:
            if ep.get("storage_video_url") == ep["series_cloudinary_url"]:
                ep.pop("storage_video_url")
            ep.pop("series_cloudinary_url")
            ep.pop("cloudinary_public_id", None)
            ep["archived_in"] = key
    book.update(cleanup=[], retired=[], verify_ids=[])
    return True


def capacity(runner):
    return runner.quota.can_upload() and runner.quota.can_spend(
        films.COST, reserve=films.COST + films.COST_TABLE["thumbnail"]
    )


@workload("series")
def backdrop(runner, ep, path):
    try:
        from tinygenius.visual_fetcher import generate_cloudflare_scene_image

        ledger = runner.plugin.get_cloudflare_ledger()
        if ledger.reserve_image(label="weekly", reserve_images=2):
            scene = {
                "visual_prompt": "Wide landscape background only, no people or text. Place scenery at left and right, centre hidden. Indian devotional storybook setting for "
                + ep["topic_reference"]["angle"]
            }
            if generate_cloudflare_scene_image(
                ep, scene, path, aspect="16:9", on_quota_exhausted=ledger.mark_exhausted
            ):
                return path
    except Exception as exc:
        print("::warning::Landscape background unavailable", type(exc).__name__)
    return None


def publish(runner, entry, save, path, title, rows, seconds):
    if entry.get("youtube_url"):
        return
    verify(path, sum(seconds))
    item = chapter(rows[0])
    lines = [title, "", "Bhagavata Purana • " + item["deity"]]
    elapsed = 0
    for ep, duration in zip(rows, seconds, strict=True):
        minutes, sec = divmod(int(elapsed), 60)
        ch = chapter(ep)
        lines.append(
            f"{minutes:02}:{sec:02} SB {ch['canto']}.{ch['source_chapter']} · {ch['segment']}"
        )
        elapsed += duration
    lines.append(f"https://vedabase.io/en/library/sb/{item['canto']}/")
    entry.update(
        title=title,
        source_ids=[ep["episode_id"] for ep in rows],
        dedicated_playlist=playlist(item, True),
    )
    topic = "#KrishnaLeela" if "krishna" in item["deity"].lower() else "#BhagavataPurana"
    tail = "#BhagavataPurana #TeluguStories #TeluguDevotional #BhaktiStories #TinyGeniusTelugu #TeluguKids"
    if topic == "#KrishnaLeela":
        tail += " #SriKrishna #KrishnaLeela"
    result = films.guarded(
        runner, entry, "youtube", save, runner.yt.upload_long_video, long=True
    )(
        video_path=path,
        title=tagged_title(title, topic),
        description=clip_description("\n".join(lines), suffix=tail),
        tags=["Telugu stories", item["deity"], "Bhagavata Purana"],
        made_for_kids=runner.cfg.made_for_kids,
        auto_comment=False,
        hashtag_suffix="",
    )
    entry.update(
        youtube_url=result.get("url")
        or "https://www.youtube.com/watch?v=" + result["video_id"],
        uploaded_at=runner.now().isoformat(),
    )
    save()


def run_library(runner, folder):
    state = runner.load_episodes()
    episodes = state["episodes"]
    if not runner.cfg.has_target("yt"):
        return
    path = runner.cfg.paths.data_dir / "library_archive.json"
    archive = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    def save():
        atomic_write_json(path, archive)

    rows = {ep["episode_id"]: ep for ep in episodes}
    for key, weeks in groups(episodes, runner.now().date()):
        book = archive.setdefault(key, dict(parts=[]))
        if book.get("complete", {}).get("youtube_url") and not book.get("cleanup"):
            continue
        count = len(book["parts"])
        for entry, week in zip(book["parts"], weeks):
            if entry["source_ids"] != [ep["episode_id"] for ep in week]:
                raise ValueError("Published week changed")
        if count > len(weeks):
            raise ValueError("Missing weekly sources")
        cloud = parse_cloudinary_url(runner.cfg.setting("CLOUDINARY_URL", ""))
        try:
            if cleanup(book, key, rows, cloud, folder):
                runner.save_episodes(state)
                save()
        except ValueError as exc:
            print(f"::warning::weekly_cleanup_deferred key={key}: {exc}")
            continue
        if book.get("complete", {}).get("youtube_url"):
            continue
        if not films.lh.regular_shorts_complete(runner, episodes) or not capacity(
            runner
        ):
            return
        name = chapter(weeks[0][0])["deity"] + " | Bhagavata Purana"
        if count < len(weeks):
            week = weeks[count]
            entry = book.setdefault(
                "pending", dict(episode_id=f"library-{key}-{count + 1}")
            )
            bg = (
                backdrop(runner, week[0], folder / "wide.png")
                if not entry.get("upload_operations")
                else None
            )
            clips = []
            for i, ep in enumerate(week):
                src, part = folder / f"raw{i}.mp4", folder / f"clip{i}.mp4"
                films.fetch_clip(ep, src, runner.store)
                clips.append((part, films.normalize(src, part, bg)))
            film = folder / "weekly.mp4"
            films.assemble([p for p, _ in clips], film)
            source_urls = {
                str(ep["episode_id"]): ep.get("series_cloudinary_url") for ep in week
            }
            if entry.setdefault("source_urls", source_urls) != source_urls:
                raise ValueError(
                    "Pending weekly publication has different source clips"
                )
            entry["seconds"] = [t for _, t in clips]
            publish(
                runner,
                entry,
                save,
                film,
                f"{name} Part {count + 1} | Telugu",
                week,
                entry["seconds"],
            )
            updates = extend(book, key, clips, cloud, folder)
            book["parts"].append(book.pop("pending"))
            book.update(updates, cleanup=entry["source_ids"])
            save()
            count += 1
        all_rows = [ep for week in weeks for ep in week]
        if (
            count != len(weeks)
            or len(all_rows) != chapter(all_rows[-1])["length"]
            or not capacity(runner)
        ):
            continue
        if count == 1:
            book["complete"] = {"youtube_url": book["parts"][0]["youtube_url"]}
        else:
            entry = book.setdefault("complete", dict(episode_id=f"library-{key}-full"))
            paths = [
                download(a, folder / f"master{i}.mp4", cloud)
                for i, a in enumerate(book["assets"])
            ]
            final = folder / "complete.mp4"
            films.assemble(paths, final)
            publish(
                runner,
                entry,
                save,
                final,
                name + " | Complete Story in Telugu",
                all_rows,
                [s for p in book["parts"] for s in p["seconds"]],
            )
        save()


def sync_playlists(runner):
    """Retry only unconfirmed playlist membership, without reuploading the video."""
    cost = (
        films.COST_TABLE["playlist_insert"]
        + films.COST_TABLE["playlist_create"]
        + 2 * films.COST_TABLE["list"]
    )
    for filename in (
        "episodes_status",
        "long_episodes",
        "compilations",
        "library_archive",
    ):
        path = runner.cfg.paths.data_dir / (filename + ".json")
        if not path.exists():
            continue
        doc = json.loads(path.read_text(encoding="utf8"))
        if filename == "library_archive":
            rows = [
                ep for b in doc.values() for ep in [*b["parts"], b.get("complete", {})]
            ]
        elif filename == "compilations":
            rows = list(doc.values())
        else:
            rows = doc["episodes"]
        playlist_ids_by_name: dict[str, str] = {}
        for ep in rows:
            name = ep.get("dedicated_playlist")
            if (
                not name
                or not ep.get("youtube_url")
                or ep.get("dedicated_playlist_synced") == ep["youtube_url"]
            ):
                continue
            known_pl_id = ep.get("youtube_playlist_id") or playlist_ids_by_name.get(name)
            call_cost = (
                films.COST_TABLE["playlist_insert"] + films.COST_TABLE["list"]
                if known_pl_id
                else cost
            )
            if not runner.quota.can_spend(
                call_cost, reserve=2 * films.COST + films.COST_TABLE["thumbnail"]
            ):
                return
            try:
                raw_order = ep.get("playlist_order")
                position = (
                    max(0, int(raw_order) - 1)
                    if (raw_order is not None and not isinstance(raw_order, bool))
                    else 9999
                )
                yt_ep = {"youtube_url": ep["youtube_url"]}
                if known_pl_id:
                    yt_ep["youtube_playlist_id"] = known_pl_id
                pid = runner.yt.ensure_playlist_and_add(
                    yt_ep,
                    playlist_name=name,
                    position=position,
                    on_quota=runner.quota.record,
                )
                if pid:
                    playlist_ids_by_name[name] = pid
                    ep.update(
                        youtube_playlist_id=pid,
                        dedicated_playlist_synced=ep["youtube_url"],
                    )
                    atomic_write_json(path, doc)
                    store = getattr(runner, "store", None)
                    if store and store.can_write() is True:
                        if filename == "episodes_status":
                            store.upsert_episodes([ep])
                        elif filename == "long_episodes":
                            store.upsert_long_episodes([ep])
            except Exception as exc:
                print("::warning::Playlist retry deferred", type(exc).__name__)
                return

"""Independent noon serial and Sunday editions. Supabase owns all content and receipts."""

import argparse
import tempfile
from datetime import date, timedelta
from pathlib import Path

from core.shared.llm_router import LLMClient
from core.monitoring.stages import timed
from core.monitoring.events import episode_scope
from zinker.manga.pages import sync as sync_pages
from zinker.manga.season import materialize, replenish, validate, write_story
from zinker.manga.storage import Vault
from zinker.manga.recovery import stage, checkpoint
from zinker.name_scrub import scrub_multiline, scrub_text

STATE = "progress.json"


def upload_once(vault, key, api, **params):
    """Create-only intent before a remote side effect. Never blindly retry an unknown upload."""
    receipt = key + "/receipt.json"
    prior = vault.read(receipt)
    if prior:
        return prior
    if vault.get(key + "/intent.json") is not None:
        raise RuntimeError(
            "Unconfirmed upload. Reconcile platform ID before retrying " + key
        )
    vault.put(key + "/intent.json", {"title": params.get("title") or params["caption"]})
    result = api(**params)
    minimal = {k: result[k] for k in ("video_id", "media_id", "url") if result.get(k)}
    if not (minimal.get("media_id") or minimal.get("video_id")):
        raise RuntimeError("Incomplete platform receipt")
    vault.put(receipt, minimal)
    return minimal


def playlist(runner, vault, key, video, name, pos):
    checkpoint = key + "/playlist.json"
    if vault.get(checkpoint):
        return True
    if not runner.quota.can_spend(105, reserve=1200):
        return
    pid = runner.yt.ensure_playlist_and_add(
        {}, video_id=video, playlist_name=name, position=pos
    )
    if pid:
        runner.quota.record(
            105, "playlist_insert", operation_id="originals-playlist-" + key
        )
        vault.put(checkpoint, dict(playlist_id=pid, video_id=video))
        return True


_MANGA_SHORT_YT_TAGS = [
    "Zinker Originals",
    "Motion Comic",
    "School Comedy",
    "Indian Comedy",
    "Stickman Comedy",
    "Animated Shorts",
    "Manga Shorts",
    "Relatable Comedy",
    "College Life",
    "Comic Story",
]
_MANGA_LONG_YT_TAGS = [
    "Zinker Originals",
    "Motion Comic",
    "School Comedy",
    "Indian Comedy",
    "Stickman Comedy",
    "Animated Story",
    "Manga Series",
    "Relatable Comedy",
    "College Life",
    "Comic Compilation",
    "Full Episode",
]
_MANGA_SHORT_YT_HASHTAGS = "#ZinkerOriginals #MotionComic #IndianComedy #SchoolComedy #Manga #AnimatedComedy #ComicSeries #Shorts"
_MANGA_LONG_YT_HASHTAGS = "#ZinkerOriginals #MotionComic #IndianComedy #SchoolComedy #Manga #AnimatedComedy #ComicSeries #ComedySeries"
_MANGA_IG_HASHTAGS = "#ZinkerOriginals #MotionComic #IndianComedy #SchoolComedy #ReelsIndia"
_MANGA_MAIN_PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLeIDVk2dIMk0"
_MANGA_STARTER_COMMENT = "Which moment from this episode hit closest to your class? Comment below!"


def _join_with_hashtags(body, hashtags, limit, *, sep="\n\n"):
    body = body.rstrip()
    if not body:
        return hashtags[:limit]
    budget = limit - len(sep) - len(hashtags)
    if budget <= 0:
        return hashtags[:limit]
    if len(body) > budget:
        if body[budget : budget + 1] == "\n":
            body = body[:budget].rstrip()
        else:
            clipped = body[:budget]
            nl = clipped.rfind("\n")
            if nl > 0:
                body = clipped[:nl].rstrip()
            else:
                sp = clipped.rfind(" ")
                body = (clipped[:sp] if sp > 0 else clipped).rstrip()
    if not body:
        return hashtags[:limit]
    return f"{body}{sep}{hashtags}"


def _manga_short_description(season, n, script):
    season_title = scrub_text(season["title"])
    ep_title = scrub_text(script["title"])
    lines = [
        f"Zinker Originals • {season_title} • Episode {n}: {ep_title}",
    ]
    first_line = ""
    raw_lines = script.get("lines") if isinstance(script, dict) else None
    if isinstance(raw_lines, list) and raw_lines:
        first_line = scrub_multiline(raw_lines[0])
    if first_line:
        lines.append(first_line)
    lines.append("Who sits on the last bench in your class? Comment below!")
    lines.append(f"More Zinker school comedy: {_MANGA_MAIN_PLAYLIST_URL}")
    return _join_with_hashtags("\n\n".join(lines), _MANGA_SHORT_YT_HASHTAGS, 4900)


def _manga_ig_caption(season, episode_num, title):
    season_title = scrub_text(season["title"])
    ep_title = scrub_text(title)
    body = (
        f"{season_title} • Ep {episode_num}: {ep_title}\n\n"
        "Send this to the last-bench legend in your class!\n\n"
        "More school comedy skits on YouTube (Zinker: School & College Life)!"
    )
    return _join_with_hashtags(body, _MANGA_IG_HASHTAGS, 2200)


def youtube(vault, runner, key, path, title, description, long=False):
    from core.publishing.hashtags import tagged_title

    had_receipt = vault.read(key + "/youtube/receipt.json") is not None
    if not had_receipt and (
        not runner.quota.can_upload() or not runner.quota.can_spend(10, reserve=1200)
    ):
        raise RuntimeError("Reserving YouTube capacity for regular releases")
    api = runner.yt.upload_long_video if long else runner.yt.upload_short
    tags = _MANGA_LONG_YT_TAGS if long else _MANGA_SHORT_YT_TAGS
    comment_ok = (not long) and runner.quota.can_spend(60, reserve=1200)
    comment_id = None

    def _call_api(**kwargs):
        nonlocal comment_id
        raw = api(**kwargs)
        comment_id = raw.get("comment_id") if isinstance(raw, dict) else None
        return raw

    result = upload_once(
        vault,
        key + "/youtube",
        _call_api,
        video_path=path,
        title=tagged_title(title, "#MotionComic", short=not long),
        description=description,
        tags=tags,
        default_tags=[],
        hashtag_suffix="",
        comment_text=_MANGA_STARTER_COMMENT if comment_ok else None,
        auto_comment=comment_ok,
    )
    runner.quota.record(5, "upload", operation_id="originals-" + key)
    if comment_ok and not had_receipt and comment_id:
        runner.quota.record(50, "comment", operation_id="originals-comment-" + key)
    return result["video_id"]


def daily(runner, vault, season, state, folder, client):
    rows = state["episodes"]
    today = runner.now().date().isoformat()
    if any(r["day"] == today for r in rows):
        return
    n = len(rows) + 1
    if n > len(season["outline"]):
        return
    with episode_scope({"episode_id": n}), timed("manga_daily"):
        key = f"e{n:03}"
        with stage(vault, key, "script"):
            script = write_story(vault, season, n, client)
        path = materialize(vault, runner, season, n, script, folder)
        title = scrub_text(f"{script['title']} | {season['title']} Ep {n:02}")
        with stage(vault, key, "youtube"):
            vid = youtube(
                vault,
                runner,
                key,
                path,
                title,
                _manga_short_description(season, n, script),
            )
            row = dict(
                number=n,
                key=key,
                day=runner.now().date().isoformat(),
                video=vid,
                title=script["title"],
            )
            rows.append(row)
            vault.put(STATE, state, replace=True)


def follow_up(runner, vault, season, state):
    # A failed Instagram relay or playlist never repeats or holds up the next Short.
    failed = False
    for i, row in enumerate(state["episodes"]):
        key = row["key"]
        if not row.get("instagram") and runner.cfg.has_target("ig"):
            try:
                cover_ext = "png" if row["number"] == 1 else "jpg"
                cover_bytes = vault.get(f"{key}/p0.{cover_ext}")
                with tempfile.TemporaryDirectory() as cover_dir:
                    cover_path = None
                    if cover_bytes:
                        candidate = Path(cover_dir) / f"cover.{cover_ext}"
                        candidate.write_bytes(cover_bytes)
                        cover_path = candidate
                    media = upload_once(
                        vault,
                        key + "/instagram",
                        runner.meta.upload_ig_reel,
                        video_path=None,
                        video_url=vault.sign(key + "/short.mp4"),
                        cover_path=cover_path,
                        caption=_manga_ig_caption(season, i + 1, row["title"]),
                    )
                row["instagram"] = media["media_id"]
                vault.put(STATE, state, replace=True)
            except Exception as exc:
                print("Instagram needs reconciliation", key, type(exc).__name__)
                failed = True
        if not row.get("playlist"):
            try:
                if playlist(
                    runner,
                    vault,
                    key,
                    row["video"],
                    season["title"] + " — Daily Episodes",
                    i,
                ):
                    row["playlist"] = True
                    vault.put(STATE, state, replace=True)
            except Exception as exc:
                print("Playlist pending", key, type(exc).__name__)
                failed = True
    if failed:
        raise RuntimeError("Some platform receipts need attention")


def weeks(rows, today):
    groups = {}
    for i, row in enumerate(rows, 1):
        if row["number"] != i or not row["video"]:
            raise ValueError("Missing manga publication")
        day = date.fromisoformat(row["day"])
        end = day + timedelta(days=6 - day.weekday())
        if end <= today:
            groups.setdefault(end, []).append(row)
    return list(groups.values())


@timed("manga_weekly")
def editions(runner, vault, season, state, folder):
    from zinker.manga.movies import assemble

    rows = state["episodes"]
    closed = weeks(rows, runner.now().date())
    plans = [(f"part{i:02}", part, f"Part {i}") for i, part in enumerate(closed, 1)]
    if len(rows) == len(season["outline"]) and sum(map(len, closed)) == len(rows):
        plans.append(("complete", rows, "Complete Season"))
    for i, (key, part, label) in enumerate(plans):
        if key in state["editions"]:
            continue
        yt_receipt = vault.read(key + "/youtube/receipt.json")
        if yt_receipt and yt_receipt.get("video_id"):
            vid = yt_receipt["video_id"]
        else:
            if not runner.quota.can_upload() or not runner.quota.can_spend(
                120, reserve=1200
            ):
                return
            path, description = assemble(vault, folder, part)
            full_description = _join_with_hashtags(
                scrub_multiline(description), _MANGA_LONG_YT_HASHTAGS, 4900
            )
            vid = youtube(
                vault,
                runner,
                key,
                path,
                scrub_text(f"{season['title']} | {label}"),
                full_description,
                True,
            )
        playlist(
            runner,
            vault,
            key,
            vid,
            season["title"] + " — Weekly Episodes"
            if key != "complete"
            else "Zinker Manga Movies",
            i,
        )
        if not vault.get(key + "/playlist.json"):
            return
        # A manifest references immutable source videos without duplicating season-sized MP4s.
        state["editions"][key] = dict(
            video=vid, sources=[r["key"] + "/landscape.mp4" for r in part]
        )
        vault.put(STATE, state, replace=True)
        if key != "complete" and i < len(closed) - 1:
            break


def _replenish_reason_code(exc):
    if isinstance(exc, RuntimeError):
        return (
            "writer_unavailable"
            if "writer unavailable" in str(exc).lower()
            else "runtime_error"
        )
    msg = str(exc)
    if msg.startswith("Duplicate manga line"):
        return "duplicate_line"
    if msg.startswith("Manga word count"):
        return "word_count"
    if msg.startswith("Malformed manga script"):
        return "malformed_json"
    if msg.startswith("Expected a title and eight panels"):
        return "invalid_shape"
    if msg.startswith("Unsafe panel or dialogue"):
        return "unsafe_panel"
    if msg.startswith("First-person narrator"):
        return "first_person"
    if msg.startswith("Each panel must end"):
        return "ending_punctuation"
    if msg.startswith("Sentence exceeds"):
        return "sentence_too_long"
    if msg.startswith("Character proper name"):
        return "proper_name"
    return "validation_error"


def _replenish_after_daily(vault, season, done, client):
    try:
        replenish(vault, season, done, client)
    except (ValueError, RuntimeError) as exc:
        print(
            f"::warning::manga_replenish_deferred reason={_replenish_reason_code(exc)}",
            flush=True,
        )


def main():
    from zinker.runner import _build_zinker_runner

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["check", "daily", "weekly"])
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    cfg, _, runner = _build_zinker_runner()
    try:
        vault = Vault(runner.store)
        season = vault.read("season.json")
        state = vault.read(STATE, dict(episodes=[], editions={}))
        if not season or len(season["outline"]) != 90:
            raise ValueError("Missing season")
        if args.mode == "check":
            scripts = vault.read("opening.json")
            if len(scripts) != 14 or not vault.get("e001/short.mp4"):
                raise ValueError("Pilot inventory incomplete")
            for s in scripts:
                validate(s)
            print("Verified private pilot, 14 scripts and 90 story beats.")
            return
        if not args.live:
            parser.error("Publication requires --live")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            active_exc = False
            try:
                if args.mode == "daily":
                    client = LLMClient(cfg.get_llm_config())
                    daily(runner, vault, season, state, folder, client)
                    try:
                        current = state["episodes"][-1]["key"] if state["episodes"] else ""
                        with stage(vault, current, "follow_up"):
                            follow_up(runner, vault, season, state)
                        checkpoint(vault, current, "completed")
                    finally:
                        _replenish_after_daily(
                            vault, season, len(state["episodes"]), client
                        )
                else:
                    editions(runner, vault, season, state, folder)
            except BaseException:
                active_exc = True
                raise
            finally:
                # Do not make a confirmed video depend on page layout or storage.
                rows = state["episodes"]
                try:
                    sync_pages(
                        vault,
                        season,
                        rows,
                        weeks(rows, runner.now().date()) if args.mode == "weekly" else (),
                    )
                except Exception as exc:
                    if active_exc:
                        print(
                            f"::warning::manga_sync_pages_failed_after_error type={type(exc).__name__}",
                            flush=True,
                        )
                    else:
                        raise
    finally:
        runner.close()


if __name__ == "__main__":
    main()

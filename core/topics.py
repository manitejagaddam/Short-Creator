"""Two topic candidates per slot. Local selection and one story request."""

from core.story_review import (
    StoryRevision as StoryRevision,
    check_verse_order as check_verse_order,
    check_narration as check_narration,
    normalize_tenglish as normalize_tenglish,
    repair_visuals as repair_visuals,
)
from core.story_text import (
    key as key,
)
from core.story_prompts import (
    TENGLISH as TENGLISH,
    SCENE_ART as SCENE_ART,
    SHORT_FORMAT as SHORT_FORMAT,
    COMEDY as COMEDY,
    TINY_DIRECTION as TINY_DIRECTION,
)
import argparse
import os
import copy
import datetime as dt
import json
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

import requests

from core.scripts_store import has_prepared_script
from core.shared.llm_router import LLMClient
from core.shared.web_search import is_unsafe_headline, is_unsafe_visual_prompt

TINY = "tiny_genius"
CATEGORIES = {
    TINY: {
        "devotional": "devotional_stories",
        "history": "indian_history_wonders",
        "animals": "animals_inventions",
        "inventions": "animals_inventions",
        "science": "science_mysteries",
        "space": "space_cosmos",
        "math": "magical_math",
    },
    "zinker": {
        "school": "daily_short",
        "hostel": "daily_short",
        "exams": "daily_short",
        "friends": "cringe_tease",
        "family": "cringe_tease",
        "social": "cringe_tease",
        "everyday": "comedy_long",
        "slapstick": "comedy_long",
        "space": "comedy_long",
    },
}
GENRES = {
    "daily_short": "Daily Life Relatable",
    "cringe_tease": "Cringe & Teasing Friends",
    "comedy_long": "Comedy Slapstick",
}


def prepare_episode(cfg, original, topic, playlists):
    category = topic["category"]
    key = CATEGORIES[cfg.slug][category]
    playlist = max(
        (p for p in playlists if p["series_key"] == key),
        key=lambda p: p.get("playlist_volume", 1),
    )
    ep = copy.deepcopy(original)
    for k in (
        "story_override",
        "script_override",
        "hook_framework",
        "hook",
        "hook_line",
        "takeaway",
        "critic_score",
        "visual_idea",
        "youtube_title",
        "youtube_description",
        "youtube_tags",
        "instagram_caption",
        "facebook_caption",
        "guess_prompt",
        "cheat_sheet",
        "media_attributions",
        "creator",
        "postponed_reason",
        "creator_pending",
        "quiz_question",
        "script_keywords",
        "context_sources",
        "hook_seed",
        "poster_path",
        "storage_poster_url",
        "visual_source",
        "youtube_playlist_id",
        "description",
        "next_tease",
        "end_card_text",
        "playlist_order",
    ):
        ep.pop(k, None)
    ep.update(
        title=topic["title"][:95],
        playlist_key=playlist["key"],
        playlist_name=playlist["playlist_name"],
        playlist_volume=playlist.get("playlist_volume", 1),
        llm_source="daily_topics",
        hook=topic["angle"],
        topic_source="daily_topics",
    )
    if playlist.get("youtube_playlist_id"):
        ep["youtube_playlist_id"] = playlist["youtube_playlist_id"]
    if cfg.slug == TINY:
        ep.update(
            series_key=key,
            series=playlist["series"],
            use_mascot=bool(playlist["use_mascot"]),
            visual_mode=playlist["visual_mode"],
            tts_lang="te-IN",
            takeaway=topic["angle"],
            topic_category={"devotional": "god", "inventions": "tech"}.get(
                category, "free"
            ),
            youtube_tags=["Telugu", "Tiny Genius", "Kids Education", category],
        )
    else:
        ep.update(
            playlist_slug=playlist["slug"],
            runtime_mode=key,
            genre=GENRES[key],
            premise_source="daily_topics",
            setting_hint=("Outer space capsule. " if category == "space" else "")
            + topic["angle"],
            characters=["MainDoodle", "CalmFriend", "HyperFriend"],
            props_used=[],
            hook_line=topic["angle"],
            problem=topic["angle"],
            escalation=[],
            twist="",
            lesson="",
            comment_cta="",
        )
    return ep


SLOTS = {
    TINY: ("library", "inventions", "devotional", "daily"),
    "zinker": ("school", "friends", "everyday"),
}
QUERIES = {
    "inventions": "everyday technology inventions how things work for kids",
    "devotional": "Indian Hindu mythology festival stories traditions for children",
    "daily": "India science discovery news for children",
    "school": "Indian college students exam canteen funny relatable moments",
    "friends": "funny relatable friends group chat college hostel mixups",
    "everyday": "Indian family everyday funny misunderstandings comedy",
    "history": "Indian historical inventions monuments history for kids",
    "science": "science experiments everyday physics for kids",
    "space": "space astronomy mysteries explained for children",
    "math": "fun math puzzles patterns for children",
}
SEARCH = {
    "inventions": (
        "wireless technology",
        "electronic devices",
        "optical instruments",
        "robotics",
        "computer hardware",
    ),
    "devotional": (
        "Hindu mythology Krishna",
        "Hindu mythology Ganesha",
        "Ramayana Hanuman",
        "Hindu mythology Shiva",
        "Hindu mythology Vishnu",
    ),
    "school": (
        "school supplies",
        "school exam",
        "school lunch",
        "classroom",
        "school bus",
    ),
    "friends": (
        "instant messaging",
        "party games",
        "roommate",
        "group chat",
        "board games",
    ),
    "everyday": (
        "kitchen utensils",
        "household appliances",
        "street food India",
        "public transport",
        "clothing accessories",
    ),
    "history": ("Indian architecture", "ancient India"),
    "science": ("physics phenomena", "optical illusion"),
    "space": ("solar system", "stellar phenomena"),
    "math": ("mathematical puzzle", "geometric patterns"),
}


def source_rows(category, day, subject=None):
    headers = {"User-Agent": "TinyGeniusTopics/1.0 (educational topic research)"}
    if category == "daily":
        response = requests.get(
            "https://www.sciencedaily.com/rss/top/science.xml",
            headers=headers,
            timeout=12,
        )
        response.raise_for_status()
        from email.utils import parsedate_to_datetime

        for item in ElementTree.fromstring(response.content).findall("./channel/item"):
            try:
                published = (
                    parsedate_to_datetime(item.findtext("pubDate"))
                    .astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30)))
                    .date()
                )
            except (ValueError, TypeError):
                continue
            if 0 <= (day - published).days < 7:
                yield dict(
                    published=published.isoformat(),
                    title=item.findtext("title"),
                    body=item.findtext("description"),
                    href=item.findtext("link"),
                )
        return
    terms = SEARCH[category]
    ordered_terms = (
        (f"Hindu mythology {subject}",)
        if subject
        else tuple(
            terms[(day.toordinal() + i) % len(terms)] for i in range(len(terms))
        )
    )
    # Try the rotated term first, only checking backup terms/pages when needed.
    for term in ordered_terms:
        for offset in (0, 10, 20):
            try:
                response = requests.get(
                    "https://en.wikipedia.org/w/api.php",
                    headers=headers,
                    timeout=12,
                    params=dict(
                        action="query",
                        generator="search",
                        gsrsearch=term,
                        gsrnamespace=0,
                        gsrlimit=10,
                        gsroffset=offset,
                        prop="extracts",
                        exintro=1,
                        explaintext=1,
                        exlimit=10,
                        format="json",
                    ),
                )
                response.raise_for_status()
                pages = response.json().get("query", {}).get("pages", {})
            except (requests.RequestException, ValueError, TypeError):
                break
            for page in sorted(pages.values(), key=lambda p: p["index"]):
                yield dict(
                    title=page["title"],
                    body=page.get("extract", ""),
                    href=f"https://en.wikipedia.org/?curid={page['pageid']}",
                )
            if len(pages) < 10:
                break


def long_topic(category, episodes, day):
    used = {key(e.get("title")) for e in episodes}
    used.update(key((e.get("topic_reference") or {}).get("title")) for e in episodes)
    options = fetch(category, used, day)
    if not options:
        raise ValueError("No unique long topic available")
    return options[0]


def fetch(category, used, day, *, subject=None):
    query = QUERIES[category]
    rows = (
        source_rows(category, day, subject) if subject else source_rows(category, day)
    )
    candidates = []
    for row in rows:
        title, body = (row.get("title") or "").strip(), (row.get("body") or "").strip()
        url = row.get("href") or ""
        host = urlsplit(url).hostname
        if (
            not host
            or not url.startswith("https://")
            or not title
            or (
                subject
                and subject.casefold() not in (title + " " + body[:600]).casefold()
            )
            or len(body) < 35
            or key(title[:180]) in used
            or title.lower().startswith(("list of ", "index of ", "outline of "))
            or re.search(
                r"(?i)\b(semen|penis|sexual|pornography|erotic|suicide|murder|rape|cancer|drug|deadly)\b",
                title + " " + body,
            )
            or is_unsafe_headline(title + " " + body)
        ):
            continue
        if any(r["url"] == url or key(r["title"]) == key(title) for r in candidates):
            continue
        words = set(re.findall(r"[a-z]{4,}", key(title + " " + body)))
        score = 10 * len(words.intersection(query.split())) + min(len(body), 400) // 40
        score += 5 * int(host.endswith((".gov", ".gov.in", ".edu", ".ac.in", ".org")))
        if row.get("published"):
            score += 10 * (7 - (day - dt.date.fromisoformat(row["published"])).days)
        candidates.append(
            dict(
                title=title[:180],
                angle=body[:650],
                url=url,
                score=score,
                published=row.get("published"),
                category="science" if category == "daily" else category,
            )
        )
        if len(candidates) == 2:
            break
    if not candidates and not subject and category != "daily":
        try:
            from script_creator.config import knowledge

            for card_id, card in knowledge("evergreen").items():
                if not isinstance(card, dict):
                    continue
                cats = card.get("categories") or []
                if category not in cats and not (category == "daily" and "science" in cats):
                    continue
                title = str(card.get("subject") or card_id).strip()[:180]
                body = str(card.get("excerpt") or "").strip()
                url = str(card.get("url") or "").strip()
                if (
                    not title
                    or len(body) < 35
                    or not url.startswith("https://")
                    or key(title) in used
                    or is_unsafe_headline(title + " " + body)
                ):
                    continue
                candidates.append(
                    dict(
                        title=title,
                        angle=body[:650],
                        url=url,
                        score=10,
                        published=None,
                        category="science" if category == "daily" else category,
                    )
                )
                if len(candidates) == 2:
                    break
        except Exception:
            pass
    return sorted(candidates, key=lambda c: -c["score"])


def write_story(cfg, original, topic, client):
    playlists = json.loads(cfg.paths.playlists_file.read_text(encoding="utf8"))[
        "playlists"
    ]
    ep = prepare_episode(cfg, original, topic, playlists)
    tiny = cfg.slug == TINY
    category = topic["category"]
    if not tiny:
        from zinker.story_voice import MODE_DIRECTION, SHORT

        prompt = "\n".join((SHORT_FORMAT, SHORT, MODE_DIRECTION[ep["runtime_mode"]], COMEDY, SCENE_ART))
    request = {
        "format": "short",
        "mode": category if tiny else ep["runtime_mode"],
        "topic": {k: topic[k] for k in ("category", "title", "angle")},
    }
    item = topic.get("chapter") or {}
    if item.get("library"):
        from tinygenius.story_library import context

        request["reference_only"] = context(item)
    if item:
        request["topic"]["chapter"] = {k: v for k, v in item.items() if k != "previous"}
    if tiny:
        prompt = "\n".join((TENGLISH, SHORT_FORMAT, TINY_DIRECTION[category], SCENE_ART, """
Use a short Roman Telugu title. Each scene has only narration (Telugu script),
subtitle_tenglish (matching Roman spelling) and image_prompt, plus source_verse if requested.
Tell one continuous story in 85-110 spoken words. Open inside a small mystery or problem.
Follow one person's reaction and choices. Each scene changes something because of the last.
End with an answer or a consequence the listener can picture. Vary sentence length."""))
        if item or category == "devotional":
            prompt += """
Retell only this episode in order. No invented miracles, modern props, spoilers or gore.
Show each deity's age and sacred attributes only when present."""
            if item.get("arc") == "sb10":
                if item["source_chapter"] < 3:
                    prompt += "\nThis precedes Krishna's birth. Keep him off screen."
                if item["source_chapter"] == 1 and item["segment"] == 1:
                    prompt += "\nIntroduce Bhudevi (భూదేవి) as the goddess of the Earth. Explain her distress before she takes a cow’s form (ఆవు రూపంలో)."
                if request.get("reference_only"):
                    prompt += """
Each scene needs source_verse, the integer number of a supporting verse in reference_only.
Use the first number of grouped verses. Keep numbers in order. Adjacent scenes may share
a verse. Do not speak the numbers."""
        elif topic.get("category") == "history":
            prompt += """
Stay with the historical people, time and place. Distinguish legend from documented events.
Do not invent dates, dialogue, modern objects or a present-day visitor."""
        else:
            prompt += """
Let a child make a plausible guess, then discover why it worked or failed.
Show the effect first. Explain the cause in simple words. No invented facts, magic fixes
or unsupported numbers. Preserve the actual objects and their physical behavior."""
    max_attempts = 3
    for attempt in range(max_attempts):
        draft, source = client.generate_json(
            json.dumps(request, ensure_ascii=False),
            system_prompt=prompt,
            expect_type=dict,
            max_tokens=3300 if tiny else 4200,
            timeout=120,
        )
        if not draft:
            if attempt < max_attempts - 1:
                request["revision"] = (
                    "Use exactly 8 short scenes. Output only the requested JSON object."
                    if tiny
                    else "Return one valid complete JSON story object with 7-10 scenes."
                )
                continue
            raise ValueError("Writer returned no JSON")
        try:
            if tiny and isinstance(draft, dict):
                normalize_tenglish(draft)
                if request.get("reference_only") and item.get("arc") == "sb10":
                    check_verse_order(draft.get("scenes"), request["reference_only"])
            if attempt or tiny:
                repair_visuals(draft, tiny)
            return _assemble_story(cfg, copy.deepcopy(ep), topic, draft, source)
        except (ValueError, KeyError, TypeError) as exc:
            if attempt >= max_attempts - 1:
                raise
            # Bounded retry budget (up to 2 revisions) with exact safe feedback.
            # Never echo a rejected visual prompt into the next request.
            corrections = {
                "Unsafe visual prompt": "Keep the original time, setting and cast. Show a safe action with relevant props and expressions. Only describe what is visible.",
                "Incomplete story": "Return exactly 8 complete scene objects in the scenes array, with a beginning, escalation and ending.",
                "Missing voice or image prompt": "Fill in narration and image_prompt for all eight scenes.",
            }
            request["revision"] = str(exc) if isinstance(exc, StoryRevision) else corrections.get(
                str(exc), "Rebuild the full family-safe story with every required field and a specific original title."
            )
            if isinstance(exc, StoryRevision):
                request["previous_lines"] = [
                    [sc.get("speaker"), sc.get("narration")] for sc in draft["scenes"] if isinstance(sc, dict)
                ]


def _assemble_story(cfg, ep, topic, draft, source):
    tiny = cfg.slug == TINY
    scenes = draft.get("scenes") if isinstance(draft, dict) else None
    if not isinstance(scenes, list) or not 7 <= len(scenes) <= 10 or not all(isinstance(sc, dict) for sc in scenes):
        raise ValueError("Incomplete story")
    if not isinstance(draft.get("title"), str):
        raise ValueError("Invalid title")
    title = draft["title"].strip()[:95]
    if not title or is_unsafe_headline(title):
        raise ValueError("Invalid title")
    ep.update(
        title=title,
        llm_source=source,
        topic_reference=topic,
        hook=draft["scenes"][0]["narration"],
    )
    for i, sc in enumerate(draft["scenes"], 1):
        sc["id"] = i
        if isinstance(sc.get("narration"),str):
            sc["narration"]=re.sub(r"^\s*narrator\s*:\s*", "", sc["narration"], flags=re.I)
        if str(sc.get("speaker") or "Narrator").strip().lower() != "narrator":
            raise StoryRevision(
                "Use Narrator throughout. Retell the exchange in third person."
            )
        sc["speaker"] = "Narrator"
        sc["speaker_badge"] = "STORY"
        sc["image_prompt"] = sc.get("image_prompt") or sc.get("visual_prompt")
        if not all(isinstance(sc.get(k), str) and sc[k].strip() for k in ("narration", "image_prompt")):
            raise ValueError("Missing voice or image prompt")
        if is_unsafe_visual_prompt(sc["image_prompt"]):
            raise ValueError("Unsafe visual prompt")
    ep["hook"] = scenes[0]["narration"]
    if tiny:
        from tinygenius.content_brain import score_micro_critics
        from tinygenius.devotional_series import art_direction

        look = art_direction(topic)
        item = topic.get("chapter") or {}
        if item and ("_" in title or len(scenes) != 8):
            raise StoryRevision("Use eight scenes and a natural title without underscores.")
        check_narration(draft["scenes"], tiny=True, devotional=bool(item))
        for sc in draft["scenes"]:
            sc.update(
                visual_prompt=look + sc["image_prompt"],
                image_query=sc.get("image_query") or title,
            )
            if not isinstance(sc.get("subtitle_tenglish"),str) or not re.search("[A-Za-z]", sc["subtitle_tenglish"]) or not re.search(
                r"[ఀ-౿]", sc["narration"]
            ):
                raise StoryRevision(
                    "Every line needs Telugu script narration and a matching Roman Tenglish caption."
                )
        ep.update(
            script_override=draft["scenes"],
            takeaway=draft["takeaway"],
            guess_prompt=draft["guess_prompt"],
            quiz_question=draft["guess_prompt"],
            cheat_sheet=dict(title=title, bullets=draft["cheat_sheet"]),
            visual_idea=draft["scenes"][0]["visual_prompt"],
        )
        report = score_micro_critics(ep, ep["script_override"])
        if report.get("critical_fail"):
            raise ValueError("Critical content check failed")
        ep["critic_score"] = report["overall_score"]
    else:
        from zinker import story_engine as engine

        ctx = engine.build_generation_context(
            ep, ep["runtime_mode"], channel_cfg=cfg, allow_network_context=False
        )
        draft["hook"] = draft["scenes"][0]["narration"]
        story = engine._normalize_v2_story(draft, ep, ctx=ctx)
        check_narration(story["scenes"], tiny=False)
        engine._assert_story_nameless(story)
        if not engine.score_v2_script(story, ep, ctx=ctx)["brand_safe"]:
            raise ValueError("Unsafe comedy")
        ep.update(
            story_override=story,
            title=story["title"],
            hook=story["hook"],
            hook_line=story["hook"],
            critic_score=story["critic_score"],
            comment_cta=story["comment_cta"],
            lesson=story["lesson"],
            twist=story["scenes"][-1]["narration"],
            end_card_text=story["end_card_text"],
        )
    return ep


_SAFE_VALUE_ERRORS = frozenset({
    "Writer returned no JSON",
    "Incomplete story",
    "Invalid title",
    "Missing voice or image prompt",
    "Unsafe visual prompt",
    "Critical content check failed",
    "Unsafe comedy",
    "Duplicate title",
    "No usable source",
    "Story payload missing scenes list",
})


def _safe_error_detail(exc):
    if isinstance(exc, StoryRevision):
        return str(exc)
    if type(exc) is ValueError:
        msg = str(exc)
        if msg in _SAFE_VALUE_ERRORS:
            return msg
        if "requires 7-10 scenes" in msg:
            return "incomplete_scene_count"
        if "missing narration" in msg:
            return "missing_narration"
        if "is not an object" in msg:
            return "malformed_scene"
    return type(exc).__name__


def _episode_id_int(ep):
    try:
        return int(ep.get("episode_id", 0))
    except (TypeError, ValueError):
        return 0


def _duplicate_slot_rank(ep, channel_slug):
    status = str(ep.get("status") or "").strip().lower()
    has_delivery = bool(
        status in ("uploaded", "published")
        or ep.get("youtube_url")
        or ep.get("instagram_url")
        or ep.get("facebook_url")
        or ep.get("upload_operations")
    )
    is_generated = status == "generated"
    has_script = bool(
        has_prepared_script(ep, channel_slug)
        or (
            isinstance(ep.get("script_override"), list)
            and bool(ep.get("script_override"))
        )
        or (
            isinstance(ep.get("story_override"), dict)
            and bool(ep.get("story_override").get("scenes"))
        )
    )
    is_protected = any(
        ep.get(k)
        for k in (
            "creator_locked",
            "manual_script",
            "user_storyline",
            "custom_storyline",
        )
    )
    is_quarantined = bool(ep.get("quarantined"))
    is_pending = status == "pending"
    return (
        1 if has_delivery else 0,
        1 if is_generated else 0,
        1 if is_protected else 0,
        1 if (has_script and not is_quarantined) else 0,
        1 if (is_pending and not is_quarantined) else 0,
        1 if has_script else 0,
        _episode_id_int(ep),
    )


def _sanitize_slot_label(value):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[:40] or "unknown"


def prepare(runner, state, *, live, slot="all", due=None):
    cfg = runner.cfg
    today = runner.now().date().isoformat()
    episodes = state["episodes"]
    day = (runner.now().date() - dt.date.fromisoformat(cfg.launch_start_date)).days + 1
    history = list(episodes)
    longs = cfg.paths.data_dir / "long_episodes.json"
    if longs.exists():
        history.extend(json.loads(longs.read_text(encoding="utf8"))["episodes"])
    used = {key(e.get("title", "")) for e in history}
    used.update(key((e.get("topic_reference") or {}).get("title", "")) for e in history)
    failures = []
    client = None
    for (name, definition), category in zip(cfg.slots.items(), SLOTS[cfg.slug]):
        if slot not in ("all", name) or (
            due and runner._slot_publish_datetime(today, name) > due
        ):
            continue
        matches = [
            e
            for e in episodes
            if e.get("slot") == name and e.get("scheduled_date") == today
        ]
        selected = None
        if len(matches) > 1:
            selected = max(matches, key=lambda e: _duplicate_slot_rank(e, cfg.slug))
            dup_ids = ",".join(str(i) for i in sorted(_episode_id_int(e) for e in matches))
            print(
                f"::warning::duplicate_slot_rows slot={_sanitize_slot_label(name)} "
                f"date={_sanitize_slot_label(today)} ids={dup_ids} "
                f"selected={_episode_id_int(selected)}"
            )
        elif matches:
            selected = matches[0]
        eid = max((_episode_id_int(e) for e in episodes), default=0) + 1
        original = (
            selected
            if selected is not None
            else dict(
                episode_id=eid,
                slot=name,
                day=day,
                week=(day - 1) // 7 + 1,
                scheduled_date=today,
                publish_time_ist=definition.time_ist,
                status="pending",
            )
        )
        if not matches:
            if cfg.slug == TINY:
                original.update(sequence_no=eid)
            else:
                original.update(
                    episode_code=f"ZK-{eid:03}", rank=eid, engine="zinker_v2"
                )
        if (
            original.get("status") != "pending"
            or has_prepared_script(original, cfg.slug)
            or any(
                original.get(k)
                for k in (
                    "creator_locked",
                    "manual_script",
                    "user_storyline",
                    "custom_storyline",
                    "quarantined",
                    "upload_operations",
                    "youtube_url",
                    "instagram_url",
                    "facebook_url",
                    "storage_video_url",
                    "video_path",
                )
            )
        ):
            continue
        try:
            is_serial = category in ("library", "devotional")
            if is_serial:
                from tinygenius import series_scripts, story_library
                from tinygenius.devotional_series import KRISHNA, next_topic

                bank = series_scripts.load(cfg)
                serial = (
                    story_library.daily(episodes, runner.now().date())
                    if category == "library"
                    else next_topic(
                        episodes, runner.now().date(), bank, start=len(KRISHNA) + 1
                    )
                )
                if serial is None:
                    continue
                options = [serial]
            else:
                options = fetch(category, used, runner.now().date())
            print(
                name,
                category,
                "topic scores",
                [(o["score"], o["title"], o["published"]) for o in options],
            )
            if not options:
                raise ValueError("No usable source")
            if not live:
                continue
            saved = story_library.saved_script(bank, serial) if is_serial else None
            chosen_topic = options[0]
            if saved:
                ep = series_scripts.attach(cfg, original, saved)
            else:
                if client is None:
                    client = LLMClient(cfg.get_llm_config())
                candidates = [options[0]] if is_serial else options[:3]
                last_exc = None
                ep = None
                for idx, candidate in enumerate(candidates):
                    try:
                        ep = write_story(cfg, original, candidate, client)
                        chosen_topic = candidate
                        break
                    except Exception as cand_exc:
                        last_exc = cand_exc
                        if idx < len(candidates) - 1:
                            print(
                                f"::warning::{name} candidate {idx + 1} unavailable "
                                f"({_safe_error_detail(cand_exc)}), trying fallback topic"
                            )
                if ep is None:
                    raise last_exc
                if is_serial:
                    series_scripts.remember(cfg, bank, ep)
            if chosen_topic.get("chapter"):
                ch = chosen_topic["chapter"]
                ep["title"] = f"{ch['deity']} {ch['position']:02d} | {ep['title']}"[:95]
            if cfg.slug == TINY:
                from tinygenius.story_library import playlist

                ep.pop("youtube_playlist_id", None)
                ep["playlist_name"] = (
                    playlist(ch)
                    if is_serial
                    else "Technology & Science"
                    if category == "inventions"
                    else "Educational Stories"
                )
                ep["playlist_order"] = ch["position"] if is_serial else eid
                ep["dedicated_playlist"] = ep["playlist_name"]
                ep.pop("youtube_playlist_url", None)
                ep.pop("dedicated_playlist_synced", None)
                if is_serial:
                    ep["series_total"] = ch["length"]
                for prior in reversed(episodes):
                    if (
                        prior.get("dedicated_playlist") == ep["playlist_name"]
                        and prior.get("dedicated_playlist_synced")
                        and prior.get("youtube_playlist_id")
                    ):
                        ep["youtube_playlist_id"] = prior["youtube_playlist_id"]
                        break
            if key(ep["title"]) in used - {key(original.get("title", ""))}:
                raise ValueError("Duplicate title")
        except Exception as exc:
            detail = _safe_error_detail(exc)
            print(f"::warning::{name} story unavailable ({detail})")
            failures.append(name)
            continue
        ep["updated_at"] = runner.now().isoformat()
        if matches:
            original.clear()
            original.update(ep)
        else:
            episodes.append(ep)
        used.update((key(ep["title"]), key(chosen_topic["title"])))
        runner.save_episodes(state)
    return failures


def main():
    from core.runner import BasePipelineRunner, ChannelRegistry, _resolve_plugin_class

    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", required=True, choices=SLOTS)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    cfg = ChannelRegistry.load(args.channel)
    runner = BasePipelineRunner(
        cfg,
        _resolve_plugin_class(cfg.creative_plugin)(cfg),
        registry=ChannelRegistry.load_all(),
    )
    try:
        state = runner.load_episodes()
        if args.live:
            runner._sync_episode_edits(state, dry_run=False)
        failures = prepare(runner, state, live=args.live)
        if failures:
            safe_slots = ", ".join(_sanitize_slot_label(s) for s in failures)
            raise SystemExit("Unfilled slots: " + safe_slots)
        if args.live and not os.environ.get("GITHUB_ACTIONS"):
            from core.ci.dispatch import prepare_long_script

            prepare_long_script(args.channel)
    finally:
        runner.close()


if __name__ == "__main__":
    main()

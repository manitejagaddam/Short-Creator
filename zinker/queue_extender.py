"""Queue auto-extender: appends fresh, LLM-written, context-aware *premises* to the Zinker episode queue.

`ZinkerPlugin.replenish_queue` delegates here. Premises (title, hook, problem, escalation, twist, setting,
cast, CTA, topical hook) are appended as normal `pending` episodes that continue the schedule after the last
scheduled date; full scripts are produced later by the existing `prepare_episode_script` path (which injects
the same daily-context block into the story prompt).

Design guarantees
* never raises: any failure returns `{"ok": False/True, "added": 0, "reason": ...}`
* de-duplicates titles/hooks against ALL existing episodes + the batch itself (token/bigram overlap), retries once
* character-name free (`zinker.name_scrub`), schema identical to hand-authored episodes
* unique monotonically increasing `episode_id`, dates/slots continue the 3-per-day grid, DB-safe slots
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Callable

from zinker.brain import (
    TRACK_KEYS,
    banned_cliches,
    bible_digest,
    episode_digest,
    hook_frameworks,
    load_bible,
    load_brain,
    near_duplicate,
    winning_patterns,
)
from zinker.config import DEFAULT_PLAYLIST_NAME, DEFAULT_PLAYLIST_SLUG, SLOT_TIMES_IST, SLOTS, TRACK_PLAYLISTS, get_ist_now
from zinker.daily_context import context_block, get_daily_context
from zinker.name_scrub import has_name, scrub_text

MIN_PENDING_THRESHOLD = 8
BASE_BATCH = 6  # 2-day horizon x 3 posts/day
MAX_BATCH = 9
MAX_PENDING_CAP = 24
TITLE_MAX = 62

SLOT_TRACK: dict[str, str] = {
    "morning_0900": "daily_short",
    "afternoon_1430": "cringe_tease",
    "evening_2000": "comedy_long",
}
TRACK_GENRE: dict[str, str] = {
    "daily_short": "Daily Life Relatable",
    "cringe_tease": "Cringe & Teasing Friends",
    "comedy_long": "Comedy Slapstick",
}
TRACK_BRIEF: dict[str, str] = {
    "daily_short": "School/college/home relatable moment everyone has lived (16-24s, 8-10 rapid stickman beats). One clear problem, quick escalation, sharp twist.",
    "cringe_tease": "Affectionate roast of a fake-confident friend habit (16-24s, 8-10 rapid stickman beats): claim -> absurd flex -> exposed -> doubled down.",
    "comedy_long": "Chaotic slapstick skit with rule-of-three escalation and a reversal punchline (16-24s, 8-10 rapid stickman beats).",
}
VALID_ROLES = ("MainDoodle", "CalmFriend", "HyperFriend", "ChillFriend", "InventorFriend")
_KIDDY_RE = re.compile(r"\b(kid|kids|children|child|toddler|nursery|bedtime)\b", re.IGNORECASE)


def _is_pending(ep: dict[str, Any]) -> bool:
    return str(ep.get("status") or "pending").strip().lower() == "pending"


def _ep_int(ep: dict[str, Any], key: str = "episode_id") -> int:
    try:
        return int(ep.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def decide_batch_size(pending: int, *, threshold: int = MIN_PENDING_THRESHOLD, base: int = BASE_BATCH, cap: int = MAX_PENDING_CAP) -> int:
    """How many premises to add: always the 2-day batch, topped up to 9 when the queue is thin, 0 when full."""
    if pending >= cap:
        return 0
    n = base
    if pending < threshold:
        n = min(MAX_BATCH, base + (threshold - pending))
    return max(0, min(n, cap - pending))


def plan_slots(
    episodes: list[dict[str, Any]],
    n: int,
    *,
    now: dt.datetime | None = None,
    launch_start: dt.date | None = None,
    slot_times: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Plan the next `n` free `(date, slot)` cells after the last scheduled date (3/day grid)."""
    now = now or get_ist_now()
    slot_times = slot_times or dict(SLOT_TIMES_IST)
    taken: set[tuple[str, str]] = set()
    last_date: dt.date | None = None
    for ep in episodes:
        if not isinstance(ep, dict):
            continue
        d_raw = str(ep.get("scheduled_date") or "").strip()
        try:
            d = dt.date.fromisoformat(d_raw)
        except ValueError:
            continue
        taken.add((d_raw, str(ep.get("slot") or "")))
        if last_date is None or d > last_date:
            last_date = d
    today = now.date()
    cursor = max(last_date, today) if last_date else today
    launch_start = launch_start or (last_date or today)

    plan: list[dict[str, Any]] = []
    guard = 0
    while len(plan) < n and guard < 400:
        guard += 1
        for slot in SLOTS:
            iso = cursor.isoformat()
            if (iso, slot) in taken:
                continue
            hh, mm = (slot_times.get(slot) or SLOT_TIMES_IST[slot]).split(":", 1)
            slot_dt = dt.datetime(cursor.year, cursor.month, cursor.day, int(hh), int(mm), tzinfo=now.tzinfo)
            if slot_dt <= now:  # never schedule into the past
                continue
            plan.append(
                {
                    "scheduled_date": iso,
                    "slot": slot,
                    "runtime_mode": SLOT_TRACK[slot],
                    "publish_time_ist": slot_times.get(slot) or SLOT_TIMES_IST[slot],
                    "day": max(1, (cursor - launch_start).days + 1),
                }
            )
            taken.add((iso, slot))
            if len(plan) >= n:
                break
        cursor += dt.timedelta(days=1)
    return plan


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


def _framework_lines(brain: dict[str, Any]) -> str:
    rows = []
    for key, fw in hook_frameworks(brain).items():
        rows.append(f"- {key}: {fw.get('formula', '')} e.g. \"{fw.get('example', '')}\"")
    return "\n".join(rows)


def _digest_lines(digest: list[dict[str, Any]]) -> str:
    return "\n".join(f"- {r['title']} || opener: {str(r['opener'])[:90]}" for r in digest)


def build_premise_prompts(
    *,
    plan: list[dict[str, Any]],
    digest: list[dict[str, Any]],
    brain: dict[str, Any],
    bible: dict[str, Any],
    ctx_block: str,
    rejected: list[str] | None = None,
) -> tuple[str, str]:
    insights = brain.get("insights_summary") if isinstance(brain.get("insights_summary"), dict) else {}
    guidance = scrub_text(insights.get("dynamic_guidance") or "")
    themes = "; ".join(scrub_text(t) for t in (insights.get("comment_themes") or [])[:3])
    cliches = ", ".join(banned_cliches(brain)[:14])
    patterns = "\n".join(f"- {scrub_text(p)[:200]}" for p in winning_patterns(brain, 6))
    slots_txt = "\n".join(
        f"{i}. date={p['scheduled_date']} slot={p['slot']} track={p['runtime_mode']} -> {TRACK_BRIEF[p['runtime_mode']]}"
        for i, p in enumerate(plan, start=1)
    )
    system_prompt = (
        "You are the head writer of Zinker, a hand-drawn watercolour stickman comedy channel for Indian teens and college "
        "students (15-25). You pitch FRESH, specific, relatable skits that people send to the friend they are about. "
        "Plain Indian-English, sharp and affectionate, never kid-directed, never preachy. "
        "ZERO character proper names anywhere (use 'you', 'my friend', 'the topper', 'Mom', role words). "
        "Real people, politics, religion, caste, violence, sexual content and tragedies are forbidden. "
        "Return ONLY valid JSON, no markdown."
    )
    reject_txt = ""
    if rejected:
        reject_txt = (
            "\nREJECTED AS NEAR-DUPLICATES (write something clearly different, new situation AND new setting):\n"
            + "\n".join(f"- {r}" for r in rejected[:12])
            + "\n"
        )
    user_prompt = (
        f"SHOW BIBLE:\n{bible_digest(bible)}\n\n"
        f"{ctx_block}\n"
        f"LIVE AUDIENCE SIGNAL: {guidance or 'n/a'}" + (f" | viewer themes: {themes}" if themes else "") + "\n\n"
        f"WINNING PATTERNS (from analytics):\n{patterns or '- n/a'}\n\n"
        f"HOOK STYLES (pick a DIFFERENT style for every premise in this batch; statements, confessions, POV and "
        f"number hooks are as welcome as questions, and at most 1 of {len(plan)} may be a 'Why does...?' question):\n"
        f"{_framework_lines(brain)}\n\n"
        f"BANNED CLICHES / openers: {cliches}\n\n"
        f"ALREADY MADE (last {len(digest)} episodes - never repeat, paraphrase or reuse the same situation/setting):\n"
        f"{_digest_lines(digest)}\n{reject_txt}\n"
        f"Write exactly {len(plan)} premises, one per cell below, in this order:\n{slots_txt}\n\n"
        "Rules: every premise needs a different playful setting (canteen, hostel, metro, tuition, wedding, cricket gully, "
        "AND include 1-2 comic Space/Astronaut/Zero-Gravity friend skits such as Moon crater cricket, orbital snack heist, "
        "Mars Wi-Fi lag, or confused alien vs UPI split!). Max 2 premises may lean on the daily "
        "context; the rest must be evergreen relatable. Each twist must be a real reversal, not a moral. "
        f"`title` <= {TITLE_MAX} chars, a curiosity-gap line that makes someone tap (no 'Part N', no hashtags). "
        "`hook_line` is the first spoken line (<= 14 words) written in the chosen hook style. "
        "`comment_cta` is a one-line on-screen/caption ask that is DIFFERENT in wording for every premise "
        "(not always 'Tag a friend who...'; e.g. 'Which one are you?', 'Send this to the culprit', 'Rate the excuse /10', 'Be honest, who is this?').\n\n"
        "Return ONLY JSON:\n"
        '{"premises":[{"slot":"morning_0900","title":"...","hook_line":"...","hook_framework":"confession",'
        '"problem":"1-2 sentences","escalation":["beat 1","beat 2"],"twist":"1 sentence","lesson":"1 short sentence",'
        '"setting_hint":"concrete Indian place + props","characters":["MainDoodle","CalmFriend"],'
        '"props_used":["phone","chai_cup"],"comment_cta":"...","topical_hook":"headline or \'\' if evergreen"}]}'
    )
    return system_prompt, user_prompt


# ---------------------------------------------------------------------------
# Validation + episode construction
# ---------------------------------------------------------------------------


def _clean_str(val: Any, limit: int = 400) -> str:
    return scrub_text(re.sub(r"\s+", " ", str(val or "")).strip())[:limit]


def _clip_title(title: str) -> str:
    title = _clean_str(title, 120)
    title = re.sub(r"\s*#\w+", "", title).strip(" -|:")
    if len(title) <= TITLE_MAX:
        return title
    cut = title[:TITLE_MAX].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut if len(cut) >= 15 else title[:TITLE_MAX].rstrip()


def _snake(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").lower()).strip("_")[:32]


def validate_premise(raw: Any, plan_cell: dict[str, Any], frameworks: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    title = _clip_title(raw.get("title") or "")
    problem = _clean_str(raw.get("problem"), 420)
    twist = _clean_str(raw.get("twist"), 300)
    hook = _clean_str(raw.get("hook_line") or raw.get("hook"), 160)
    esc_raw = raw.get("escalation")
    if isinstance(esc_raw, str):
        esc_raw = [esc_raw]
    escalation = [_clean_str(x, 260) for x in (esc_raw or []) if _clean_str(x, 260)][:3]
    if len(title) < 8 or len(problem) < 20 or len(twist) < 8 or len(escalation) < 2 or len(hook.split()) < 3:
        return None
    blob = f"{title} {problem} {twist} {hook}"
    if _KIDDY_RE.search(blob):
        return None
    fw = str(raw.get("hook_framework") or "").strip()
    if fw not in frameworks:
        fw = ""
    roles: list[str] = []
    for c in raw.get("characters") or []:
        c = str(c).strip()
        match = next((r for r in VALID_ROLES if r.lower() == c.lower()), None)
        if match and match not in roles:
            roles.append(match)
    if len(roles) < 2:
        roles = ["MainDoodle", "CalmFriend", "HyperFriend"] if plan_cell["runtime_mode"] != "cringe_tease" else ["MainDoodle", "CalmFriend", "ChillFriend"]
    props = [p for p in (_snake(x) for x in (raw.get("props_used") or [])) if p][:6]
    return {
        "title": title,
        "hook_line": hook,
        "hook_framework": fw,
        "problem": problem,
        "escalation": escalation,
        "twist": twist,
        "lesson": _clean_str(raw.get("lesson"), 160),
        "setting_hint": _clean_str(raw.get("setting_hint"), 220),
        "characters": roles[:4],
        "props_used": props,
        "comment_cta": _clean_str(raw.get("comment_cta"), 120),
        "topical_hook": _clean_str(raw.get("topical_hook"), 160),
    }


def build_episode(
    premise: dict[str, Any],
    cell: dict[str, Any],
    episode_id: int,
    *,
    ctx: dict[str, Any] | None,
    now: dt.datetime,
) -> dict[str, Any]:
    track = cell["runtime_mode"]
    pl_slug, pl_name, _ = TRACK_PLAYLISTS.get(track, (DEFAULT_PLAYLIST_SLUG, DEFAULT_PLAYLIST_NAME, ""))
    ep: dict[str, Any] = {
        "episode_id": episode_id,
        "episode_code": f"EP{episode_id:02d}",
        "rank": episode_id,
        "day": cell["day"],
        "scheduled_date": cell["scheduled_date"],
        "slot": cell["slot"],
        "publish_time_ist": cell["publish_time_ist"],
        "playlist_key": pl_slug,
        "playlist_slug": pl_slug,
        "playlist_name": pl_name,
        "genre": TRACK_GENRE[track],
        "runtime_mode": track,
        "setting_hint": premise["setting_hint"],
        "title": premise["title"],
        "hook_line": premise["hook_line"],
        "problem": premise["problem"],
        "escalation": premise["escalation"],
        "twist": premise["twist"],
        "lesson": premise["lesson"],
        "comment_cta": premise["comment_cta"],
        "next_tease": "",
        "characters": premise["characters"],
        "props_used": premise["props_used"],
        "status": "pending",
        "video_path": None,
        "youtube_url": None,
        "instagram_url": None,
        "facebook_url": None,
        "engine": "zinker_v2",
        "premise_source": "queue_extender",
        "created_at": now.isoformat(timespec="seconds"),
    }
    if premise.get("hook_framework"):
        ep["hook_framework"] = premise["hook_framework"]
    if premise.get("topical_hook"):
        ep["trend_topic"] = premise["topical_hook"]
        ep["trend_source"] = "daily_context"
    if ctx and ctx.get("sources"):
        ep["context_sources"] = list(ctx["sources"])
    return ep


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

LLMJson = Callable[[str, str], tuple[Any, str]]


def replenish(
    cfg: Any,
    state: dict[str, Any],
    *,
    llm_json: LLMJson | None,
    client: Any | None = None,
    dry_run: bool = False,
    now: dt.datetime | None = None,
    force_count: int | None = None,
    ctx: dict[str, Any] | None = None,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Mutate `state["episodes"]` in place with new pending premises; return a summary dict. Never raises."""
    now = now or get_ist_now()
    summary: dict[str, Any] = {"ok": True, "dry_run": dry_run, "added": 0, "episode_ids": []}
    try:
        episodes = state.setdefault("episodes", [])
        if not isinstance(episodes, list):
            return {**summary, "ok": False, "reason": "episodes_not_a_list"}
        pending = [e for e in episodes if isinstance(e, dict) and _is_pending(e)]
        n = force_count if force_count is not None else decide_batch_size(len(pending))
        summary.update({"pending_before": len(pending), "planned": n})
        if n <= 0:
            return {**summary, "skipped": True, "reason": "queue_full"}

        launch_raw = str(state.get("launch_start_date") or getattr(cfg, "launch_start_date", "") or "")
        try:
            launch = dt.date.fromisoformat(launch_raw)
        except ValueError:
            launch = None
        slot_times = {k: v.time_ist for k, v in (getattr(cfg, "slots", None) or {}).items()} or None
        plan = plan_slots(episodes, n, now=now, launch_start=launch, slot_times=slot_times)
        summary["planned_cells"] = [(p["scheduled_date"], p["slot"]) for p in plan]
        if dry_run:
            return {**summary, "skipped": True, "reason": "dry_run"}
        if llm_json is None:
            return {**summary, "skipped": True, "reason": "llm_unavailable"}

        brain = load_brain(cfg)
        bible = load_bible(cfg)
        frameworks = hook_frameworks(brain)
        if ctx is None:
            ctx = get_daily_context(cfg, client=client, now=now, allow_network=allow_network)
        ctx_txt = context_block(ctx)
        summary["context_sources"] = list((ctx or {}).get("sources") or [])

        digest = episode_digest(episodes, 40)
        existing_titles = [str(e.get("title") or "") for e in episodes if isinstance(e, dict)]
        existing_hooks = [str(e.get("hook_line") or e.get("hook") or "") for e in episodes if isinstance(e, dict)]

        accepted: list[tuple[dict[str, Any], dict[str, Any]]] = []  # (premise, cell)
        remaining = list(plan)
        rejected_notes: list[str] = []
        llm_src = ""
        for attempt in range(2):
            if not remaining:
                break
            sys_p, usr_p = build_premise_prompts(
                plan=remaining,
                digest=digest,
                brain=brain,
                bible=bible,
                ctx_block=ctx_txt,
                rejected=rejected_notes or None,
            )
            parsed, llm_src = llm_json(usr_p, sys_p)
            items = (parsed or {}).get("premises") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
            if not isinstance(items, list):
                items = []
            next_remaining: list[dict[str, Any]] = []
            used_idx: set[int] = set()
            for cell in remaining:
                # match by slot among unused items, in order
                pick = None
                for i, raw in enumerate(items):
                    if i in used_idx:
                        continue
                    if isinstance(raw, dict) and str(raw.get("slot") or cell["slot"]) not in (cell["slot"], ""):
                        continue
                    prem = validate_premise(raw, cell, frameworks)
                    used_idx.add(i)
                    if prem is None:
                        continue
                    pool_titles = existing_titles + [p["title"] for p, _ in accepted]
                    pool_hooks = existing_hooks + [p["hook_line"] for p, _ in accepted]
                    dup_t, sc_t, m_t = near_duplicate(prem["title"], pool_titles, threshold=0.55)
                    dup_h, sc_h, m_h = near_duplicate(prem["hook_line"], pool_hooks, threshold=0.7)
                    dup_p, sc_p, m_p = near_duplicate(prem["problem"], [str(e.get("problem") or "") for e in episodes if isinstance(e, dict)], threshold=0.7)
                    if dup_t or dup_h or dup_p:
                        rejected_notes.append(f"{prem['title']} (too close to: {m_t or m_h or m_p})")
                        summary["rejected_duplicates"] = summary.get("rejected_duplicates", 0) + 1
                        continue
                    pick = prem
                    break
                if pick is None:
                    next_remaining.append(cell)
                else:
                    accepted.append((pick, cell))
            remaining = next_remaining

        if not accepted:
            return {**summary, "reason": "llm_returned_no_valid_premises", "llm": llm_src}

        next_id = max((_ep_int(e) for e in episodes if isinstance(e, dict)), default=0) + 1
        added_ids: list[int] = []
        accepted.sort(key=lambda pc: (pc[1]["scheduled_date"], SLOTS.index(pc[1]["slot"])))
        for prem, cell in accepted:
            ep = build_episode(prem, cell, next_id, ctx=ctx, now=now)
            # `characters` holds internal role ids (MainDoodle...), which are not public text: check prose only.
            prose = {k: v for k, v in ep.items() if k not in {"characters", "episode_code", "playlist_key", "playlist_slug"}}
            if has_name(json.dumps(prose, ensure_ascii=False)):
                summary["rejected_names"] = summary.get("rejected_names", 0) + 1
                continue
            episodes.append(ep)
            added_ids.append(next_id)
            next_id += 1
        summary.update(
            {
                "added": len(added_ids),
                "episode_ids": added_ids,
                "unfilled_cells": len(remaining),
                "llm": llm_src,
                "pending_after": len(pending) + len(added_ids),
                "first_date": min((c["scheduled_date"] for _, c in accepted), default=None),
                "last_date": max((c["scheduled_date"] for _, c in accepted), default=None),
            }
        )
        return summary
    except Exception as exc:  # pragma: no cover - defensive: the queue extender must never crash the batch run
        return {**summary, "ok": False, "reason": f"exception: {type(exc).__name__}: {str(exc)[:160]}"}


__all__ = [
    "BASE_BATCH",
    "MAX_BATCH",
    "MIN_PENDING_THRESHOLD",
    "SLOT_TRACK",
    "TRACK_KEYS",
    "build_episode",
    "build_premise_prompts",
    "decide_batch_size",
    "plan_slots",
    "replenish",
    "validate_premise",
]

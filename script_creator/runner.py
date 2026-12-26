"""Daily script preparation. Only --live mutates channel state; this entry point never publishes."""

import argparse
import copy
import datetime as dt
import heapq
import json

from core.shared.util import atomic_write_json
from core.scripts_store import has_prepared_script
from script_creator.agents.model import Models
from script_creator.agents.topic_critic import select
from script_creator.agents.script_writer import adapter
from script_creator.config import (
    CATEGORIES,
    GENRES,
    TINY,
    VERSION,
    knowledge,
    TOPIC_TARGET,
    SCRIPT_TARGET,
)
from script_creator.graph import research_graph, editorial_graph, INVALID
from script_creator.metrics import summary
from script_creator.state import fingerprint, Deferred
from script_creator import reserve


def writable(ep, today):
    if (
        ep.get("status") != "pending"
        or ep.get("quarantined")
        or ep.get("scheduled_date") != today
    ):
        return False
    if any(
        ep.get(k)
        for k in (
            "custom_storyline",
            "user_storyline",
            "manual_script",
            "creator_locked",
            "youtube_url",
            "instagram_url",
            "facebook_url",
            "video_path",
            "storage_video_url",
            "youtube_scheduled_at",
            "facebook_scheduled_at",
            "instagram_scheduled_at",
            "last_uploaded_at",
        )
    ):
        return False
    return True


def eligible(ep, channel, today):
    if not writable(ep, today):
        return False
    meta = ep.get("creator", {})
    if (
        meta
        and not has_prepared_script(ep, channel)
        and not ep.get(reserve.script_field(channel))
    ):
        return meta.get("without_script") == fingerprint(ep)
    if meta:
        if meta.get("selected"):
            return False
        return meta["date"] != today and meta["hash"] == fingerprint(ep)
    expected = knowledge("legacy_auto").get(channel, {}).get(str(ep["episode_id"]))
    if expected or has_prepared_script(ep, channel):
        return fingerprint(ep) == expected
    return (
        ep.get("premise_source") in ("queue_extender", "script_creator")
        or ep.get("topic_source") in ("llm_queue", "script_creator")
        or str(ep.get("llm_source", "")).startswith(("groq:", "gemini:"))
    )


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
        llm_source="script_creator",
        hook=topic["angle"],
        topic_source="script_creator",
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
            premise_source="script_creator",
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


def from_reserve(runner, original, item, playlists, today, visual_reserve):
    cfg = runner.cfg
    data = item["data"]
    topic = data["topic"]
    story = copy.deepcopy(data["story"])
    ep = prepare_episode(cfg, original, topic, playlists)
    adapter(cfg.slug).apply(ep, story)
    meta = data["meta"]
    ep.update(
        critic_score=meta["score"],
        hook=story["scenes"][0]["narration"],
        updated_at=runner.now().isoformat(),
    )
    ep["creator"] = dict(
        meta,
        selected=True,
        date=today,
        prepared_on=meta["date"],
        reserve_id=item["id"],
        hash=fingerprint(ep),
        reserve=visual_reserve(ep),
    )
    return ep


def slots(cfg, episodes, today):
    """Count occupied slots, including uploads and creator-owned work. Allocate missing IDs only on success."""
    entries = [
        e
        for e in episodes
        if e.get("scheduled_date") == today and e.get("slot") in cfg.slots
    ]
    next_id = max((int(e["episode_id"]) for e in episodes), default=0) + 1
    day = (
        dt.date.fromisoformat(today) - dt.date.fromisoformat(cfg.launch_start_date)
    ).days + 1
    for key, slot in list(cfg.slots.items())[:cfg.daily_quota]:
        match = [e for e in entries if e["slot"] == key]
        if match:
            if len(match) == 1 and eligible(match[0], cfg.slug, today):
                yield match[0]
        elif day > 0 and len({e["slot"] for e in entries}) < cfg.daily_quota:
            new = dict(
                episode_id=next_id,
                scheduled_date=today,
                slot=key,
                publish_time_ist=slot.time_ist,
                day=day,
                week=(day - 1) // 7 + 1,
                status="pending",
                topic_source="script_creator",
            )
            if cfg.slug == TINY:
                new.update(sequence_no=next_id)
            else:
                new.update(
                    episode_code=f"ZK-{next_id:03}", rank=next_id, engine="zinker_v2"
                )
            yield new
            next_id += 1


def refill(ask, channel, journal, targets, context, save):
    """Append alternatives, retaining old journal indices, category choices and retry limits."""
    assignments = journal["assignments"]
    attempts = journal.setdefault("refills", {})
    gaps = {}
    for ep in targets:
        eid = str(ep["episode_id"])
        group = assignments.get(eid, [])
        if attempts.get(eid, 0) >= 2 or any(
            f"{eid}:{i}" not in journal["rejected"] for i in range(len(group))
        ):
            continue
        gaps[eid] = group[0]["category"] if group else None
    if not gaps:
        return []
    prior = [topic for group in assignments.values() for topic in group]
    required = {c for c in gaps.values() if c}
    used = set(context["used"]) | {t["category"] for t in prior}
    used_cards = {t.get("card") for t in prior}
    used_cards.update(context.get("recent_cards", []))
    cards = {
        key: card
        for key, card in knowledge("evergreen").items()
        if key not in used_cards
        and any(
            c in CATEGORIES[channel] and c not in used - required
            for c in card["categories"]
        )
    }
    if not cards:
        return []
    # A category can run out of cards. Keep its preference only when there
    # is another source left, otherwise let the critic fill the slot freely.
    for eid, category in gaps.items():
        if category and not any(
            category in card["categories"] for card in cards.values()
        ):
            gaps[eid] = None
    required = {c for c in gaps.values() if c}
    options = select(
        ask,
        channel,
        [],
        context["titles"] + [t["title"] for t in prior],
        context["recent"][-30:] + [[t["title"], t["angle"][:60]] for t in prior],
        context["metrics"],
        sorted(used - required),
        len(cards),
        cards=cards,
        required=sorted(required),
        allow_best=True,
    )
    added = set()
    # Allocate constrained slots first. A source is used at most once per day.
    for eid, category in sorted(gaps.items(), key=lambda pair: pair[1] is None):
        for group in options:
            topic = group[0]
            if topic["card"] in used_cards or (
                category and topic["category"] != category
            ):
                continue
            if not category and topic["category"] in used:
                continue
            assignments.setdefault(eid, []).append(topic)
            attempts[eid] = attempts.get(eid, 0) + 1
            used_cards.add(topic["card"])
            used.add(topic["category"])
            added.add(eid)
            break
    save()
    return [ep for ep in targets if str(ep["episode_id"]) in added]


def production_queue(targets, journal):
    """Order eligible episodes by remaining work, deadline and review score."""
    queue = []
    for pos, ep in enumerate(targets):
        eid = str(ep["episode_id"])
        selection = journal.get("selected", {}).get(eid, {})
        choices = journal.get("assignments", {}).get(eid, [])
        active = [
            journal["progress"].get(f"{eid}:{i}", {})
            for i in range(len(choices))
            if f"{eid}:{i}" not in journal["rejected"]
        ]
        rank = min(
            (
                0
                if p.get("job")
                else 1
                if p.get("art")
                else 2
                if p.get("selected") or p.get("draft")
                else 3
                if p.get("facts")
                else 4
                for p in active
            ),
            default=5,
        )
        score = selection.get("score") or max(
            (t.get("score", 0) for t in choices), default=0
        )
        heapq.heappush(
            queue,
            (
                rank,
                ep["scheduled_date"],
                ep.get("publish_time_ist") or "",
                -score,
                pos,
                ep,
            ),
        )
    while queue:
        yield heapq.heappop(queue)[-1]


def run(
    runner,
    *,
    live=False,
    preview=False,
    status=False,
    ep_id=None,
    ask=None,
    state=None,
    recovery_only=False,
    stock_only=False,
    stock_target=reserve.CAPACITY,
    catchup_slot=None,
    include_future_today=False,
):
    cfg = runner.cfg
    now = runner.now()
    today = now.date().isoformat()
    path = cfg.paths.data_dir / "creator_daily.json"
    journal = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if status:
        report = {
            k: v
            for k, v in journal.items()
            if k
            in (
                "date",
                "approved",
                "errors",
                "calls",
                "rejected",
                "rejection_reasons",
                "refills",
                "refill_error",
                "review_diagnostics",
                "selected",
            )
        }
        report["reserve_count"] = len(journal.get("fifo", []))
        report["reserve_days"] = report["reserve_count"] // cfg.daily_quota
        report["stocked"] = journal.get("stocked", 0)
        report["stock_error"] = journal.get("stock_error")
        for ep in runner.load_episodes()["episodes"]:
            meta = ep.get("creator")
            if meta and meta["date"] == journal.get("date"):
                images = list(meta.get("images", {}).values())
                report.setdefault("production", {})[str(ep["episode_id"])] = dict(
                    status=ep.get("status"),
                    estimated_neurons=meta.get("estimated_neurons"),
                    retries=sum(bool(img.get("retried")) for img in images),
                    image_reviews=[img.get("status") for img in images],
                )
        return report
    if journal.get("date") != today or journal.get("version") != VERSION:
        prior = journal
        journal = dict(
            date=today,
            version=VERSION,
            approved={},
            errors={},
            calls=0,
            rejected=[],
            progress={},
            fifo=journal.get("fifo", []),
            alternates=journal.get("alternates", []),
        )
        if prior.get("version") == VERSION:
            for eid, selection in prior.get("selected", {}).items():
                token = selection["token"]
                pending = prior.get("progress", {}).get(token)
                if pending and pending.get("selected") and eid not in prior["approved"]:
                    journal.setdefault("selected", {})[eid] = selection
                    journal["progress"][token] = pending
                    journal.setdefault("assignments", {})[eid] = prior["assignments"][
                        eid
                    ]
            # Keep verified evergreen work through one provider outage. Never
            # carry a stale news topic or a rejected draft into a new day.
            for token, pending in prior.get("progress", {}).items():
                eid, _, index = token.partition(":")
                choices = prior.get("assignments", {}).get(eid, [])
                if (
                    not index.isdecimal()
                    or int(index) >= len(choices)
                    or not choices[int(index)].get("card")
                    or not pending.get("facts")
                    or pending.get("selected")
                    or eid in prior["approved"]
                    or eid in prior.get("carry", {})
                    or token in prior.get("rejected", [])
                ):
                    continue
                journal.setdefault("carry", {})[eid] = prior["date"]
                journal.setdefault("assignments", {})[eid] = [choices[int(index)]]
                journal["progress"][f"{eid}:0"] = pending
    if stock_only and state is None:
        state = runner.load_episodes()
    if state is None:
        state = runner.load_episodes()
        if live:
            runner._sync_episode_edits(state, dry_run=False)
    episodes = state["episodes"]
    long_file = cfg.paths.data_dir / "long_episodes.json"
    longs = (
        json.loads(long_file.read_text(encoding="utf8"))["episodes"]
        if long_file.exists()
        else []
    )
    before = list(journal.get("fifo", []))
    fifo = reserve.reconcile(cfg, journal, episodes, longs, stock_target)
    if live and before != fifo:
        atomic_write_json(path, journal)
    restored = []
    if live and not stock_only:
        for ep in episodes:
            if (
                (ep_id is None or ep["episode_id"] == ep_id)
                and writable(ep, today)
                and reserve.restore(journal, cfg.slug, ep)
            ):
                restored.append(ep["episode_id"])
        if restored or not cfg.paths.scripts_file.exists():
            runner.save_episodes(state)
    targets = list(slots(cfg, episodes, today))
    # Yesterday's selected stories retain their own dates and IDs.
    for ep in episodes:
        eid = str(ep["episode_id"])
        selection = journal.get("selected", {}).get(eid)
        carry_date = journal.get("carry", {}).get(eid)
        if (
            selection
            and (ep.get("scheduled_date") or today) < today
            and writable(ep, ep["scheduled_date"])
            and fingerprint(ep) == selection.get("original_hash")
            and ep.get("creator_pending")
        ):
            targets.append(ep)
        elif (
            carry_date
            and ep.get("creator_pending") == carry_date
            and eligible(ep, cfg.slug, carry_date)
        ):
            targets.append(ep)
    if stock_only:
        targets = []
    # Keep empty-slot IDs stable across partial success. Never reuse an occupied ID.
    reserved = journal.setdefault("slot_ids", {})
    taken = {e["episode_id"] for e in episodes}
    for ep in targets:
        if ep in episodes:
            continue
        eid = reserved.get(ep["slot"])
        if eid is None or eid in taken:
            eid = max([0, *taken, *reserved.values()]) + 1
        reserved[ep["slot"]] = eid
        taken.add(eid)
        ep["episode_id"] = eid
        if cfg.slug == TINY:
            ep["sequence_no"] = eid
        else:
            ep.update(episode_code=f"ZK-{eid:03}", rank=eid)
    if ep_id is not None:
        targets = [e for e in targets if e["episode_id"] == ep_id]
    catchup = catchup_slot is not None
    if catchup:
        targets = [
            e
            for e in targets
            if (catchup_slot == "all" or e["slot"] == catchup_slot)
            and not runner._is_quota_blocked(e)
            and (
                include_future_today
                or runner._slot_publish_datetime(e["scheduled_date"], e["slot"], e)
                <= now + dt.timedelta(minutes=20)
            )
        ]
        targets = list(production_queue(targets, journal))
    out = dict(
        date=today,
        channel=cfg.slug,
        restored=restored,
        reserve_count=len(fifo),
        stocked=0,
        used_backups=[],
        planned=[e["episode_id"] for e in targets],
        approved=[],
        deferred={},
    )
    if not live and not preview:
        return out
    if preview and ep_id is not None and not targets:
        out["existing"] = next((e for e in episodes if e["episode_id"] == ep_id), None)

    def remaining():
        return max(0, stock_target - len(fifo))

    def can_stock():
        return (
            live
            and ep_id is None
            and not catchup
            and not recovery_only
            and remaining()
            and journal["calls"] < 48
            and journal.get("stock_attempts", 0) < 4
            and (stock_only or not journal.get("stock_attempts"))
        )

    if not targets and not can_stock():
        return out
    limit = max(0, 48 - journal["calls"])
    model = ask

    def save(**fields):
        journal.update(fields)
        if live:
            atomic_write_json(path, journal)

    def call(*args, **kwargs):
        if journal["calls"] >= 48:
            raise Deferred("Daily model budget")
        save(calls=journal["calls"] + 1)
        nonlocal model
        try:
            if model is None:
                model = Models(cfg, limit)
            reply = model(*args, **kwargs)
        except (OSError, RuntimeError) as exc:
            raise Deferred("Model unavailable") from exc
        if not isinstance(reply, dict) or not reply:
            raise Deferred("Model unavailable")
        return reply

    playlists = json.loads(cfg.paths.playlists_file.read_text(encoding="utf8"))[
        "playlists"
    ]
    recent = sorted(
        [e for e in episodes if e.get("scheduled_date", "") <= today],
        key=lambda e: e.get("scheduled_date", ""),
    )[-90:]
    used = [
        e.get("creator", {}).get("category")
        for e in episodes
        if e.get("scheduled_date") == today and e not in targets
    ]
    context = dict(
        titles=[e.get("title", "") for e in episodes + longs]
        + [item["data"]["topic"]["title"] for item in fifo],
        recent=[
            [e.get("title"), str(e.get("hook") or e.get("hook_line") or "")[:70]]
            for e in recent
        ],
        metrics=summary(cfg),
        used=[v for v in used if v],
        limit=len(targets),
        allow_best=True,
    )

    def reject(ep, reason):
        eid = str(ep["episode_id"])
        out["deferred"][eid] = journal["errors"][eid] = reason
        if live and ep in episodes:
            ep["creator_pending"] = journal.get("carry", {}).get(eid, today)
            runner.save_episodes(state)
        save()

    assignments = journal.setdefault("assignments", {})
    # The previous policy discarded scripts below 90. Give the strongest
    # rejected editorial topic one fresh draft under the new policy, once.
    if live and not recovery_only:
        for ep in targets:
            eid = str(ep["episode_id"])
            if eid in journal.get("policy_retries", []):
                continue
            retries = [
                (topic["score"], f"{eid}:{i}")
                for i, topic in enumerate(assignments.get(eid, []))
                if journal.get("rejection_reasons", {}).get(f"{eid}:{i}")
                in (
                    "Script failed editorial gate",
                    "Invalid quotation or insufficient independent evidence",
                )
                and topic.get("card")
                and f"{eid}:{i}" in journal["rejected"]
            ]
            if retries:
                journal["rejected"].remove(max(retries)[1])
                journal.setdefault("policy_retries", []).append(eid)
                save()
    missing = [ep for ep in targets if str(ep["episode_id"]) not in assignments]
    requested = targets[:]
    outages = [
        ep for ep in requested
        if reserve.provider_failure(journal["errors"].get(str(ep["episode_id"])))
    ]
    if catchup and live and outages and (fifo or any(
        reserve.saved_score(ep, cfg.slug) for ep in outages
    )):
        # A missed slot gets a reviewed standby before another provider retry.
        requested = outages
        recovery_only = True
    if recovery_only:
        missing = []
        targets = []
        out["deferred"] = {
            str(e["episode_id"]): journal["errors"].get(
                str(e["episode_id"]), "Missing script"
            )
            for e in requested
        }

    def research_missing():
        context["limit"] = len(missing)
        carried = {str(e["episode_id"]) for e in targets if e["scheduled_date"] < today}
        context["used"].extend(
            group[0]["category"]
            for eid, group in assignments.items()
            if group and eid not in carried
        )
        context["titles"].extend(
            t["title"] for eid in carried for t in assignments.get(eid, [])
        )
        try:
            ranked = research_graph(call, cfg.slug, now, context, save).invoke(
                {"candidates": journal.get("candidates", [])}
            )
            assignments.update(
                {
                    str(ep["episode_id"]): group
                    for ep, group in zip(missing, ranked["selection"])
                }
            )
            save()
        except (Deferred, *INVALID) as exc:
            for ep in missing:
                reject(ep, "Research unavailable: " + type(exc).__name__)
            return not isinstance(exc, Deferred)
        return True

    def visual_reserve(ep):
        return 12 * len(
            {
                e["slot"]
                for e in episodes + requested
                if e.get("scheduled_date") == today
                and e.get("slot") in cfg.slots
                and e.get("status") == "pending"
                and e["slot"] != ep["slot"]
            }
        )

    def install(original, ep):
        reserve.remember(journal, cfg.slug, ep)
        if cfg.slug == TINY:
            ep["playlist_order"] = 1 + max(
                (
                    int(e.get("playlist_order") or 0)
                    for e in episodes
                    if e is not original and e.get("playlist_key") == ep["playlist_key"]
                ),
                default=0,
            )
        if original in episodes:
            original.clear()
            original.update(ep)
        else:
            episodes.append(ep)
        runner.save_episodes(state)

    def process(original, spare_topic=None, *, offline=False):
        spare = spare_topic is not None
        eid = str(original["episode_id"])
        reason = journal["errors"].get(eid, "No qualifying category")
        choices = [spare_topic] if spare else assignments.get(eid, [])
        selection = journal.setdefault("selected", {}).get(eid)
        for i, topic in enumerate(choices):
            token = f"{eid}:{i}"
            if selection and selection["token"] != token:
                continue
            if token in journal["rejected"]:
                continue
            progress = {} if spare else journal["progress"].setdefault(token, {})

            def checkpoint(
                stage, fields, *, _progress=progress, _token=token, _topic=topic
            ):
                if spare:
                    return
                _progress.update(fields, stage=stage)
                if stage == "write" and fields.get("selected"):
                    score_val = (
                        fields.get("assessment") or fields.get("feedback") or {}
                    ).get("score", 0)
                    journal["selected"][eid] = dict(
                        token=_token,
                        title=_topic["title"],
                        score=score_val,
                        original_hash=fingerprint(original),
                    )
                    if live:
                        original["creator_pending"] = today
                        if original not in episodes:
                            episodes.append(original)
                        runner.save_episodes(state)
                save()

            try:
                ep = prepare_episode(cfg, original, topic, playlists)
                if offline:
                    from script_creator.validators.visual import compose
                    if not progress.get("selected") or not progress.get("art") or not progress.get("facts"):
                        return
                    saved_score = (
                        progress.get("assessment") or progress.get("feedback") or {}
                    ).get("score", 0)
                    if saved_score < SCRIPT_TARGET or progress.get("review", {}).get("issues") not in (
                        None, [], ["Unsafe, repeated, missing or out-of-order shot"]
                    ):
                        return
                    composed = compose(cfg.slug, topic["category"], progress["draft"], progress["art"])
                    offline_assessment = {}
                    normalized = adapter(cfg.slug).normalize(ep, composed, cfg, offline_assessment)
                    for sc, raw in zip(normalized["scenes"], composed["scenes"], strict=True):
                        sc.update(
                            review_image=raw["review_image"],
                            visual_version=raw["visual_version"],
                        )
                        if "deity" in raw:
                            sc["deity"] = raw["deity"]
                    result = dict(
                        progress,
                        job=normalized,
                        assessment=offline_assessment or progress.get("assessment") or {},
                    )
                else:
                    graph = editorial_graph(call, cfg, ep, topic, checkpoint)
                    result = graph.invoke(progress or {"revisions": 0, "repairs": 0})
                story = result["job"]
                adapter(cfg.slug).apply(ep, story)
                score = (
                    result.get("assessment") or result.get("feedback") or {}
                ).get("score", 0)
                revisions = result.get("revisions", 0)
                repairs = result.get("repairs", 0)
                ep.update(
                    critic_score=score,
                    hook=story["scenes"][0]["narration"],
                    updated_at=runner.now().isoformat(),
                )
                ep["creator"] = dict(
                    date=today,
                    version=VERSION,
                    hash=fingerprint(ep),
                    category=topic["category"],
                    source=topic["news"],
                    card=topic.get("card"),
                    facts=result["facts"],
                    score=score,
                    revisions=revisions,
                    prompt_repairs=repairs,
                    topic_score=topic["score"],
                    topic_fallback=topic["score"] < TOPIC_TARGET,
                    selected=True,
                    script_fallback=score < SCRIPT_TARGET,
                    prompt_score=result.get("prompt_score"),
                    reserve=visual_reserve(ep),
                )
            except (Deferred, *INVALID) as exc:
                if offline:
                    return
                reason = (
                    str(exc)[:100]
                    if isinstance(exc, Deferred)
                    else "Invalid editorial output " + type(exc).__name__
                )
                if spare or reserve.provider_failure(reason):
                    break
                if progress.get("selected"):
                    # A visual failure must never discard the accepted narration.
                    journal.setdefault("review_diagnostics", {})[token] = dict(
                        stage="visual",
                        findings=str(progress.get("review") or reason)[:500],
                    )
                    for field in ("art", "repairs", "review", "ranked_art"):
                        progress.pop(field, None)
                    progress["stage"] = "write"
                    save()
                    break
                if progress.get("assessment") or progress.get("feedback") or progress.get("review"):
                    journal.setdefault("review_diagnostics", {})[token] = dict(
                        score=(
                            progress.get("assessment") or progress.get("feedback") or {}
                        ).get("score"),
                        findings=str(
                            progress.get("review")
                            or (progress.get("assessment") or {}).get("findings")
                            or progress.get("feedback", {}).get("notes", [])
                        )[:500],
                    )
                journal.setdefault("rejection_reasons", {})[token] = reason
                journal["rejected"].append(token)
                journal["progress"].pop(token, None)
                save()
                continue
            if live:
                if runner.now().date().isoformat() != today:
                    out["deferred"][eid] = "IST day changed"
                    return
                if spare:
                    item = reserve.pack(cfg.slug, topic, story, ep["creator"])
                    checked = reserve.available({"fifo": fifo + [item]}, cfg.slug, episodes, longs, stock_target)
                    if item not in checked:
                        save(stock_error="Duplicate or invalid reserve story")
                        return
                    fifo[:] = checked
                    journal["stocked"] = journal.get("stocked", 0) + 1
                    out["stocked"] += 1
                    journal["progress"].pop(token, None)
                    journal.pop("stock_error", None)
                    save()
                    return
                install(original, ep)
            out["approved"].append(ep if preview else ep["episode_id"])
            journal["approved"][eid] = dict(
                score=score, category=topic["category"], revisions=revisions
            )
            journal["errors"].pop(eid, None)
            out["deferred"].pop(eid, None)
            journal["progress"].pop(token, None)
            save()
            return
        if spare:
            save(stock_error=reason)
        else:
            reject(original, reason)

    # An interrupted visual job must get its chance before a new topic search
    # can spend the remaining quota. Stop once a due Short can be rendered.
    if live and catchup and not recovery_only:
        for original in outages:
            process(original, offline=True)
            if out["approved"]:
                return out
    if not catchup and missing and not research_missing():
        targets = [e for e in targets if e not in missing]
    searched = False
    for original in targets:
        if catchup and original in missing and not searched:
            searched = True
            if not research_missing():
                break
        process(original)
        if catchup and out["approved"]:
            return out
        if catchup and live and reserve.provider_failure(
            out["deferred"].get(str(original["episode_id"]))
        ) and (fifo or reserve.saved_score(original, cfg.slug)):
            # Do not spend the remaining upload window retrying other agents.
            recovery_only = True
            break
    if (
        not recovery_only
        and out["deferred"]
        and runner.now().date().isoformat() == today
    ):
        context["recent_cards"] = [
            e.get("creator", {}).get("card") for e in recent[-21:]
        ]
        deferred = [e for e in targets if str(e["episode_id"]) in out["deferred"]]
        try:
            replacements = refill(call, cfg.slug, journal, deferred, context, save)
        except (Deferred, *INVALID) as exc:
            save(
                refill_error=str(exc)
                if isinstance(exc, Deferred)
                else type(exc).__name__
            )
        else:
            for original in replacements:
                process(original)
                if catchup and out["approved"]:
                    return out
    if not live or runner.now().date().isoformat() != today:
        return out

    # Recover a reviewed narration and its complete storyboard without another API call.
    failed = [
        e for e in requested
        if reserve.provider_failure(out["deferred"].get(str(e["episode_id"])))
    ]
    if catchup:
        for original in failed:
            process(original, offline=True)
            if out["approved"]:
                print(f"[recovery] Validated saved storyboard for {out['approved']}")
                return out

    # Serve the oldest eligible script. Prefer a different category within each day.
    occupied = {
        e.get("creator", {}).get("category")
        for e in episodes
        if e.get("scheduled_date") == today
    }
    for original in requested:
        eid = str(original["episode_id"])
        if eid not in out["deferred"] or not fifo or (
            eid in journal.get("selected", {}) and original not in failed
        ):
            continue
        item = next(
            (r for r in fifo if r["data"]["meta"]["category"] not in occupied), fifo[0]
        )
        ep = from_reserve(runner, original, item, playlists, today, visual_reserve)
        meta = ep["creator"]
        install(original, ep)
        occupied.add(meta["category"])
        fifo.remove(item)
        reserve.reconcile(cfg, journal, episodes, longs)
        out["reserve_count"] = len(fifo)
        journal["approved"][eid] = dict(
            score=meta["score"],
            category=meta["category"],
            reserve_id=item["id"],
            reason=out["deferred"].pop(eid),
        )
        journal["errors"].pop(eid, None)
        for token in list(journal["progress"]):
            if token.startswith(eid + ":"):
                del journal["progress"][token]
        out["approved"].append(ep["episode_id"])
        out["used_backups"].append(ep["episode_id"])
        save()
        if catchup:
            break

    if (catchup or ep_id is not None) and not out["approved"]:
        # A provider outage must not strand a signed, complete original script.
        for original in heapq.nlargest(len(failed), failed, key=lambda e: reserve.saved_score(e, cfg.slug)):
            score = reserve.saved_score(original, cfg.slug)
            if not score or not eligible(original, cfg.slug, today):
                continue
            eid = str(original["episode_id"])
            ep = copy.deepcopy(original)
            try:
                story = ep[reserve.script_field(cfg.slug)]
                if cfg.slug == TINY:
                    story = dict(scenes=story, takeaway=ep.get("takeaway", ""))
                adapter(cfg.slug).normalize(ep, copy.deepcopy(story), cfg)
            except INVALID:
                continue
            ep.pop("creator_pending", None)
            ep["creator"] = dict(date=today, version=VERSION, selected=True,
                                 hash=fingerprint(ep), score=score, saved_backup=True,
                                 reserve=visual_reserve(ep))
            reserve.remember(journal, cfg.slug, ep)
            original.clear()
            original.update(ep)
            runner.save_episodes(state)
            journal["approved"][eid] = dict(score=score, saved_backup=True, reason=out["deferred"].pop(eid))
            journal["errors"].pop(eid, None)
            out["approved"].append(ep["episode_id"])
            out["used_backups"].append(ep["episode_id"])
            save()
            print(f"[recovery] Restored saved backup for episode {eid}")
            break

    # Only spend leftover editorial calls after today's slots. Never create a fourth slot.
    if can_stock() and not out["deferred"]:
        save(stock_attempts=journal.get("stock_attempts", 0) + 1)
        try:
            previous = [t for group in assignments.values() for t in group]
            options = select(
                call,
                cfg.slug,
                [],
                context["titles"] + [t["title"] for t in previous],
                context["recent"][-30:]
                + [
                    [r["data"]["topic"]["title"], r["data"]["topic"]["angle"][:60]]
                    for r in fifo
                ]
                + [[t["title"], t["angle"][:60]] for t in previous],
                context["metrics"],
                sorted(occupied - {None}),
                remaining(),
                evergreen=True,
                allow_best=True,
            )
            if not options:
                save(stock_error="No distinct evergreen topic")
            for group in options:
                if not remaining() or runner.now().date().isoformat() != today:
                    break
                topic = dict(group[0], evergreen_reserve=True)
                # Virtual identities never enter the episode tracker or manifest.
                virtual = dict(episode_id=0, slot="reserve", scheduled_date=today)
                process(virtual, spare_topic=topic)
                if "unavailable" in journal.get("stock_error", ""):
                    break
        except (Deferred, *INVALID) as exc:
            save(
                stock_error=str(exc)[:100]
                if isinstance(exc, Deferred)
                else type(exc).__name__
            )
    out["reserve_count"] = len(fifo)
    return out


def morning(runner, result):
    """Finish due slots from reserves before attempting long-form text only."""
    cfg = runner.cfg
    day = runner.now().date().isoformat()
    state = runner.load_episodes()
    for eid in list(result["deferred"]):
        recovered = run(runner, live=True, state=state, ep_id=int(eid),
                        recovery_only=True, catchup_slot="all", include_future_today=True)
        if recovered["approved"]:
            result["deferred"].pop(eid)
            result["approved"].extend(recovered["approved"])
    ready = {e.get("slot") for e in state["episodes"]
             if e.get("scheduled_date") == day and not e.get("quarantined")
             and (e.get("status") in ("generated", "scheduled", "uploaded")
                  or (not e.get("creator_pending") and has_prepared_script(e, cfg.slug)))}
    result["missing_slots"] = sorted(set(cfg.slots) - ready)
    result["reserve_count"] = run(runner, status=True)["reserve_count"]
    if result["missing_slots"]:
        print("::warning::Morning scripts still missing " + ", ".join(result["missing_slots"]))
        return

    def prepare():
        if cfg.slug == TINY:
            from tinygenius.long_runner import run_long_step
            return run_long_step(runner, dry_run=False, mode="script")
        from zinker.long_runner import run_long_step
        return run_long_step(runner, dry_run=False, script_only=True)

    try:
        result["long_script"] = prepare()
    except Exception as exc:
        print("::warning::Long script pending " + type(exc).__name__)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", choices=list(CATEGORIES), required=True)
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--stock-only", action="store_true")
    parser.add_argument("--ep", type=int)
    modes = parser.add_mutually_exclusive_group()
    for mode in ("dry-run", "preview", "live", "status"):
        modes.add_argument("--" + mode, action="store_true")
    args = parser.parse_args()
    from core.runner import BasePipelineRunner, ChannelRegistry, _resolve_plugin_class

    cfg = ChannelRegistry.load(args.channel)
    runner = BasePipelineRunner(
        cfg,
        _resolve_plugin_class(cfg.creative_plugin)(cfg),
        registry=ChannelRegistry.load_all(),
    )
    try:
        result = run(
            runner,
            live=args.live,
            preview=args.preview,
            status=args.status,
            ep_id=args.ep,
            stock_only=args.stock_only,
        )
        if args.stock_only and result["reserve_count"] < reserve.CAPACITY:
            print(f"::warning::Reserve below target {result['reserve_count']}/{reserve.CAPACITY}")
        if args.live and args.today and args.ep is None:
            morning(runner, result)
        print(runner.redact(json.dumps(result, ensure_ascii=False, indent=2)))
    finally:
        runner.close()


if __name__ == "__main__":
    main()

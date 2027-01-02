"""Run a pipeline module without sending its output or secrets to Actions."""

import json
import os
import re
import subprocess
import sys
from collections import Counter, deque

from core.ci.cloud_state import connection
from core.monitoring.stages import collect_timings, summarize_timings

_ALLOWED_MODULE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SAFE_REASON_RE = re.compile(r"^[A-Za-z0-9 .,_:'/-]{1,80}$")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
_SECRET_TOKEN_RE = re.compile(
    r"(?i)(?:bearer\s+\S+|sk-[A-Za-z0-9_-]+|gsk_[A-Za-z0-9_-]+|AIza[A-Za-z0-9_-]+|"
    r"(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*\S+|"
    r"[A-Za-z0-9_+/=-]{28,})"
)

_REASON_PREFIXES = (
    # Existing contracts
    ("Every line needs", "caption or Telugu missing"),
    ("Use familiar English", "missing English mix"),
    ("Replace repeated", "repetition"),
    ("One narrator", "dialogue"),
    ("Use Narrator", "speaker"),
    ("Tell one connected", "repetitive opening"),
    # Zinker story_voice.review() messages
    ("Keep the narrator outside", "first_person_narrator"),
    ("Retell the exchange indirectly", "quoted_dialogue"),
    ("Break long sentences", "sentence_too_long"),
    ("Trim to one connected", "word_count_over_limit"),
    ("End on the funny discovery", "moral_or_cta_ending"),
    # Tiny Genius / story_review.py messages
    ("Retell the whole thought in simple spoken Telugu", "telugu_language_mix"),
    ("Remove modern props and forced English", "devotional_modern_prop"),
    ("Use source_verse numbers", "verse_order_invalid"),
    ("Use eight scenes and a natural title", "serial_title_or_scene_count"),
    ("Finish the sentence with a living verb", "abrupt_telugu_ending"),
)

_LONG_VALUE_REASONS = (
    "Deep dive generation deferred: missing JSON",
    "Not enough independent sources for deep dive",
    "Insufficient grounded facts",
    "No unique outline",
    "Fact review failed",
    "Malformed act",
)

_VALUE_ERR_PREFIX = r"(?:[A-Za-z0-9_.]+\.)?(?:ValueError|LongDraftDeferred): "
_LONG_VALUE_PREFIX_RE = re.compile(rf"^{_VALUE_ERR_PREFIX}")

_LONG_GROUNDED_FACTS_RE = re.compile(
    rf"^{_VALUE_ERR_PREFIX}(Insufficient grounded facts "
    r"\(sources=\d{1,5}, raw=\d{1,5}, bad_idx=\d{1,5}, mismatch=\d{1,5}, "
    r"short=\d{1,5}, quotes=\d{1,5}, urls=\d{1,5}\))$"
)

_LONG_SOURCES_RE = re.compile(
    rf"^{_VALUE_ERR_PREFIX}(Not enough independent sources for deep dive "
    r"\(ref_ok=[01], queries_total=\d{1,3}, queries_dedup=\d{1,3}, "
    r"raw=\d{1,5}, drop_non_https=\d{1,5}, drop_no_body=\d{1,5}, "
    r"drop_dup_host=\d{1,5}, drop_syndicated=\d{1,5}, drop_unsafe=\d{1,5}, "
    r"accepted=\d{1,5}, hosts=\d{1,5}, "
    r"search_status=(?:ok_rows|ok_empty|http_challenge|http_error|timeout|exception|unknown)\))$"
)

_LLM_JSON_FAIL_RE = re.compile(
    r"::warning::llm_json_fail\s+provider=([a-z0-9_.:/-]{1,40})\s+"
    r"reason=(quota_deferred|circuit_open|truncated|parse_failed|type_mismatch|empty|http_[1-5][0-9]{2})\s+"
    r"expected=([A-Za-z|]{1,32})\s+chars=([0-9]{1,8})(?:\s|$)"
)

_STORY_REV_PAUSED_RE = re.compile(
    r"::warning::(Paused script preparation \(story_revision\))(?:\.|\s|$)"
)

_SCRIPT_PREP_PAUSED_RE = re.compile(
    r"::warning::(Paused script preparation)(?:\.|\s|$)"
)

_LONG_STAGED_ART_DROPPED_RE = re.compile(
    r"::warning::long_staged_art_dropped\s+episode_id=([0-9]{1,8})\s+"
    r"scenes=\[([0-9,\s]{1,80})\](?:\s|$)"
)

_DUE_CHECK_FAILED_RE = re.compile(
    r"::warning::Due check failed(?:\.|:\s*|\s+|$)(.*)$"
)
_SAFE_ERROR_CLASS_RE = re.compile(r"^([A-Za-z0-9.]{1,80}(?:Error|Exception))(?::|\s|$)")
_DUP_SLOT_RE = re.compile(
    r"::warning::(duplicate_slot_rows?)\s+slot=([A-Za-z0-9_-]{1,64})\s+"
    r"date=([0-9-]+)\s+ids=([0-9,]{1,80})\s+selected=([0-9]+)(?:\s|$)"
)
_DUP_SLOT_TRACKER_RE = re.compile(
    r"::warning::(duplicate_slot_rows?)\s+(?:tracker=([A-Za-z0-9_.-]{1,64})\s+)?"
    r"date=([0-9-]+)\s+slot=([A-Za-z0-9_-]{1,64})\s+ids=([0-9,]{1,80})"
    r"(?:\s+selected=([0-9]+))?(?:\s|$)"
)

_SAFE_CODE_RE = re.compile(r"^[a-z0-9_:-]{1,48}$")
_SAFE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_OUTCOME_PLATFORM_KEYS = frozenset({"yt", "youtube", "ig", "instagram", "fb", "facebook"})

_MANGA_EXACT_REASONS = (
    "Repetition or length issue",
    "Malformed manga script",
)

_MANGA_DUP_WORD = (
    r"(?:\d{1,3}|unique|duplicates?|lines?|panels?|at|in|of|and|count|"
    r"expected|got|found|repeats?|repeated)"
)
_MANGA_WC_WORD = (
    r"(?:\d{1,4}|words?|outside|out|of|range|expected|target|between|and|to|"
    r"min|max|too|low|high|short|long|limit|got|found)"
)


def _manga_pattern(prefix, word, sep):
    phrase = rf"{word}(?:{sep}+{word})*"
    return re.compile(
        rf"^{re.escape(prefix)}(?:(?::|\s)+{phrase})?(?:\s*\({phrase}\))?$",
        re.I,
    )


_MANGA_STRUCTURED_RES = (
    (
        "Duplicate manga line",
        _manga_pattern("Duplicate manga line", _MANGA_DUP_WORD, r"[\s,:;/–-]"),
    ),
    (
        "Manga word count",
        _manga_pattern("Manga word count", _MANGA_WC_WORD, r"[\s,:;./–-]"),
    ),
)

_NON_FAILURE_WARNINGS = (
    "long_illustrator_fallback",
    "manga_replenish_deferred",
    "llm_json_fail",
    "story_revision_paused",
    "script_prep_paused",
    "pipeline_outcome",
)

_NON_PRIMARY_REASONS = frozenset(
    {
        "quota deferred",
        "duplicate_slot_row",
        "duplicate_slot_rows",
        "illustrator_fallback",
        "long_staged_art_dropped",
        "due_check_failed",
    }
)


def _manga_value_reason(line):
    match = _LONG_VALUE_PREFIX_RE.match(line)
    if not match:
        return None
    msg = line[match.end() :].strip()
    if msg in _MANGA_EXACT_REASONS:
        return msg
    for prefix, pattern in _MANGA_STRUCTURED_RES:
        if msg == prefix or re.match(rf"^{re.escape(prefix)}(?:$|[\s:,(])", msg):
            if len(msg) <= 80 and pattern.fullmatch(msg):
                return msg
            return prefix
    return None


def _sanitize_module(name):
    return name if isinstance(name, str) and _ALLOWED_MODULE_RE.fullmatch(name) else "unknown"


def _sanitize_reason(raw, limit=80):
    text = str(raw or "").strip()
    if not text:
        return "validation"
    for prefix, code in _REASON_PREFIXES:
        if text.startswith(prefix):
            return code
    # Reject raw payloads containing URLs, secret-like tokens, or env assignments.
    if _URL_RE.search(text) or _SECRET_TOKEN_RE.search(text) or "=" in text:
        return "validation"
    cleaned = re.sub(r"\s+", " ", text).replace("::", " ").strip()
    cleaned = cleaned[:limit].strip(" .,-:")
    if cleaned and _SAFE_REASON_RE.fullmatch(cleaned):
        return cleaned
    return "validation"


def _sanitize_annotation_value(value, limit=80):
    text = re.sub(r"[\r\n%]+", " ", str(value or "")).strip()
    text = text.replace("::", " ")
    return text[:limit]


def _parse_pipeline_outcome(line):
    stripped = str(line or "").strip()
    if "pipeline_outcome" not in stripped:
        return None
    if stripped.startswith("pipeline_outcome "):
        candidate = stripped[len("pipeline_outcome "):].strip()
    elif stripped.startswith("{"):
        candidate = stripped
    else:
        return None
    try:
        payload = json.loads(candidate)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("event") != "pipeline_outcome" and payload.get("kind") != "pipeline_outcome" and "pipeline_outcome" not in payload:
        return None
    event = {"warning": "pipeline_outcome"}
    for field in ("channel", "slot", "action", "outcome"):
        val = payload.get(field)
        if isinstance(val, str) and _SAFE_CODE_RE.fullmatch(val):
            event[field] = val
    target_date = payload.get("target_date")
    if isinstance(target_date, str) and _SAFE_DATE_RE.fullmatch(target_date):
        event["target_date"] = target_date
    matched = payload.get("matched")
    if type(matched) is int and 0 <= matched <= 10000:
        event["matched"] = matched
    selected_ids = payload.get("selected_ids")
    if isinstance(selected_ids, list):
        event["selected_ids"] = [
            x for x in selected_ids[:20] if type(x) is int and 0 <= x <= 10_000_000
        ]
    skipped = payload.get("skipped_reason")
    if isinstance(skipped, str) and skipped.strip():
        event["skipped_reason"] = skipped if _SAFE_CODE_RE.fullmatch(skipped) else _sanitize_reason(skipped, 48)
    platforms = payload.get("platforms")
    if isinstance(platforms, dict):
        safe_platforms = {
            k: v
            for k, v in platforms.items()
            if isinstance(k, str) and k in _OUTCOME_PLATFORM_KEYS and type(v) is bool
        }
        if safe_platforms:
            event["platforms"] = safe_platforms
    return event


def diagnostic(line):
    match = re.fullmatch(r"manga_stage_failed (script|images|audio|render|youtube|follow_up) ([A-Za-z0-9_]{1,60})", line.strip())
    if match:
        return {"reason": "manga_" + match[1] + "_failed", "exception": match[2]}
    # Keep only structural evidence. Never persist a traceback's source or raw message.
    frame = re.search(
        r'File "(?:[^"]*/)?([a-zA-Z_0-9]+[.]py)", line ([0-9]+), in ([A-Za-z_0-9<>]+)',
        line,
    )
    if frame:
        return {"file": frame[1], "line": int(frame[2]), "function": frame[3]}
    stage_miss = re.match(
        rf"^{_VALUE_ERR_PREFIX}(Deep dive generation deferred: missing JSON \([a-z0-9_:]+\))$",
        line,
    )
    if stage_miss:
        return {"reason": stage_miss[1]}
    sources_miss = _LONG_SOURCES_RE.match(line)
    if sources_miss:
        return {"reason": sources_miss[1]}
    grounded_miss = _LONG_GROUNDED_FACTS_RE.match(line)
    if grounded_miss:
        return {"reason": grounded_miss[1]}
    val_prefix = _LONG_VALUE_PREFIX_RE.match(line)
    if val_prefix:
        val_msg = line[val_prefix.end() :]
        for reason in _LONG_VALUE_REASONS:
            if val_msg.startswith(reason):
                return {"reason": reason}
    manga_reason = _manga_value_reason(line)
    if manga_reason:
        return {"reason": manga_reason}
    llm_fail = _LLM_JSON_FAIL_RE.search(line)
    if llm_fail:
        return {
            "warning": "llm_json_fail",
            "provider": llm_fail[1],
            "reason": llm_fail[2],
            "expected": llm_fail[3],
            "chars": int(llm_fail[4]),
        }
    story_rev_paused = _STORY_REV_PAUSED_RE.search(line)
    if story_rev_paused:
        return {
            "warning": "story_revision_paused",
            "reason": story_rev_paused[1],
        }
    script_prep_paused = _SCRIPT_PREP_PAUSED_RE.search(line)
    if script_prep_paused:
        return {
            "warning": "script_prep_paused",
            "reason": script_prep_paused[1],
        }
    art_dropped = _LONG_STAGED_ART_DROPPED_RE.search(line)
    if art_dropped:
        scenes = [int(x) for x in re.findall(r"[0-9]+", art_dropped[2])][:20]
        return {
            "warning": "long_staged_art_dropped",
            "episode_id": int(art_dropped[1]),
            "scenes": scenes,
            "reason": "long_staged_art_dropped",
        }
    due_failed = _DUE_CHECK_FAILED_RE.search(line)
    if due_failed:
        tail = due_failed[1].strip()
        event = {"warning": "due_check_failed", "reason": "Due check failed"}
        err_cls = _SAFE_ERROR_CLASS_RE.match(tail)
        if err_cls:
            event["error"] = err_cls[1]
        for key in ("outcome", "channel"):
            m = re.search(rf"\b{key}=([a-z0-9_-]{{1,40}})(?:\s|$)", tail)
            if m and _SAFE_CODE_RE.fullmatch(m[1]):
                event[key] = m[1]
        td = re.search(r"\btarget_date=([0-9]{4}-[0-9]{2}-[0-9]{2})(?:\s|$)", tail)
        if td and _SAFE_DATE_RE.fullmatch(td[1]):
            event["target_date"] = td[1]
        return event
    long_fb = re.search(
        r"::warning::long_illustrator_fallback act=([0-9]+) reason=([a-z0-9_]+)",
        line,
    )
    if long_fb:
        return {
            "warning": "long_illustrator_fallback",
            "act": int(long_fb[1]),
            "reason": long_fb[2],
        }
    manga_defer = re.search(
        r"::warning::manga_replenish_deferred reason=([a-z0-9_]+)(?:\s|$)",
        line,
    )
    if manga_defer:
        return {
            "warning": "manga_replenish_deferred",
            "reason": manga_defer[1],
        }
    story_rev = re.match(r"^(?:[A-Za-z_0-9.]+\.)?StoryRevision:\s*(.*)$", line)
    if story_rev:
        return {"exception": "StoryRevision", "reason": _sanitize_reason(story_rev[1])}
    error = re.match(
        r"^([A-Za-z_0-9.]+(?:Error|Exception|Exit)|(?:[A-Za-z0-9_.]+\.)?LongDraftDeferred):",
        line,
    )
    if error:
        return {"exception": error[1]}
    outcome = _parse_pipeline_outcome(line)
    if outcome:
        return outcome
    dup = _DUP_SLOT_RE.search(line)
    if dup:
        return {
            "slot": dup[2],
            "date": dup[3],
            "ids": dup[4],
            "selected": int(dup[5]),
            "reason": dup[1],
        }
    dup_tracker = _DUP_SLOT_TRACKER_RE.search(line)
    if dup_tracker:
        event = {
            "slot": dup_tracker[4],
            "date": dup_tracker[3],
            "ids": dup_tracker[5],
            "reason": dup_tracker[1],
        }
        if dup_tracker[2]:
            event["tracker"] = dup_tracker[2]
        if dup_tracker[6] is not None:
            event["selected"] = int(dup_tracker[6])
        return event
    illustrator = re.search(
        r"::warning::illustrator_fallback\s+category=([A-Za-z0-9_-]{1,40})\s+reason=([^\s]+)",
        line,
    )
    if illustrator:
        return {
            "category": _sanitize_annotation_value(illustrator[1], 40),
            "detail": _sanitize_reason(illustrator[2], 60),
            "reason": "illustrator_fallback",
        }
    slot = re.search(r"::warning::([a-z0-9_]+) story unavailable [(]([^)]*)[)]", line)
    if slot:
        return {
            "slot": slot[1],
            "reason": _sanitize_reason(slot[2]),
        }
    if "AI quota deferred" in line:
        return {"reason": "quota deferred"}
    unfilled = re.search(r"Unfilled slots:\s*([a-z0-9_,\s-]+)", line, re.I)
    if unfilled:
        slots = [s for s in re.findall(r"[a-z0-9_]+", unfilled[1].lower()) if s]
        event = {"reason": "unfilled slots"}
        if slots:
            event["slots"] = slots[:12]
        return event


def _is_primary_failure_event(event):
    if not isinstance(event, dict):
        return False
    if event.get("warning") in _NON_FAILURE_WARNINGS:
        return False
    reason = event.get("reason")
    if reason in _NON_PRIMARY_REASONS:
        return False
    return bool(reason)


def _collect_events(lines, *, maxlen=120):
    events = deque(maxlen=maxlen)
    pinned_primary = None
    pinned_exception = None
    for line in lines:
        event = diagnostic(line)
        if not event:
            continue
        if pinned_primary is None and _is_primary_failure_event(event):
            pinned_primary = event
        elif (
            pinned_exception is None
            and event.get("exception")
            and event.get("exception") != "subprocess.CalledProcessError"
        ):
            pinned_exception = event
        events.append(event)
    event_list = list(events)
    pin = pinned_primary if pinned_primary is not None else pinned_exception
    if pin is not None and not any(e is pin for e in event_list):
        event_list.insert(0, pin)
    return event_list


def _primary_failure(events):
    slot_reasons = [
        f"{e['slot']}:{e['reason']}"
        for e in events
        if e.get("slot") and e.get("reason") and e.get("reason") not in ("duplicate_slot_row", "duplicate_slot_rows")
    ]
    if slot_reasons:
        slots = ",".join(
            dict.fromkeys(
                e["slot"]
                for e in events
                if e.get("slot") and e.get("reason") not in ("duplicate_slot_row", "duplicate_slot_rows")
            )
        )
        return _sanitize_annotation_value(slots or "none", 60), _sanitize_annotation_value("; ".join(dict.fromkeys(slot_reasons)), 120)
    unfilled = next((e for e in events if e.get("reason") == "unfilled slots"), None)
    if unfilled:
        slots = ",".join(unfilled.get("slots") or ()) or "none"
        return _sanitize_annotation_value(slots, 60), "unfilled slots"
    reason = next(
        (
            e["reason"]
            for e in events
            if e.get("reason")
            and e.get("reason") not in _NON_PRIMARY_REASONS
            and e.get("warning") not in _NON_FAILURE_WARNINGS
        ),
        None,
    )
    if reason:
        return "none", _sanitize_annotation_value(reason, 260)
    exc = next(
        (e["exception"] for e in events if e.get("exception") and e["exception"] != "subprocess.CalledProcessError"),
        None,
    )
    if exc:
        return "none", _sanitize_annotation_value(exc, 80)
    fallback = next((e["exception"] for e in events if e.get("exception")), None)
    if fallback:
        return "none", _sanitize_annotation_value(fallback, 80)
    return "none", "nonzero_exit"


def _emit_annotations(module, returncode, events):
    safe_mod = _sanitize_module(module)
    seen = set()
    emitted = 0
    for event in events:
        if emitted >= 10:
            break
        reason = event.get("reason")
        if reason in ("duplicate_slot_row", "duplicate_slot_rows"):
            key = ("dup", event.get("slot"), event.get("date"), event.get("ids"))
            if key in seen:
                continue
            seen.add(key)
            bits = [
                f"module={safe_mod}",
                f"slot={_sanitize_annotation_value(event.get('slot'), 40)}",
                f"date={_sanitize_annotation_value(event.get('date'), 20)}",
                f"ids={_sanitize_annotation_value(event.get('ids'), 60)}",
            ]
            if "tracker" in event:
                bits.append(f"tracker={_sanitize_annotation_value(event.get('tracker'), 40)}")
            if "selected" in event:
                bits.append(f"selected={event.get('selected')}")
            bits.append(f"reason={reason}")
            print("::warning::" + " ".join(bits))
            emitted += 1
        elif reason == "long_staged_art_dropped":
            key = ("art_dropped", event.get("episode_id"), tuple(event.get("scenes") or ()))
            if key in seen:
                continue
            seen.add(key)
            print(
                f"::warning::module={safe_mod} "
                f"episode_id={event.get('episode_id')} "
                f"scenes={event.get('scenes')} "
                f"reason=long_staged_art_dropped"
            )
            emitted += 1
        elif reason == "illustrator_fallback":
            key = ("illustrator", event.get("category"), event.get("detail"))
            if key in seen:
                continue
            seen.add(key)
            print(
                f"::warning::module={safe_mod} "
                f"category={_sanitize_annotation_value(event.get('category'), 40)} "
                f"detail={_sanitize_annotation_value(event.get('detail'), 60)} "
                f"reason=illustrator_fallback"
            )
            emitted += 1
        elif event.get("slot") and reason:
            key = ("slot", event.get("slot"), reason)
            if key in seen:
                continue
            seen.add(key)
            level = "error" if returncode else "warning"
            print(
                f"::{level}::module={safe_mod} slot={_sanitize_annotation_value(event.get('slot'), 40)} "
                f"reason={_sanitize_annotation_value(reason, 80)} exit={returncode}"
            )
            emitted += 1
    if returncode:
        slot_label, primary_reason = _primary_failure(events)
        print(
            f"::error::module={safe_mod} exit={returncode} "
            f"slot={slot_label} reason={primary_reason}"
        )


def _write_step_summary(module, returncode, events):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path or summary_path == os.devnull:
        return
    if not returncode and not events:
        return
    safe_mod = _sanitize_module(module)
    lines = [f"### Run diagnostics: `{safe_mod}` (exit `{returncode}`)"]
    if returncode:
        slot_label, primary_reason = _primary_failure(events)
        lines.append(f"- Primary failure: slot=`{slot_label}`, reason=`{primary_reason}`")
    reason_counts = Counter()
    for event in events:
        if event.get("reason") in ("duplicate_slot_row", "duplicate_slot_rows"):
            dup_bits = [
                f"slot=`{_sanitize_annotation_value(event.get('slot'), 40)}`",
                f"date=`{_sanitize_annotation_value(event.get('date'), 20)}`",
                f"ids=`{_sanitize_annotation_value(event.get('ids'), 60)}`",
            ]
            if "tracker" in event:
                dup_bits.append(f"tracker=`{_sanitize_annotation_value(event.get('tracker'), 40)}`")
            if "selected" in event:
                dup_bits.append(f"selected=`{event.get('selected')}`")
            lines.append(f"- Warning: `{event.get('reason')}` " + " ".join(dup_bits))
        elif event.get("warning") == "long_staged_art_dropped":
            lines.append(
                f"- Warning: `long_staged_art_dropped` "
                f"episode_id=`{event.get('episode_id')}` "
                f"scenes=`{event.get('scenes')}`"
            )
        elif event.get("warning") == "due_check_failed":
            due_bits = []
            for key in ("error", "outcome", "channel", "target_date"):
                if key in event:
                    due_bits.append(f"{key}=`{_sanitize_annotation_value(event[key], 48)}`")
            suffix = (" " + " ".join(due_bits)) if due_bits else ""
            lines.append(f"- Warning: `due_check_failed`{suffix}")
        elif event.get("warning") == "script_prep_paused":
            lines.append(
                f"- Warning: `script_prep_paused` "
                f"reason=`{_sanitize_annotation_value(event.get('reason'), 80)}`"
            )
        elif event.get("reason") == "illustrator_fallback":
            lines.append(
                f"- Warning: `illustrator_fallback` "
                f"category=`{_sanitize_annotation_value(event.get('category'), 40)}` "
                f"detail=`{_sanitize_annotation_value(event.get('detail'), 60)}`"
            )
        elif event.get("warning") == "long_illustrator_fallback":
            lines.append(
                f"- Warning: `long_illustrator_fallback` "
                f"act=`{event.get('act')}` "
                f"reason=`{_sanitize_annotation_value(event.get('reason'), 60)}`"
            )
        elif event.get("warning") == "llm_json_fail":
            lines.append(
                f"- Warning: `llm_json_fail` "
                f"provider=`{_sanitize_annotation_value(event.get('provider'), 40)}` "
                f"reason=`{_sanitize_annotation_value(event.get('reason'), 40)}` "
                f"expected=`{_sanitize_annotation_value(event.get('expected'), 32)}` "
                f"chars=`{event.get('chars')}`"
            )
        elif event.get("warning") == "story_revision_paused":
            lines.append(
                f"- Warning: `story_revision_paused` "
                f"reason=`{_sanitize_annotation_value(event.get('reason'), 80)}`"
            )
        elif event.get("warning") == "pipeline_outcome":
            summary_bits = []
            for key in ("channel", "slot", "target_date", "action", "outcome", "matched", "skipped_reason"):
                if key in event:
                    summary_bits.append(f"{key}=`{_sanitize_annotation_value(event[key], 48)}`")
            if "selected_ids" in event:
                summary_bits.append(f"selected_ids=`{event['selected_ids']}`")
            if "platforms" in event:
                summary_bits.append(f"platforms=`{event['platforms']}`")
            lines.append("- Outcome: " + " ".join(summary_bits))
        elif event.get("warning") == "manga_replenish_deferred":
            lines.append(
                f"- Warning: `manga_replenish_deferred` "
                f"reason=`{_sanitize_annotation_value(event.get('reason'), 60)}`"
            )
        elif event.get("slot") and event.get("reason"):
            lines.append(
                f"- Slot `{_sanitize_annotation_value(event.get('slot'), 40)}`: "
                f"`{_sanitize_annotation_value(event.get('reason'), 80)}`"
            )
        elif event.get("reason") == "unfilled slots":
            slots = ", ".join(event.get("slots") or ()) or "unknown"
            lines.append(f"- Unfilled slots: `{_sanitize_annotation_value(slots, 120)}`")
        elif event.get("reason") == "quota deferred":
            reason_counts["quota deferred"] += 1
        elif event.get("exception") and event.get("reason"):
            lines.append(
                f"- Exception: `{_sanitize_annotation_value(event.get('exception'), 80)}` "
                f"(`{_sanitize_annotation_value(event.get('reason'), 80)}`)"
            )
        elif event.get("reason"):
            lines.append(f"- Reason: `{_sanitize_annotation_value(event.get('reason'), 260)}`")
        elif event.get("exception"):
            lines.append(f"- Exception: `{_sanitize_annotation_value(event.get('exception'), 80)}`")
        elif event.get("file"):
            lines.append(
                f"- Frame: `{_sanitize_annotation_value(event.get('file'), 60)}:{event.get('line')}` "
                f"in `{_sanitize_annotation_value(event.get('function'), 60)}`"
            )
    for label, count in reason_counts.items():
        lines.append(f"- `{label}` x{count}")
    try:
        with open(summary_path, "a", encoding="utf8") as out:
            out.write("\n".join(lines) + "\n\n")
    except OSError:
        pass


def main():
    module, *args = sys.argv[1:]
    with subprocess.Popen(
        [sys.executable, "-u", "-m", module, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        env=dict(os.environ, GITHUB_STEP_SUMMARY=os.devnull, SHORT_STAGE_TIMING="1"),
    ) as child:
        totals = Counter()
        event_list = _collect_events(collect_timings(child.stdout, totals), maxlen=120)
    summarize_timings(totals)
    if child.returncode:
        from core.monitoring.events import record
        record("failed_steps")
    if child.returncode or event_list:
        _emit_annotations(module, child.returncode, event_list)
        _write_step_summary(module, child.returncode, event_list)
        try:
            channel = os.environ["AI_CHANNEL"]
            key = (
                "diagnostics/"
                + os.environ["GITHUB_RUN_ID"]
                + "/"
                + os.environ["GITHUB_RUN_ATTEMPT"]
                + "/"
                + _sanitize_module(module)
                + ".json"
            )
            connection(channel).object(
                key,
                json.dumps({"exit": child.returncode, "events": event_list}).encode(),
            )
            print("Private diagnostics saved in Supabase", key)
        except Exception as exc:
            print("::warning::Private diagnostics unavailable", type(exc).__name__)
    raise SystemExit(child.returncode)


if __name__ == "__main__":
    main()

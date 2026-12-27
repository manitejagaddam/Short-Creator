"""Reserve before sending. Retain uncertain charges, reconcile reported token counts."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import logging
from pathlib import Path
import math
import os
import re
import sys
import time
import uuid
import urllib.request
import urllib.error
from contextvars import ContextVar
from functools import wraps
from zoneinfo import ZoneInfo

import requests

from core.monitoring.events import record
from core.shared.quota_store import transaction

log = logging.getLogger(__name__)


def _channels():
    # Lazy import avoids circular dependency with core.config -> llm_router -> ai_quota.
    from core.config import ChannelRegistry

    return tuple(cfg.slug for cfg in ChannelRegistry.load_all())


def __getattr__(name):
    if name == "CHANNELS":
        return _channels()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass(frozen=True)
class Limits:
    daily: int
    requests: int
    tpm: int
    rpm: int


def limits(provider, model):
    if provider == "groq":
        config = json.loads(os.getenv("AI_GROQ_LIMITS") or "{}")
        return Limits(
            *(
                max(0, min(v, int(config.get(k, v))))
                for k, v in (("tpd", 200000), ("rpd", 100), ("tpm", 8000), ("rpm", 10))
            )
        )
    if provider == "cloudflare":
        return Limits(10000, 10000, 0, 0)
    # Shared Gemini project by default. These are operational ceilings, not a
    # claim that every project has the same allocation. Zero disables a model.
    overrides = json.loads(os.getenv("AI_GEMINI_LIMITS") or "{}")
    cfg = overrides.get(model, overrides.get("*", {}))
    return Limits(
        *(
            max(0, int(cfg.get(k, v)))
            for k, v in (
                ("tpd", 200000),
                ("rpd", 10 if "tts" in model else 20),
                ("tpm", 10000),
                ("rpm", 3 if "tts" in model else 5),
            )
        )
    )


_work = ContextVar("ai_work", default=None)


def workload(kind):
    """Explicit scope for programmatic callers. CLI flags cover rendering threads."""

    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            text_only = kind == "long" and (
                kwargs.get("script_only") is True or kwargs.get("mode") == "script"
            )
            token = _work.set("long_script" if text_only else kind)
            try:
                return fn(*args, **kwargs)
            finally:
                _work.reset(token)

        return call

    return decorate


def context():
    args = sys.argv[1:]
    channel = os.getenv("AI_CHANNEL")
    if "--channel" in args:
        channel = args[args.index("--channel") + 1]
    if channel not in _channels():
        channel = "zinker" if "zinker" in sys.argv[0].lower() else "tiny_genius"
    if _work.get():
        return channel, _work.get()
    if any(arg.startswith("--long-") for arg in args):
        return channel, "long"
    if any(
        arg in args
        for arg in (
            "--sync-insights",
            "--sunday-analytics",
            "--trend-daily",
            "--collect",
            "--preview",
            "--prepare-script-batch",
        )
    ):
        return channel, "other"
    return channel, os.getenv("AI_WORKLOAD") or "short"


def active(row, now):
    stamp = row["at"]
    if row["provider"] == "groq":
        return stamp > now - 86400
    zone = (
        timezone.utc
        if row["provider"] == "cloudflare"
        else ZoneInfo("America/Los_Angeles")
    )
    return (
        datetime.fromtimestamp(stamp, zone).date()
        == datetime.fromtimestamp(now, zone).date()
    )


def _account_hash(secret):
    return hashlib.sha256(str(secret).encode()).hexdigest()[:20]


def _extract_api_key(provider, url="", headers=None):
    header_map = {str(k).lower(): str(v).strip() for k, v in (headers or {}).items()}
    if provider == "groq":
        auth = header_map.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""
    if provider == "gemini":
        key = header_map.get("x-goog-api-key", "")
        if key:
            return key
        if url and "key=" in str(url):
            from urllib.parse import parse_qs, urlsplit

            vals = parse_qs(urlsplit(str(url)).query).get("key", [])
            return vals[0].strip() if vals else ""
    return ""


def _is_dedicated_pool(provider, pool, rows, channel):
    """Separate API keys never share token/request budgets across channels.

    Legacy unhashed pools (e.g. 'groq' or 'gemini:<model>') and any hashed pool
    actively used by more than one channel retain the cross-channel floor.
    """
    if provider == "groq":
        keyed = pool.startswith("groq:")
    elif provider == "gemini":
        keyed = pool.count(":") >= 2
    else:
        return True
    if not keyed:
        return False
    return not any(r.get("channel") != channel for r in rows)


def fits(rows, provider, channel, work, field, amount, cap, *, pool=""):
    used = sum(r[field] for r in rows)
    if used + amount > cap:
        return False
    shorts = {
        c: sum(r[field] for r in rows if r["channel"] == c and r["work"] == "short")
        for c in _channels()
    }
    if provider == "cloudflare":
        # Each account has its own 10k pool. Non-Short traffic only uses surplus
        # once all seven primaries have media ready (checked separately).
        if field == "units" and os.getenv("ZINKER_MANGA_JOB") == "1":
            # A noon manga run must leave two full ten-scene Shorts intact.
            return used + amount + 4000 <= cap
        return True
    dedicated = _is_dedicated_pool(provider, pool, rows, channel)
    groq_tokens = provider == "groq" and field == "units"
    floor = (
        min(65000, int(cap * 0.4))
        if groq_tokens
        else (min(32, int(cap * 0.4)) if provider == "groq" else int(cap * 0.4))
    )
    if work == "short":
        if dedicated:
            # Separate per-channel API key: let Shorts use 100% of this key's cap.
            return True
        return (
            used
            + amount
            + sum(max(0, floor - v) for c, v in shorts.items() if c != channel)
            <= cap
        )
    if groq_tokens:
        # Allow a 10-call long episode + retry; keeps 2*65k Shorts floor + 25k buffer intact.
        ceiling = 45000 if work in ("long", "long_script") else 10000
        if (
            sum(
                r[field]
                for r in rows
                if r["work"].removesuffix("_script") == work.removesuffix("_script")
            )
            + amount
            > ceiling
        ):
            return False
    if dedicated:
        reserve = max(0, floor - shorts.get(channel, 0))
    else:
        reserve = sum(max(0, floor - v) for v in shorts.values())
    if groq_tokens:
        reserve += min(25000, int(cap * 0.125))
    return used + amount + reserve <= cap


def opening_neurons(state, now):
    opening = state.get("opening", {})
    if (
        opening.get("utc_day")
        == datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    ):
        return opening["neurons"]
    return 0


def admit(state, row, quota, now):
    today_utc = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    dropped_opening = False
    raw_opening = state.get("opening")
    if raw_opening is not None and (
        not isinstance(raw_opening, dict) or raw_opening.get("utc_day") != today_utc
    ):
        state.pop("opening", None)
        dropped_opening = True
    # Keep the trailing minute even when a provider day resets.
    recent = [
        r for r in state.get("events", []) if r["at"] > now - 60 or active(r, now)
    ]
    group = [r for r in recent if r["pool"] == row["pool"]]
    if any(r["id"] == row.get("id") for r in group if "id" in r):
        # A push can succeed even if the acknowledgement is lost.
        return ("ok", 0), dropped_opening
    daily = [r for r in group if active(r, now)]
    if any(r.get("blocked_until", 0) > now for r in group):
        return ("cooldown", 0), dropped_opening
    opening = opening_neurons(state, now) if row["provider"] == "cloudflare" else 0
    for field, cap in (("units", quota.daily - opening), ("calls", quota.requests)):
        if not fits(
            daily,
            row["provider"],
            row["channel"],
            row["work"],
            field,
            row[field],
            cap,
            pool=row.get("pool", ""),
        ):
            return ("daily " + field, 0), dropped_opening
    if row["provider"] != "cloudflare":
        if row["units"] > quota.tpm or not quota.rpm:
            return ("request too large", 0), dropped_opening
        minute = [r for r in group if r["at"] > now - 60]
        if (
            len(minute) >= quota.rpm
            or sum(r["units"] for r in minute) + row["units"] > quota.tpm
        ):
            return (
                "minute",
                max(0.2, 61 + min(r["at"] for r in minute) - now),
            ), dropped_opening
    state["events"] = recent + [dict(row, at=now)]
    return ("ok", 0), True


def image_capacity(cfg, ledger, reserve_images=0, *, work="long", minimum_cost=200):
    """Forecast against both ledgers without reserving or refunding any requests."""
    local = ledger.remaining_images(reserve_images=reserve_images)
    if not local or (work == "long" and os.getenv("AI_QUOTA_STORE") != "supabase"):
        return local
    account = cfg.setting("CLOUDFLARE_ACCOUNT_ID")
    if not account:
        return 0
    pool = "cloudflare:" + hashlib.sha256(account.encode()).hexdigest()[:20]
    cost = max(minimum_cost, cfg.quotas.cloudflare_neurons_per_image)
    cap = limits("cloudflare", "")

    def forecast(state):
        now = time.time()
        low, high = 0, local
        while low < high:
            mid = (low + high + 1) // 2
            calls = mid + reserve_images
            row = dict(provider="cloudflare", pool=pool, channel=cfg.slug,
                       work=work, units=calls * cost, calls=calls)
            result, _ = admit(dict(state), row, cap, now)
            if result[0] == "ok":
                low = mid
            else:
                high = mid - 1
        return low, False

    return transaction(forecast)


def shorts_ready(now):
    """An evening batch may finish after IST midnight, but never borrow a new UTC allocation."""
    local = datetime.fromtimestamp(now, ZoneInfo("Asia/Kolkata")).date()
    if _shorts_ready_on(local.isoformat()):
        return True
    # Between 00:00 and 05:30 IST the previous IST evening still shares
    # the current Cloudflare UTC day. Re-evaluate at each provider call.
    utc = datetime.fromtimestamp(now, timezone.utc).date()
    return utc != local and _shorts_ready_on(utc.isoformat())


def _shorts_ready_on(day, only=None):
    from core.config import ChannelRegistry, REPO_ROOT
    from core.shared.quota_store import ROOT

    for cfg in ChannelRegistry.load_all():
        channel = cfg.slug
        name = cfg.paths.episodes_file.relative_to(REPO_ROOT).as_posix()
        slots = set(cfg.slots)
        if only and channel != only:
            continue
        if not only and os.getenv("AI_QUOTA_STORE") == "supabase" and os.getenv("AI_CHANNEL") != channel:
            from core.ci.cloud_state import connection
            info = connection("tiny_genius", True).read("ready-v1-" + channel, True)
            if not info or not info["days"].get(day):
                return False
            continue
        episodes = json.loads((ROOT / name).read_text(encoding="utf8"))["episodes"]
        ready = {
            e.get("slot")
            for e in episodes
            if e.get("scheduled_date") == day
            and e.get("status") in ("generated", "scheduled", "uploaded")
        }
        # Backlog replacements count only with distinct YouTube receipts
        # from today. A merely generated backlog item is not a substitute.
        published = set()
        for e in episodes:
            if e.get("slot") == "bonus_2300" or e.get("status") != "uploaded" or not e.get("youtube_url"):
                continue
            try:
                stamp = datetime.fromisoformat(
                    str(
                        e.get("youtube_scheduled_at")
                        or e.get("youtube_uploaded_at")
                        or e["last_uploaded_at"]
                    )
                )
                if (
                    stamp.tzinfo
                    and stamp.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
                    == day
                ):
                    published.add(e["youtube_url"])
            except (KeyError, ValueError):
                continue
        if not slots.issubset(ready) and len(published) < len(slots):
            return False
    return True


def explain(provider, work, reason):
    record("quota_denied")
    message = f"AI quota deferred {provider} for {work} ({reason})"
    log.warning(message)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and os.getenv("AI_QUOTA_STORE") in ("github", "supabase"):
        try:
            with Path(summary_path).open("a", encoding="utf8") as handle:
                print("- " + message, file=handle)
        except OSError:
            pass


def reserve(provider, model, units, account=""):
    channel, work = context()
    pool = provider
    if provider == "cloudflare":
        pool += ":" + _account_hash(account)
    elif provider == "groq" and account:
        pool += ":" + _account_hash(account)
    elif provider == "gemini":
        pool += ":" + model
        if account:
            pool += ":" + _account_hash(account)
    row = dict(
        id=uuid.uuid4().hex,
        channel=channel,
        work=work,
        provider=provider,
        pool=pool,
        model=model,
        units=units,
        calls=1,
        estimated=True,
    )
    try:
        if (
            work == "long" or (provider == "cloudflare" and work != "short")
        ) and not shorts_ready(time.time()):
            explain(provider, work, "waiting for seven daily Shorts")
            return None
        quota = limits(provider, model)
        stop = time.monotonic() + 65
        while True:
            reason, delay = transaction(
                lambda state: admit(state, row, quota, time.time())
            )
            if reason == "ok":
                record(provider, units, row["id"])
                return row["id"]
            if (
                delay <= 0
                or delay + time.monotonic() > stop
                or not (
                    (work == "short" and provider == "groq")
                    or (work in ("long", "long_script") and provider in ("groq", "gemini")
                        and reason == "minute")
                )
            ):
                explain(provider, work, reason)
                return None
            time.sleep(delay)
    except Exception as exc:
        explain(provider, work, "ledger unavailable: " + type(exc).__name__)
        return None


def settle(ticket, data, status=200):
    try:
        usage = data.get("usageMetadata") or data.get("usage") or {}
        prompt = int(
            usage.get("prompt_tokens")
            or usage.get("promptTokenCount")
            or usage.get("total_input_tokens")
            or 0
        )
        output = int(
            usage.get("completion_tokens")
            or usage.get("candidatesTokenCount")
            or usage.get("total_output_tokens")
            or 0
        )
        total = int(usage.get("total_tokens") or usage.get("totalTokenCount") or 0)
        if prompt and output:
            total = max(total, prompt + output)
        if status >= 400:
            record("ai_failures")
        if total > 0:
            record("settled", total, ticket)
        if status != 429 and not total:
            return

        def update(state):
            for r in state.get("events", []):
                if r["id"] == ticket:
                    if total > 0 and 0 <= prompt <= total:
                        r.update(
                            units=total,
                            input=prompt,
                            output=total - prompt,
                            estimated=False,
                        )
                    if status == 429:
                        r["blocked_until"] = time.time() + 60
                    return None, True
            return None, False

        transaction(update)
    except Exception as exc:
        log.warning("Retaining AI quota reservation (%s)", type(exc).__name__)


def refund(ticket):
    """Release a reservation for a request deterministically rejected before execution (e.g. HTTP 400)."""
    if not ticket or not isinstance(ticket, str):
        return False
    try:

        def remove(state):
            events = state.get("events", [])
            kept = [r for r in events if r.get("id") != ticket]
            if len(kept) == len(events):
                return False, False
            state["events"] = kept
            return True, True

        refunded = bool(transaction(remove))
        if refunded:
            record("refund", 1, ticket)
        return refunded
    except Exception as exc:
        log.warning("Retaining AI quota reservation (%s)", type(exc).__name__)
        return False


@lru_cache(maxsize=1)
def tokenizer():
    try:
        import tiktoken

        return tiktoken.get_encoding("o200k_base")
    except Exception:
        return None


def tokens(value):
    text = json.dumps(value, ensure_ascii=False)
    enc = tokenizer()
    return (len(enc.encode_ordinary(text)) if enc else len(text.encode())) + 80


def gemini_ticket(url, body, account=""):
    from core.shared.llm_router import is_free_tier_model

    model = body.get("model") or url.rsplit("/", 1)[-1].split(":")[0]
    if model not in {
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-3.8-flash-tts",
        "gemini-3.8-flash-lite-tts",
    }:
        return None
    if body.get("tools"):
        # Grounded searches have a separate billing allowance. Use the free
        # RSS/DDG path rather than assuming they share text quotas.
        return None
    if not re.fullmatch(r"gemini-[A-Za-z0-9.-]+", model) or not is_free_tier_model(
        model
    ):
        return None
    config = body.get("generationConfig", {})
    if "IMAGE" in config.get("responseModalities", []):
        return None
    # Inline image bytes are transported as base64, not tokenized text.
    clean = json.dumps(body, ensure_ascii=False)
    images = clean.count('"inlineData"')
    if images:
        clean = re.sub(r'"data":\s*"[A-Za-z0-9+/=]+"', '"data":""', clean)
    size = tokens(json.loads(clean)) + images * 512
    if "tts" in model:
        maximum = 4096
    else:
        maximum = int(config.setdefault("maxOutputTokens", 4096))
        body["generationConfig"] = config
    return reserve("gemini", model, size + maximum, account=account)


def gemini_audio(req, body):
    req_headers = dict(req.header_items()) if hasattr(req, "header_items") else {}
    api_key = _extract_api_key("gemini", req.full_url, req_headers)
    ticket = gemini_ticket(req.full_url, body, account=api_key)
    if not ticket:
        raise RuntimeError("Gemini TTS deferred by AI quota")
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        settle(ticket, {}, exc.code)
        raise
    settle(ticket, data)
    return data


def image(account, model, width, height, reference=None):
    from PIL import Image

    def tiles(w, h):
        return math.ceil(w / 512) * math.ceil(h / 512)

    if model == "@cf/black-forest-labs/flux-2-klein-4b":
        count = tiles(width, height) * 26.05
        if reference:
            with Image.open(reference) as img:
                count += tiles(*img.size) * 5.37
    elif model == "@cf/black-forest-labs/flux-1-schnell":
        count = 4.8 * max(4, tiles(width, height)) + 9.6 * 8
    else:
        raise ValueError(
            f"No verified free quota estimate configured for Cloudflare model: {model!r}"
        )
    return reserve("cloudflare", model, max(200, math.ceil(count)), account)


def denied():
    resp = requests.Response()
    resp.quota_deferred = True
    resp.status_code = 403
    resp._content = b"AI request deferred by free quota policy"
    return resp


def post(url, **kwargs):
    body = kwargs["json"]
    max_tokens_clamped = False
    effective_max_tokens = None
    if "api.groq.com/" in url:
        body = body.copy()
        kwargs["json"] = body
        model = body["model"]
        if model != "openai/gpt-oss-120b":
            return denied()
        size = tokens(body["messages"])
        requested_max_tokens = body["max_tokens"]
        try:
            budget = min(requested_max_tokens, limits("groq", model).tpm - size)
        except (ValueError, TypeError, AttributeError):
            return denied()
        if budget < min(512, requested_max_tokens):
            explain("groq", context()[1], "input leaves too few tokens for completion")
            return denied()
        max_tokens_clamped = budget < requested_max_tokens
        effective_max_tokens = budget
        body["max_tokens"] = budget
        groq_key = _extract_api_key("groq", url, kwargs.get("headers"))
        ticket = reserve("groq", model, size + budget, account=groq_key)
    else:
        gemini_key = _extract_api_key("gemini", url, kwargs.get("headers"))
        ticket = gemini_ticket(url, body, account=gemini_key)
    if not ticket:
        return denied()
    resp = requests.post(url, **kwargs)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    settle(ticket, data, resp.status_code)
    try:
        resp.quota_ticket = ticket
    except Exception:
        pass
    if max_tokens_clamped:
        try:
            resp.quota_max_tokens_clamped = True
            resp.quota_effective_max_tokens = effective_max_tokens
        except Exception:
            pass
    return resp


def summary(state, now):
    groups = defaultdict(
        lambda: dict(requests=0, units=0, estimated_calls=0, input=0, output=0)
    )
    for row in state.get("events", []):
        if active(row, now):
            group = groups[
                "/".join((row["pool"], row["model"], row["channel"], row["work"]))
            ]
            group["requests"] += 1
            group["units"] += row["units"]
            group["estimated_calls"] += int(row["estimated"])
            for k in ("input", "output"):
                group[k] += row.get(k, 0)
    return dict(groups)


def print_report(state, now):
    report = summary(state, now)
    print("### AI quota usage\n")
    pools = {}
    for row in state.get("events", []):
        if not active(row, now):
            continue
        cap = limits(row["provider"], row["model"])
        opening = opening_neurons(state, now) if row["provider"] == "cloudflare" else 0
        remaining = pools.setdefault(row["pool"], [cap.daily - opening, cap.requests])
        remaining[0] -= row["units"]
        remaining[1] -= 1
    for pool, (units, calls) in sorted(pools.items()):
        label = (
            f"{max(0, units):,} neurons"
            if pool.startswith("cloudflare:")
            else f"{max(0, units):,} tokens and {max(0, calls)} calls"
        )
        print(f"- {pool} has {label} left before priority reserves.")
    if not pools:
        print("No active reservations.")
    print()
    print(
        "| Pool / model / channel / workload | Calls | Tokens or neurons | Estimated calls | Input | Output |"
    )
    print("|---|---:|---:|---:|---:|---:|")
    for key, row in sorted(report.items()):
        print("|", key, "|", " | ".join(str(v) for v in row.values()), "|")


if __name__ == "__main__":
    print_report(transaction(lambda state: (state, False)), time.time())

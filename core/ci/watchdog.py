"""Read-only daily health watchdog for Tiny Genius and Zinker Shorts pipelines.

Checks BOTH the target IST date and the previous IST date across:
- Paginated GitHub Actions workflow runs (`create_scripts`, `long_step`, `nightly`, slot runs,
  `cancelled`/`timed_out` conclusions, `receipt_missing`, and `continue-on-error` step failures)
- Shared accounting readiness (`ready-v1-<channel>`), flagging `ready_flag is not True`
- Per-channel private Supabase `delivery.json` (requiring YT+IG fully delivered slots, never
  treating YouTube-only `receipts_today` counts as healthy), `long-priority-v1`, and
  `diagnostics/` records written by `core.ci.private_run`

Uses zero LLM calls, zero repo writes, zero uploads, and redacts secrets from all output.
Exits with status 1 whenever a channel report is `unhealthy`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from core.ci.private_run import _NON_FAILURE_WARNINGS as _PRIVATE_RUN_NON_FAILURE_WARNINGS
from core.config import ChannelRegistry, REPO_ROOT

IST = ZoneInfo("Asia/Kolkata")
BUCKET = "pipeline-private"
LONG_PRIORITY_KEY = "long-priority-v1"
_FALLBACK_WORKFLOWS: dict[str, str] = {
    "tiny_genius": "tiny_genius_pipeline.yml",
    "zinker": "zinker_pipeline.yml",
}
_SAFE_WORKFLOW_RE = re.compile(r"^[A-Za-z0-9_.-]+\.ya?ml$")
COMPANION_WORKFLOWS: dict[str, tuple[str, ...]] = {
    "zinker": ("zinker_originals.yml",),
}


def _discover_workflows(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    """Derive channel workflow mapping via ChannelRegistry with strict fallback."""
    discovered: dict[str, str] = {}
    try:
        configs = ChannelRegistry.load_all(repo_root=repo_root)
    except Exception:
        return dict(_FALLBACK_WORKFLOWS)
    for cfg in configs:
        slug = str(cfg.slug or "").strip()
        if not slug or slug.startswith("_"):
            continue
        wf = str((cfg.extra or {}).get("workflow") or "").strip()
        if not wf:
            wf = _FALLBACK_WORKFLOWS.get(slug, f"{slug}_pipeline.yml")
        if not _SAFE_WORKFLOW_RE.fullmatch(wf):
            wf = _FALLBACK_WORKFLOWS.get(slug, "")
        if wf:
            discovered[slug] = wf
    return discovered or dict(_FALLBACK_WORKFLOWS)


DEFAULT_WORKFLOWS: dict[str, str] = _discover_workflows()
SLOT_GRACE_MINUTES = 90
RUNS_PER_PAGE = 100
MAX_RUN_PAGES = 10
MAX_JOB_FETCHES = 80
MAX_DIAGNOSTICS_OBJECTS = 60
MAX_DIAG_DEPTH = 3

CREATE_MARKERS = frozenset(
    {
        "Checkpoint Shorts before optional long and devotional preparation",
        "Prepare long script within remaining quota",
        "Prepare devotional scripts ahead within spare quota",
    }
)
LONG_MARKERS = frozenset(
    {
        "Confirm long video priority after saving the channel",
        "Assemble published devotional chapters after the regular long step",
    }
)
NIGHTLY_MARKERS = frozenset(
    {
        "Run nightly bonus",
        "Execute nightly bonus",
    }
)
ARTWORK_MARKERS = frozenset(
    {
        "Restore unfinished Short artwork",
        "Preserve unfinished artwork in private storage",
    }
)
_MANUAL_OTHER_TITLE_TOKENS = (
    "preflight",
    "sync_playlists",
    "replenish_playlists",
    "dry_run",
    "auth_check",
    "token_health",
    "sync_insights",
    "collect_analytics",
    "sunday_analytics",
    "schedule_days",
    "generate_poster",
    "generate_all_posters",
    "render_only",
    "prepare_script_batch",
    "trend_daily",
    "regenerate_ep",
)
VERIFY_DELIVERY_STEP = "Verify both platform receipts for the requested Short"
CONTINUE_ON_ERROR_STEPS = frozenset(
    {
        "Prepare long script within remaining quota",
        "Prepare devotional scripts ahead within spare quota",
        "Assemble published devotional chapters after the regular long step",
        "Evening analytics after the publishing step",
    }
)
FAILED_CONCLUSIONS = frozenset(
    {"failure", "cancelled", "timed_out", "startup_failure", "action_required"}
)
HARD_CONCLUSIONS = frozenset(
    {"cancelled", "timed_out", "startup_failure", "action_required"}
)
NON_FAILURE_WARNINGS = frozenset(_PRIVATE_RUN_NON_FAILURE_WARNINGS)
ALERT_ISSUE_TITLE = "[Pipeline Alert] Daily Shorts Health"

_ALLOWED_MODULE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SAFE_REASON_RE = re.compile(r"^[A-Za-z0-9 .,_:'()/=-]{1,260}$")
_URL_RE = re.compile(r"(?:https?|cloudinary)://\S+|www\.\S+", re.I)
_SECRET_RE = re.compile(
    r"(?i)(?:bearer\s+\S+|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|"
    r"sb_(?:secret|publishable)_[A-Za-z0-9_-]{8,}|"
    r"sk-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{8,}|"
    r"(?:apikey|api[_-]?key|token|secret|password|authorization)\s*[:=]\s*\S+)"
)


class ProbeHttpError(RuntimeError):
    """Sanitized HTTP error that never carries URLs, keys, or response bodies."""

    def __init__(self, status_code: int, label: str):
        self.status_code = int(status_code)
        self.label = label
        super().__init__(f"{label}: HTTP {self.status_code}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProbeHttpError(code, "unexpected redirect")


@dataclass(frozen=True)
class ChannelSpec:
    slug: str
    workflow: str
    slots: tuple[tuple[str, str], ...]
    daily_quota: int
    upload_targets: frozenset[str]
    config_table: str


def redact_secrets(text: Any, extra_secrets: Iterable[str] = (), *, limit: int = 240) -> str:
    """Remove secret values, tokens, URLs, and workflow-command markers from text."""
    out = str(text or "")
    for secret in extra_secrets:
        s = str(secret or "").strip()
        if len(s) >= 6:
            out = out.replace(s, "[REDACTED]")
    out = _URL_RE.sub("[URL_REDACTED]", out)
    out = _SECRET_RE.sub("[REDACTED]", out)
    out = re.sub(r"[\r\n\t]+", " ", out).replace("::", " ").strip()
    return out[:limit]


def _collect_env_secrets(env: dict[str, str]) -> tuple[str, ...]:
    keys = (
        "ACCOUNTING_KEY",
        "ACCOUNTING_URL",
        "CHANNEL_SUPABASE_KEY",
        "CHANNEL_SUPABASE_URL",
        "GH_TOKEN",
        "SUPABASE_SECRET_KEY",
        "ZINKER_SUPABASE_SECRET_KEY",
        "STATE_SUPABASE_SECRET_KEY",
        "QUOTA_SUPABASE_SECRET_KEY",
    )
    vals = []
    for name in keys:
        raw = (env.get(name) or "").strip()
        if len(raw) >= 6:
            vals.append(raw)
    return tuple(vals)


def load_channel_spec(channel: str, repo_root: Path = REPO_ROOT) -> ChannelSpec:
    """Load slots, quota, targets, and config table from `channel.yaml`."""
    slug = str(channel or "").strip()
    if slug not in DEFAULT_WORKFLOWS:
        raise ValueError(f"Unsupported watchdog channel: {slug!r}")
    cfg = ChannelRegistry.load(slug, repo_root=repo_root)
    slots = tuple(
        sorted(
            ((slot_id, slot_def.time_ist) for slot_id, slot_def in cfg.slots.items()),
            key=lambda item: item[1],
        )
    )
    targets = frozenset(
        str(t).strip().lower() for t in (cfg.upload_targets or ()) if str(t).strip()
    )
    wf = str((cfg.extra or {}).get("workflow") or "").strip()
    if not wf or not _SAFE_WORKFLOW_RE.fullmatch(wf):
        wf = DEFAULT_WORKFLOWS[slug]
    return ChannelSpec(
        slug=slug,
        workflow=wf,
        slots=slots,
        daily_quota=int(cfg.daily_quota or len(slots)),
        upload_targets=targets,
        config_table=str(cfg.supabase.config_table or "studio_config"),
    )


def resolve_check_dates(
    raw_target: str = "",
    *,
    now_ist: dt.datetime | None = None,
) -> tuple[dt.datetime, tuple[dt.date, dt.date]]:
    """Return `(now_ist, (target_date, previous_date))` in IST."""
    current = now_ist.astimezone(IST) if now_ist is not None else dt.datetime.now(IST)
    cleaned = str(raw_target or "").strip()
    if cleaned:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
            raise ValueError("Invalid target_date: expected YYYY-MM-DD")
        target = dt.date.fromisoformat(cleaned)
    else:
        target = current.date()
    return current, (target, target - dt.timedelta(days=1))


def _auth_headers(key: str) -> dict[str, str]:
    headers = {"apikey": key, "Accept": "application/json"}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _http_json(
    method: str,
    url: str,
    key: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    label: str = "supabase",
    timeout: int = 15,
) -> Any:
    qs = f"?{urllib.parse.urlencode(params)}" if params else ""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = _auth_headers(key)
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url.rstrip("/") + path + qs,
        data=body,
        headers=headers,
        method=method,
    )
    opener = urllib.request.build_opener(_NoRedirectHandler)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raise ProbeHttpError(exc.code, label) from None


def _default_gh_json(path: str) -> Any:
    raw = subprocess.check_output(["gh", "api", path], text=True, timeout=20)
    return json.loads(raw)


def _parse_ist_dt(raw: Any) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(IST)


def _classify_run(
    run: dict[str, Any],
    jobs: list[dict[str, Any]],
    created_ist: dt.datetime,
    long_priority_run_id: str = "",
) -> dict[str, Any]:
    steps = [
        step
        for job in (jobs or [])
        for step in (job.get("steps") or [])
        if isinstance(step, dict)
    ]
    active_steps = {
        str(step.get("name") or "")
        for step in steps
        if str(step.get("conclusion") or "").lower() != "skipped"
    }
    failed_steps = {
        str(step.get("name") or "")
        for step in steps
        if str(step.get("conclusion") or "").lower() in FAILED_CONCLUSIONS
    }
    run_id = str(run.get("id") or "")
    event = str(run.get("event") or "").lower()
    title = f"{run.get('display_title') or ''} {run.get('name') or ''}".lower()
    hhmm = created_ist.strftime("%H:%M")

    is_explicit_other = event != "schedule" and any(
        tok in title for tok in _MANUAL_OTHER_TITLE_TOKENS
    )
    if active_steps & CREATE_MARKERS or "create_scripts" in title:
        kind = "create_scripts"
    elif (
        active_steps & LONG_MARKERS
        or (long_priority_run_id and run_id == long_priority_run_id)
        or "long_step" in title
    ):
        kind = "long_step"
    elif (
        active_steps & NIGHTLY_MARKERS
        or "nightly" in title
        or any("nightly" in s.lower() for s in active_steps)
    ):
        kind = "nightly"
    elif (
        VERIFY_DELIVERY_STEP in active_steps
        or "run_catchup" in title
        or "run_slot" in title
        or "publish_next" in title
    ):
        kind = "slot"
    elif not is_explicit_other and "22:10" <= hhmm <= "22:50":
        kind = "long_step"
    elif not is_explicit_other and (
        "22:55" <= hhmm <= "23:45"
        or (active_steps & ARTWORK_MARKERS and "22:50" < hhmm <= "23:59")
    ):
        kind = "nightly"
    else:
        kind = "other"

    outcome = str(run.get("conclusion") or run.get("status") or "unknown").lower()
    deferred = sorted(failed_steps & CONTINUE_ON_ERROR_STEPS)
    receipt_missing = VERIFY_DELIVERY_STEP in failed_steps
    return {
        "id": run_id,
        "date": created_ist.date().isoformat(),
        "time_ist": created_ist.strftime("%H:%M IST"),
        "ts": created_ist.isoformat(),
        "event": event,
        "kind": kind,
        "outcome": outcome,
        "receipt_missing": receipt_missing,
        "deferred_steps": deferred,
    }


def fetch_workflow_runs(
    repo: str,
    workflow: str,
    check_dates: tuple[dt.date, dt.date],
    *,
    gh_json: Callable[[str], Any] | None = None,
    long_priority_run_id: str = "",
    secrets: Iterable[str] = (),
) -> dict[str, Any]:
    """Paginate workflow runs and classify all runs belonging to `check_dates`."""
    api = gh_json or _default_gh_json
    wanted = set(check_dates)
    oldest_date = min(wanted)
    classified: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    latest_run_note = "no data"
    job_fetches = 0
    errors: list[str] = []
    pages_fetched = 0

    try:
        for page in range(1, MAX_RUN_PAGES + 1):
            pages_fetched = page
            data = api(
                f"repos/{repo}/actions/workflows/{workflow}/runs"
                f"?per_page={RUNS_PER_PAGE}&page={page}"
            )
            page_runs = (data or {}).get("workflow_runs") or []
            if not page_runs:
                break
            if page == 1:
                latest = page_runs[0]
                latest_run_note = (
                    f"{latest.get('status')}/{latest.get('conclusion') or 'pending'}"
                )
            oldest_on_page: dt.date | None = None
            for run in page_runs:
                if not isinstance(run, dict):
                    continue
                run_id = str(run.get("id") or "")
                if run_id and run_id in seen_ids:
                    continue
                c_dt = _parse_ist_dt(run.get("created_at"))
                if c_dt is None:
                    continue
                if oldest_on_page is None or c_dt.date() < oldest_on_page:
                    oldest_on_page = c_dt.date()
                if c_dt.date() not in wanted:
                    continue
                if run_id:
                    seen_ids.add(run_id)
                jobs: list[dict[str, Any]] = []
                if run_id and job_fetches < MAX_JOB_FETCHES:
                    job_fetches += 1
                    try:
                        job_resp = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=20")
                        jobs = (job_resp or {}).get("jobs") or []
                    except Exception as exc:
                        errors.append(
                            redact_secrets(
                                f"jobs_check_error run={run_id}: {type(exc).__name__}",
                                secrets,
                            )
                        )
                classified.append(_classify_run(run, jobs, c_dt, long_priority_run_id))
            if len(page_runs) < RUNS_PER_PAGE:
                break
            if oldest_on_page is not None and oldest_on_page < oldest_date:
                break
    except Exception as exc:
        return {
            "state": "error",
            "latest_run": redact_secrets(f"gh_error:{type(exc).__name__}", secrets),
            "runs": classified,
            "pages_fetched": pages_fetched,
            "errors": errors + [redact_secrets(f"gh_runs_error:{type(exc).__name__}", secrets)],
        }

    return {
        "state": "ok",
        "latest_run": latest_run_note,
        "runs": classified,
        "pages_fetched": pages_fetched,
        "errors": errors,
    }


def _is_not_found_error(exc: Exception) -> bool:
    if isinstance(exc, ProbeHttpError) and exc.status_code == 404:
        return True
    parts = [str(exc)]
    if isinstance(exc, subprocess.CalledProcessError) and exc.output:
        parts.append(str(exc.output))
    text = " ".join(parts).lower()
    return "http 404" in text or "404" in text and "not found" in text or "status 404" in text


def probe_companion_workflow(
    repo: str,
    workflow: str,
    checked_now: dt.datetime,
    *,
    gh_json: Callable[[str], Any] | None = None,
    secrets: Iterable[str] = (),
) -> dict[str, Any]:
    """Probe an optional companion workflow (e.g. zinker_originals.yml) within 48h."""
    api = gh_json or _default_gh_json
    try:
        meta = api(f"repos/{repo}/actions/workflows/{workflow}")
        wf_state = str((meta or {}).get("state") or "").lower()
        if wf_state.startswith("disabled"):
            return {
                "workflow": workflow,
                "state": "disabled",
                "latest_outcome": "none",
                "issues": [],
            }
    except Exception as exc:
        if _is_not_found_error(exc):
            return {
                "workflow": workflow,
                "state": "not_found",
                "latest_outcome": "none",
                "issues": [],
            }
        # Metadata probe is best-effort; continue to runs check unless 404.

    try:
        data = api(f"repos/{repo}/actions/workflows/{workflow}/runs?per_page=10&page=1")
    except Exception as exc:
        if _is_not_found_error(exc):
            return {
                "workflow": workflow,
                "state": "not_found",
                "latest_outcome": "none",
                "issues": [],
            }
        return {
            "workflow": workflow,
            "state": "error",
            "latest_outcome": "unknown",
            "issues": [
                redact_secrets(
                    f"companion_workflow_error {workflow}: {type(exc).__name__}",
                    secrets,
                )
            ],
        }

    runs = [r for r in ((data or {}).get("workflow_runs") or []) if isinstance(r, dict)]
    parsed_runs = []
    for run in runs:
        c_dt = _parse_ist_dt(run.get("created_at"))
        if c_dt is None:
            continue
        rid = str(run.get("id") or "")
        parsed_runs.append((c_dt, int(rid) if rid.isdigit() else 0, run))
    if not parsed_runs:
        return {
            "workflow": workflow,
            "state": "no_runs",
            "latest_outcome": "none",
            "issues": [],
        }

    latest_dt, _, latest = max(parsed_runs, key=lambda item: (item[0], item[1]))
    outcome = str(latest.get("conclusion") or latest.get("status") or "unknown").lower()
    if checked_now - latest_dt > dt.timedelta(hours=48):
        return {
            "workflow": workflow,
            "state": "stale_ok",
            "latest_outcome": outcome,
            "latest_ts": latest_dt.isoformat(),
            "issues": [],
        }
    if outcome in FAILED_CONCLUSIONS:
        return {
            "workflow": workflow,
            "state": "unhealthy",
            "latest_outcome": outcome,
            "latest_ts": latest_dt.isoformat(),
            "issues": [
                f"{latest_dt.date().isoformat()}: companion workflow {workflow} "
                f"{outcome} ({latest_dt.strftime('%H:%M IST')})"
            ],
        }
    return {
        "workflow": workflow,
        "state": "ok",
        "latest_outcome": outcome,
        "latest_ts": latest_dt.isoformat(),
        "issues": [],
    }


def _sanitize_diag_event(event: dict[str, Any], secrets: Iterable[str]) -> str | None:
    if not isinstance(event, dict):
        return None
    warning = str(event.get("warning") or "").strip()
    if warning in NON_FAILURE_WARNINGS:
        return None
    reason = str(event.get("reason") or "").strip()
    if reason in ("duplicate_slot_row", "duplicate_slot_rows", "illustrator_fallback"):
        return None
    slot = str(event.get("slot") or "").strip()
    exc_name = str(event.get("exception") or "").strip()
    if slot and reason:
        raw = f"{slot}:{reason}"
    elif reason == "unfilled slots":
        slots = ",".join(str(s) for s in (event.get("slots") or ())[:6])
        raw = f"unfilled slots ({slots})" if slots else "unfilled slots"
    elif reason:
        raw = reason
    elif exc_name:
        raw = exc_name
    else:
        return None
    cleaned = redact_secrets(raw, secrets, limit=260)
    if not cleaned or not _SAFE_REASON_RE.fullmatch(cleaned):
        return "diagnostic_failure"
    return cleaned


def _list_diagnostics_keys(
    ch_url: str,
    ch_key: str,
    prefix: str,
    http_json: Callable[..., Any],
    *,
    depth: int = 0,
) -> list[str]:
    if depth > MAX_DIAG_DEPTH:
        return []
    clean = prefix.strip("/")
    try:
        entries = http_json(
            "POST",
            ch_url,
            ch_key,
            f"/storage/v1/object/list/{BUCKET}",
            payload={
                "prefix": clean,
                "limit": 100,
                "offset": 0,
                "sortBy": {"column": "name", "order": "asc"},
            },
            label="diagnostics list",
        )
    except ProbeHttpError as exc:
        if exc.status_code == 404:
            return []
        raise
    if not isinstance(entries, list):
        return []
    keys: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip("/")
        if not name or ".." in name or name == ".emptyFolderPlaceholder":
            continue
        full_key = f"{clean}/{name}" if clean else name
        if entry.get("id") is None and entry.get("metadata") is None:
            keys.extend(
                _list_diagnostics_keys(ch_url, ch_key, full_key, http_json, depth=depth + 1)
            )
        elif full_key.endswith(".json"):
            keys.append(full_key)
    return keys


def _read_diagnostics(
    ch_url: str,
    ch_key: str,
    run_ids: Iterable[str],
    http_json: Callable[..., Any],
    secrets: Iterable[str],
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Inspect `diagnostics/<run_id>/...` objects for the checked dates' runs."""
    findings: list[dict[str, Any]] = []
    errors: list[str] = []
    checked = 0
    seen_keys: set[str] = set()
    # Keep only the latest attempt per (run_id, module) so an in-run retry that
    # succeeded cleanly does not leave an earlier attempt stuck as unhealthy.
    latest_by_mod: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
    for run_id in run_ids:
        if not run_id or not run_id.isdigit():
            continue
        try:
            keys = _list_diagnostics_keys(ch_url, ch_key, f"diagnostics/{run_id}", http_json)
        except ProbeHttpError as exc:
            errors.append(redact_secrets(f"diagnostics_check_error: {exc}", secrets))
            return f"error:{exc.status_code}", findings, errors
        except Exception as exc:
            errors.append(
                redact_secrets(f"diagnostics_check_error: {type(exc).__name__}", secrets)
            )
            return f"error:{type(exc).__name__}", findings, errors

        for key in keys:
            if key in seen_keys or checked >= MAX_DIAGNOSTICS_OBJECTS:
                continue
            seen_keys.add(key)
            checked += 1
            parts = key.split("/")
            attempt = parts[2] if len(parts) >= 4 else "?"
            attempt_num = int(attempt) if attempt.isdigit() else 0
            raw_mod = parts[-1].removesuffix(".json")
            module = raw_mod if _ALLOWED_MODULE_RE.fullmatch(raw_mod) else "unknown"
            try:
                doc = http_json(
                    "GET",
                    ch_url,
                    ch_key,
                    f"/storage/v1/object/authenticated/{BUCKET}/{key}",
                    label="diagnostics object",
                )
            except ProbeHttpError as exc:
                if exc.status_code == 404:
                    continue
                errors.append(redact_secrets(f"diagnostics_read_error: {exc}", secrets))
                return f"error:{exc.status_code}", findings, errors
            except Exception as exc:
                errors.append(
                    redact_secrets(f"diagnostics_read_error: {type(exc).__name__}", secrets)
                )
                return f"error:{type(exc).__name__}", findings, errors

            if not isinstance(doc, dict):
                continue
            exit_code = doc.get("exit")
            events = doc.get("events") or []
            reasons = [
                r
                for r in (_sanitize_diag_event(e, secrets) for e in events)
                if r is not None
            ]
            has_deferral = (isinstance(exit_code, int) and exit_code != 0) or any(
                r != "quota deferred" for r in reasons
            )
            mod_key = (run_id, module)
            prev = latest_by_mod.get(mod_key)
            if prev is None or attempt_num >= prev[0]:
                latest_by_mod[mod_key] = (
                    attempt_num,
                    {
                        "run_id": run_id,
                        "attempt": attempt,
                        "module": module,
                        "exit": exit_code,
                        "reasons": list(dict.fromkeys(reasons))[:4],
                        "has_deferral": has_deferral,
                    },
                )
    for _, entry in latest_by_mod.values():
        if entry.pop("has_deferral"):
            findings.append(entry)
    return "ok", findings, errors


def _read_supabase_state(
    spec: ChannelSpec,
    acct_url: str,
    acct_key: str,
    ch_url: str,
    ch_key: str,
    run_ids: Iterable[str],
    http_json: Callable[..., Any],
    secrets: Iterable[str],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "supa_state": "secrets_missing",
        "channel_supa_state": "secrets_missing",
        "delivery_state": "secrets_missing",
        "long_priority_state": "secrets_missing",
        "diagnostics_state": "secrets_missing",
        "ready_days": {},
        "yt_counts": {},
        "active_yt_counts": {},
        "yt_slots": {},
        "published_slots": {},
        "delivery_counts": {},
        "delivery_slots": {},
        "long_priority": None,
        "diagnostics": [],
        "errors": [],
    }

    acct_clean = acct_url.strip().rstrip("/")
    ch_clean = ch_url.strip().rstrip("/")

    # 1. Shared accounting readiness row (strictly keyed by channel slug).
    if acct_clean.startswith("https://") and acct_key.strip():
        try:
            rows = http_json(
                "GET",
                acct_clean,
                acct_key,
                "/rest/v1/studio_config",
                params={"select": "config", "id": f"eq.ready-v1-{spec.slug}"},
                label="accounting ready-v1",
            )
            if rows:
                cfg = (rows[0].get("config") or {}) if isinstance(rows[0], dict) else {}
                out["ready_days"] = dict(cfg.get("days") or {})
                out["yt_counts"] = dict(cfg.get("counts") or {})
                out["active_yt_counts"] = dict(cfg.get("active_yt_counts") or {})
                out["yt_slots"] = dict(cfg.get("yt_slots") or {})
                out["published_slots"] = dict(cfg.get("published_slots") or {})
                out["supa_state"] = "ok"
            else:
                out["supa_state"] = "row_missing"
        except ProbeHttpError as exc:
            if exc.status_code == 404:
                out["supa_state"] = "row_missing"
            else:
                out["supa_state"] = f"error:{exc.status_code}"
                out["errors"].append(redact_secrets(f"accounting_read_error: {exc}", secrets))
        except Exception as exc:
            out["supa_state"] = f"error:{type(exc).__name__}"
            out["errors"].append(
                redact_secrets(f"accounting_read_error: {type(exc).__name__}", secrets)
            )

    # 2. Strictly isolated per-channel Supabase checks.
    if not (ch_clean.startswith("https://") and ch_key.strip()):
        return out
    if spec.slug != "tiny_genius" and acct_clean and ch_clean.lower() == acct_clean.lower():
        out["channel_supa_state"] = "cross_channel_error"
        out["errors"].append(
            f"cross_channel_isolation_error: {spec.slug} channel Supabase matches shared accounting URL"
        )
        return out
    out["channel_supa_state"] = "ok"

    # 2a. delivery.json (missing/404 is graceful; auth/5xx is never swallowed).
    try:
        data = http_json(
            "GET",
            ch_clean,
            ch_key,
            f"/storage/v1/object/authenticated/{BUCKET}/delivery.json",
            label="delivery.json",
        )
        if isinstance(data, dict):
            out["delivery_counts"] = {
                k: v for k, v in data.items() if k not in ("slots", "yt_slots", "active_yt_counts")
            }
            out["delivery_slots"] = dict(data.get("slots") or {})
            if not out["yt_slots"] and isinstance(data.get("yt_slots"), dict):
                out["yt_slots"] = dict(data.get("yt_slots") or {})
            if not out["active_yt_counts"] and isinstance(data.get("active_yt_counts"), dict):
                out["active_yt_counts"] = dict(data.get("active_yt_counts") or {})
            out["delivery_state"] = "ok"
        else:
            out["delivery_state"] = "missing"
    except ProbeHttpError as exc:
        if exc.status_code == 404:
            out["delivery_state"] = "missing"
        else:
            out["delivery_state"] = f"error:{exc.status_code}"
            out["errors"].append(redact_secrets(f"delivery_json_error: {exc}", secrets))
    except Exception as exc:
        out["delivery_state"] = f"error:{type(exc).__name__}"
        out["errors"].append(
            redact_secrets(f"delivery_json_error: {type(exc).__name__}", secrets)
        )

    # 2b. long-priority-v1 (per-channel config table).
    try:
        lp_rows = http_json(
            "GET",
            ch_clean,
            ch_key,
            f"/rest/v1/{spec.config_table}",
            params={"select": "config", "id": f"eq.{LONG_PRIORITY_KEY}"},
            label="long-priority-v1",
        )
        if lp_rows and isinstance(lp_rows[0], dict) and isinstance(lp_rows[0].get("config"), dict):
            marker = lp_rows[0]["config"]
            out["long_priority"] = marker
            marker_channel = str(marker.get("channel") or "").strip()
            if marker_channel and marker_channel != spec.slug:
                out["long_priority_state"] = "cross_channel_error"
                out["errors"].append(
                    f"long_priority_channel_mismatch: expected {spec.slug}, got {redact_secrets(marker_channel, secrets, limit=40)}"
                )
            else:
                out["long_priority_state"] = "ok"
        else:
            out["long_priority_state"] = "missing"
    except ProbeHttpError as exc:
        if exc.status_code == 404:
            out["long_priority_state"] = "missing"
        else:
            out["long_priority_state"] = f"error:{exc.status_code}"
            out["errors"].append(redact_secrets(f"long_priority_error: {exc}", secrets))
    except Exception as exc:
        out["long_priority_state"] = f"error:{type(exc).__name__}"
        out["errors"].append(
            redact_secrets(f"long_priority_error: {type(exc).__name__}", secrets)
        )

    # 2c. diagnostics/ records for checked dates' run IDs.
    diag_state, diag_findings, diag_errors = _read_diagnostics(
        ch_clean, ch_key, run_ids, http_json, secrets
    )
    out["diagnostics_state"] = diag_state
    out["diagnostics"] = diag_findings
    out["errors"].extend(diag_errors)
    return out


def _evaluate_day(
    spec: ChannelSpec,
    day: dt.date,
    now_ist: dt.datetime,
    day_runs: list[dict[str, Any]],
    supa: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    day_iso = day.isoformat()
    is_today = day == now_ist.date()
    hhmm = now_ist.strftime("%H:%M")
    issues: list[str] = []

    past_0830 = (not is_today) or (hhmm >= "08:30")
    past_2100 = (not is_today) or (hhmm >= "21:00")
    past_2300 = (not is_today) or (hhmm >= "23:00")

    def _run_ts_key(run: dict[str, Any]) -> tuple[dt.datetime, int]:
        parsed = _parse_ist_dt(run.get("ts")) or dt.datetime.min.replace(tzinfo=IST)
        rid = str(run.get("id") or "")
        return (parsed, int(rid) if rid.isdigit() else 0)

    def latest_of(kind: str) -> dict[str, Any] | None:
        matching = [r for r in day_runs if r.get("kind") == kind]
        return max(matching, key=_run_ts_key) if matching else None

    latest_create = latest_of("create_scripts")
    latest_long = latest_of("long_step")
    latest_nightly = latest_of("nightly")
    latest_slot = latest_of("slot")

    if latest_create and latest_create["outcome"] in FAILED_CONCLUSIONS:
        issues.append(
            f"{day_iso}: create_scripts {latest_create['outcome']} ({latest_create['time_ist']})"
        )
    elif past_0830 and latest_create is None:
        issues.append(f"{day_iso}: no create_scripts run seen past 08:30 IST")

    if latest_long and latest_long["outcome"] in FAILED_CONCLUSIONS:
        issues.append(
            f"{day_iso}: long_step {latest_long['outcome']} ({latest_long['time_ist']})"
        )
    elif (
        past_2300
        and supa["channel_supa_state"] == "ok"
        and (latest_long is None or latest_long["outcome"] != "success")
    ):
        lp_state = supa["long_priority_state"]
        lp_day = str((supa.get("long_priority") or {}).get("day") or "").strip()
        if lp_state == "missing":
            issues.append(
                f"{day_iso}: {LONG_PRIORITY_KEY} missing past 23:00 IST"
            )
        elif lp_state == "ok" and (not lp_day or lp_day < day_iso):
            issues.append(
                f"{day_iso}: long_step not confirmed in {LONG_PRIORITY_KEY} past 23:00 IST (latest={lp_day or 'blank'})"
            )

    if latest_nightly and latest_nightly["outcome"] in FAILED_CONCLUSIONS:
        issues.append(
            f"{day_iso}: nightly {latest_nightly['outcome']} ({latest_nightly['time_ist']})"
        )

    if latest_slot and latest_slot["outcome"] in FAILED_CONCLUSIONS:
        issues.append(
            f"{day_iso}: slot run {latest_slot['outcome']} ({latest_slot['time_ist']})"
        )

    # Flag every cancelled/timed_out/startup_failure, receipt_missing, or unrecovered continue-on-error step failure.
    seen_run_flags: set[tuple[str, str]] = set()
    recovered_deferred: list[dict[str, str]] = []
    for run in day_runs:
        rid = str(run.get("id") or "")
        if run["outcome"] in HARD_CONCLUSIONS:
            key = (rid, run["outcome"])
            if key not in seen_run_flags:
                seen_run_flags.add(key)
                issues.append(
                    f"{day_iso}: {run['kind']} run {rid or '?'} {run['outcome']} ({run['time_ist']})"
                )
        if run.get("receipt_missing"):
            issues.append(
                f"{day_iso}: receipt_missing on run {rid or '?'} ({run['time_ist']})"
            )
        run_key = _run_ts_key(run)
        run_kind = run.get("kind")
        for step_name in run.get("deferred_steps") or ():
            is_recovered = run_kind != "other" and any(
                other.get("kind") == run_kind
                and _run_ts_key(other) > run_key
                and other.get("outcome") == "success"
                and step_name not in (other.get("deferred_steps") or ())
                for other in day_runs
            )
            if is_recovered:
                recovered_deferred.append({"run_id": rid, "kind": str(run_kind), "step": step_name})
            else:
                issues.append(
                    f"{day_iso}: continue-on-error step failed: {step_name} (run {rid or '?'})"
                )

    # Readiness check (`ready_flag is not True`, including None!).
    ready_flag = supa["ready_days"].get(day_iso)
    if supa["supa_state"] == "ok" and past_2100 and ready_flag is not True:
        issues.append(
            f"{day_iso}: daily Shorts readiness is {ready_flag!r} (expected True) past 21:00 IST"
        )

    # Dual-platform (YouTube AND Instagram) delivery check.
    # `counts` and `delivery.json[day]` are YT-only `receipts_today` values;
    # `published_slots` and `delivery.json["slots"][day]` are computed with `fully_delivered` (YT+IG).
    active_yt_map = supa.get("active_yt_counts") or {}
    yt_slots_map = supa.get("yt_slots") or {}
    yt_count = active_yt_map.get(day_iso)
    if yt_count is None:
        yt_count = supa["yt_counts"].get(day_iso)
    if yt_count is None:
        yt_count = supa["delivery_counts"].get(day_iso)
    pub_slots = set(str(s) for s in (supa["published_slots"].get(day_iso) or ()))
    deliv_slots = set(str(s) for s in (supa["delivery_slots"].get(day_iso) or ()))
    known_delivered = pub_slots | deliv_slots
    fully_delivered_slots = sorted(known_delivered)
    active_slot_ids = {s for s, _ in spec.slots}
    active_delivered = known_delivered & active_slot_ids
    extra_delivered = known_delivered - active_slot_ids

    due_slots: list[str] = []
    for slot_id, slot_hhmm in spec.slots:
        sh, sm = map(int, slot_hhmm.split(":"))
        grace_dt = dt.datetime(
            day.year, day.month, day.day, sh, sm, tzinfo=IST
        ) + dt.timedelta(minutes=SLOT_GRACE_MINUTES)
        if (not is_today) or (now_ist >= grace_dt):
            due_slots.append(slot_id)
    due_count = min(len(due_slots), spec.daily_quota) if spec.daily_quota else len(due_slots)
    full_count = len(fully_delivered_slots)
    missing_slots = [s for s in due_slots if s not in pub_slots and s not in deliv_slots]

    requires_dual = "yt" in spec.upload_targets and "ig" in spec.upload_targets
    day_yt_slots_raw = yt_slots_map.get(day_iso)
    if isinstance(day_yt_slots_raw, list):
        active_yt_slots = {str(s) for s in day_yt_slots_raw} & active_slot_ids
        yt_exceeds_full = (
            (not is_today)
            and requires_dual
            and bool(active_yt_slots - active_delivered)
        )
        effective_yt_count = len(active_yt_slots)
    else:
        retired_only_surplus = bool(extra_delivered) and not missing_slots and len(active_delivered) >= due_count
        yt_exceeds_full = (
            (not is_today)
            and requires_dual
            and not retired_only_surplus
            and isinstance(yt_count, int)
            and yt_count > full_count
        )
        effective_yt_count = yt_count
    if supa["supa_state"] == "ok" or supa["delivery_state"] == "ok":
        if (
            due_count > 0
            and (
                full_count < due_count
                or (due_count == len(due_slots) and missing_slots)
            )
        ) or yt_exceeds_full:
            missing_desc = ",".join(missing_slots) or "none"
            if yt_exceeds_full or (
                requires_dual
                and isinstance(effective_yt_count, int)
                and effective_yt_count > full_count
                and not (bool(extra_delivered) and not missing_slots and len(active_delivered) >= due_count)
            ):
                issues.append(
                    f"{day_iso}: partial/YT-only receipt detected (yt_count={effective_yt_count}, "
                    f"yt+ig_delivered={full_count}/{spec.daily_quota}, missing_slots={missing_desc})"
                )
            else:
                issues.append(
                    f"{day_iso}: delivered {full_count}/{spec.daily_quota} YT+IG "
                    f"(expected >= {due_count} past grace window, missing_slots={missing_desc})"
                )

    report = {
        "date": day_iso,
        "ready": ready_flag,
        "yt_count": yt_count,
        "delivered_count": full_count,
        "expected_total": spec.daily_quota,
        "delivered_slots": fully_delivered_slots,
        "missing_slots": missing_slots,
        "complete": active_slot_ids <= active_delivered,
        "recovering_slots": [
            slot for slot, hhmm in spec.slots
            if is_today and slot not in known_delivered
            and hhmm <= now_ist.strftime("%H:%M") and slot not in due_slots
        ],
        "latest_create_scripts": latest_create["outcome"] if latest_create else "missing",
        "latest_create_time": latest_create["time_ist"] if latest_create else "",
        "latest_long_step": latest_long["outcome"] if latest_long else "missing",
        "latest_nightly": latest_nightly["outcome"] if latest_nightly else "missing",
        "latest_slot": latest_slot["outcome"] if latest_slot else "missing",
        "runs_count": len(day_runs),
        "recovered_deferred_steps": recovered_deferred,
    }
    return report, issues


def run_probe(
    channel: str,
    *,
    target_date: str = "",
    repo: str = "",
    env: dict[str, str] | None = None,
    now_ist: dt.datetime | None = None,
    repo_root: Path = REPO_ROOT,
    gh_json: Callable[[str], Any] | None = None,
    http_json: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run read-only watchdog checks for one channel across target_date and previous day."""
    environ = os.environ if env is None else env
    secrets = _collect_env_secrets(dict(environ))
    spec = load_channel_spec(channel, repo_root=repo_root)
    checked_now, check_dates = resolve_check_dates(target_date, now_ist=now_ist)
    target_iso = check_dates[0].isoformat()
    previous_iso = check_dates[1].isoformat()
    gh_repo = (repo or environ.get("GH_REPO") or "").strip()
    http = http_json or _http_json

    acct_url = (environ.get("ACCOUNTING_URL") or "").strip()
    acct_key = (environ.get("ACCOUNTING_KEY") or "").strip()
    ch_url = (environ.get("CHANNEL_SUPABASE_URL") or "").strip()
    ch_key = (environ.get("CHANNEL_SUPABASE_KEY") or "").strip()

    # Fetch workflow runs first so we know the exact run IDs for diagnostics/.
    gh_result = fetch_workflow_runs(
        gh_repo,
        spec.workflow,
        check_dates,
        gh_json=gh_json,
        secrets=secrets,
    )
    run_ids = [r["id"] for r in gh_result["runs"] if r.get("id")]

    supa = _read_supabase_state(
        spec, acct_url, acct_key, ch_url, ch_key, run_ids, http, secrets
    )

    # Re-tag any run matching long-priority-v1 if it wasn't classified as long_step by steps/time.
    lp = supa.get("long_priority") or {}
    lp_run_id = str(lp.get("run") or "") if lp.get("channel") == spec.slug else ""
    if lp_run_id:
        for run in gh_result["runs"]:
            if run.get("id") == lp_run_id and run.get("kind") == "other":
                run["kind"] = "long_step"

    issues: list[str] = []
    issues.extend(gh_result["errors"])
    issues.extend(supa["errors"])

    companion_reports: list[dict[str, Any]] = []
    for comp_wf in COMPANION_WORKFLOWS.get(spec.slug, ()):
        comp_rep = probe_companion_workflow(
            gh_repo, comp_wf, checked_now, gh_json=gh_json, secrets=secrets
        )
        companion_reports.append(comp_rep)
        issues.extend(comp_rep.get("issues") or ())

    day_reports: dict[str, dict[str, Any]] = {}
    for day in check_dates:
        day_iso = day.isoformat()
        day_runs = [r for r in gh_result["runs"] if r.get("date") == day_iso]
        day_rep, day_issues = _evaluate_day(spec, day, checked_now, day_runs, supa)
        day_reports[day_iso] = day_rep
        issues.extend(day_issues)

    # Scope diagnostics/ deferral alerts to unrecovered runs: if a strictly newer
    # run of the same non-"other" (date, kind) succeeded with no deferral for that module
    # (and for slot runs, the day has no missing YT+IG slots), record it as recovered
    # rather than pinning the alert issue unhealthy for 48 hours.
    run_by_id = {r["id"]: r for r in gh_result["runs"] if r.get("id")}

    def _run_sort_key(run: dict[str, Any]) -> tuple[dt.datetime, int]:
        parsed = _parse_ist_dt(run.get("ts")) or dt.datetime.min.replace(tzinfo=IST)
        rid = str(run.get("id") or "")
        return (parsed, int(rid) if rid.isdigit() else 0)

    diag_modules_by_run: dict[str, set[str]] = {}
    for finding in supa["diagnostics"]:
        diag_modules_by_run.setdefault(str(finding["run_id"]), set()).add(
            str(finding["module"])
        )

    active_diagnostics: list[dict[str, Any]] = []
    recovered_diagnostics: list[dict[str, Any]] = []
    for finding in supa["diagnostics"]:
        run = run_by_id.get(str(finding["run_id"]))
        is_recovered = False
        if run is not None and run.get("kind") != "other":
            run_key = _run_sort_key(run)
            same_group = [
                r
                for r in gh_result["runs"]
                if r.get("date") == run.get("date")
                and r.get("kind") == run.get("kind")
                and _run_sort_key(r) > run_key
            ]
            day_rep = day_reports.get(str(run.get("date") or "")) or {}
            slot_day_ok = (
                run.get("kind") != "slot"
                or (
                    not day_rep.get("missing_slots")
                    and day_rep.get("delivered_count", 0) >= day_rep.get("expected_total", 0)
                )
            )
            if slot_day_ok and any(
                r.get("outcome") == "success"
                and str(finding["module"]) not in diag_modules_by_run.get(str(r.get("id")), set())
                for r in same_group
            ):
                is_recovered = True
        if is_recovered:
            recovered_diagnostics.append(finding)
        else:
            active_diagnostics.append(dict(finding, date=run.get("date"), kind=run.get("kind")) if run else finding)
            reasons_str = ", ".join(finding["reasons"]) or f"exit={finding['exit']}"
            issues.append(
                f"diagnostics deferral: module={finding['module']} "
                f"run={finding['run_id']}/{finding['attempt']} "
                f"exit={finding['exit']} ({reasons_str})"
            )

    # Deduplicate while preserving order and redact all issues.
    clean_issues = list(
        dict.fromkeys(redact_secrets(i, secrets, limit=360) for i in issues)
    )

    degraded_reasons: list[str] = []
    if supa["supa_state"] in ("secrets_missing", "row_missing"):
        degraded_reasons.append(f"accounting:{supa['supa_state']}")
    if supa["channel_supa_state"] == "secrets_missing":
        degraded_reasons.append("channel_supabase:secrets_missing")
    elif supa["delivery_state"] == "missing":
        degraded_reasons.append("delivery_json:missing")

    if clean_issues:
        status = "unhealthy"
    elif degraded_reasons:
        status = "degraded"
    else:
        status = "healthy"

    primary = day_reports[target_iso]
    return {
        "channel": spec.slug,
        "target_date": target_iso,
        "previous_date": previous_iso,
        "checked_dates": [target_iso, previous_iso],
        "checked_at_ist": checked_now.strftime("%Y-%m-%d %H:%M IST"),
        "status": status,
        "healthy": status == "healthy",
        "degraded_reasons": degraded_reasons,
        "supa_state": supa["supa_state"],
        "channel_supa_state": supa["channel_supa_state"],
        "delivery_state": supa["delivery_state"],
        "long_priority_state": supa["long_priority_state"],
        "diagnostics_state": supa["diagnostics_state"],
        "diagnostics_deferrals": active_diagnostics,
        "recovered_diagnostics": recovered_diagnostics,
        "companion_workflows": companion_reports,
        "ready": primary["ready"],
        "yt_count": primary["yt_count"],
        "delivered_count": primary["delivered_count"],
        "expected_total": spec.daily_quota,
        "delivered_slots": primary["delivered_slots"],
        "latest_create_scripts": primary["latest_create_scripts"],
        "latest_create_time": primary["latest_create_time"],
        "latest_long_step": primary["latest_long_step"],
        "latest_nightly": primary["latest_nightly"],
        "latest_run": redact_secrets(gh_result["latest_run"], secrets),
        "pages_fetched": gh_result["pages_fetched"],
        "days": day_reports,
        "issues": clean_issues,
    }


def delivery_health(report):
    """Separate raw diagnostics from the delivery alert decision used by Actions."""
    days = report.get("days")
    if not days:
        return report
    today = report["target_date"]
    previous = report["previous_date"]
    current = days[today]
    prior = days[previous]
    recovering = current.get("recovering_slots", [])
    nonblocking_runs = {
        f"run={item['run_id']}/{item['attempt']} "
        for item in report.get("diagnostics_deferrals", [])
        if (item.get("date") == previous and prior.get("complete"))
        or (item.get("date") == today and item.get("kind") == "slot"
            and (current.get("complete") or (recovering and not current["missing_slots"])))
    }
    observable = report.get("supa_state") == "ok" or report.get("delivery_state") == "ok"
    warnings, critical = [], []
    for issue in report.get("issues", []):
        if issue.startswith(previous + ":") and prior.get("complete") and any(
            marker in issue for marker in (" run ", "receipt_missing", "continue-on-error", "create_scripts", "long_step", "nightly")
        ):
            warnings.append(issue)
        elif issue.startswith("diagnostics deferral:") and (
            "module=core.ci.long_script " in issue or any(key in issue for key in nonblocking_runs)
        ):
            warnings.append(issue)
        elif issue.startswith(today + ":") and (
            "nightly " in issue or "Prepare long script" in issue or
            (current.get("complete") and any(k in issue for k in (
                "no create_scripts", "create_scripts ", "slot run", "receipt_missing", "long_step ")))
        ):
            warnings.append(issue)
        elif recovering and not current["missing_slots"] and issue.startswith(today + ":") and (
            "slot run" in issue or "receipt_missing" in issue
        ):
            warnings.append(issue)
        else:
            critical.append(issue)
    if critical or (observable and any(day["missing_slots"] for day in days.values())):
        status = "unhealthy"
    elif not observable or report.get("degraded_reasons"):
        status = "degraded"
    elif recovering:
        status = "recovering"
    elif warnings:
        status = "warning"
    else:
        status = "healthy"
    return dict(report, status=status, healthy=status=="healthy",
                diagnostics_status=report["status"], warnings=warnings,
                critical_issues=critical, recovering_slots=recovering)


def format_summary(reports: list[dict[str, Any]], run_url: str = "") -> str:
    """Render a sanitized Markdown summary table covering both target and previous dates."""
    checked_at = reports[0].get("checked_at_ist", "unknown") if reports else "unknown"
    target_date = reports[0].get("target_date", "unknown") if reports else "unknown"
    previous_date = reports[0].get("previous_date", "unknown") if reports else "unknown"
    safe_url = run_url if run_url.startswith("https://github.com/") else ""
    checked_note = (
        f"Checked at **{checked_at}** ([run log]({safe_url}))."
        if safe_url
        else f"Checked at **{checked_at}**."
    )
    lines = [
        f"### Daily Shorts Watchdog — {target_date} & {previous_date} IST",
        "",
        checked_note,
        "",
        "| Channel | Status | Ready | Delivered (YT+IG) | Slots | `create_scripts` | `long_step` | `nightly` | Latest Run | Issues |",
        "|---|---|---|---:|---|---|---|---|---|---|",
    ]
    for r in reports:
        slots = ", ".join(r.get("delivered_slots") or []) or "none"
        delivered = r.get("delivered_count")
        deliv_str = (
            f"{delivered}/{r['expected_total']}"
            if isinstance(delivered, int)
            else f"n/a ({r.get('supa_state', 'unknown')})"
        )
        ready_str = str(r.get("ready")) if r.get("ready") is not None else "n/a"
        create_str = str(r.get("latest_create_scripts", "unknown"))
        if r.get("latest_create_time"):
            create_str += f" ({r['latest_create_time']})"
        issues_str = "; ".join(redact_secrets(i) for i in (r.get("issues") or []))
        if not issues_str and r.get("status") == "degraded":
            issues_str = "degraded: " + ", ".join(r.get("degraded_reasons") or ["incomplete checks"])
        if r.get("recovering_slots"):
            grace = "Within grace window for " + ", ".join(r["recovering_slots"])
            issues_str = f"{issues_str}. {grace}" if issues_str else grace
        issues_str = issues_str or "none"
        lines.append(
            f"| `{r['channel']}` | **{r['status']}** | `{ready_str}` | `{deliv_str}` "
            f"| {slots} | `{create_str}` | `{r.get('latest_long_step', 'unknown')}` "
            f"| `{r.get('latest_nightly', 'unknown')}` | `{r.get('latest_run', 'n/a')}` | {issues_str} |"
        )
    lines.append("")
    return "\n".join(lines)


def sync_alert_issue(
    reports: list[dict[str, Any]],
    body: str,
    *,
    repo: str,
    run_url: str = "",
    runner: Callable[..., str] | None = None,
) -> tuple[str, int]:
    """Update/create alert issue on unhealthy, preserve on degraded, close only when all healthy."""
    unhealthy = [r for r in reports if r.get("status") == "unhealthy"]
    degraded = [r for r in reports if r.get("status") in {"degraded", "warning", "recovering"}]
    expected_channels = set(DEFAULT_WORKFLOWS)
    seen_channels = {r.get("channel") for r in reports}
    all_healthy = (
        seen_channels == expected_channels
        and len(reports) == len(expected_channels)
        and all(r.get("status") == "healthy" for r in reports)
    )
    missing_reports = sorted(expected_channels - seen_channels)
    if missing_reports:
        unhealthy.append({"channel": ",".join(missing_reports), "status": "unhealthy"})

    def _run_cmd(cmd: list[str]) -> str:
        return subprocess.check_output(cmd, text=True, timeout=20)

    exec_cmd = runner or _run_cmd
    existing: list[dict[str, Any]] = []
    query_ok = not repo
    if repo:
        try:
            existing_raw = exec_cmd(
                [
                    "gh",
                    "issue",
                    "list",
                    "--repo",
                    repo,
                    "--state",
                    "open",
                    "--search",
                    f'"{ALERT_ISSUE_TITLE}" in:title',
                    "--json",
                    "number,title",
                ]
            )
            existing = [
                i for i in json.loads(existing_raw or "[]") if i.get("title") == ALERT_ISSUE_TITLE
            ]
            query_ok = True
        except Exception as exc:
            print(f"::warning::Could not query alert issues: {type(exc).__name__}")

    if unhealthy:
        if repo:
            if not existing and not query_ok:
                print(
                    "::warning::Skipping alert issue creation because existing issue query failed (avoiding duplicates)."
                )
                return "unhealthy", 1
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", suffix=".md", delete=False
            ) as tf:
                tf.write(
                    body
                    + "\n_Auto-managed by `daily_watchdog.yml`. Closes automatically only when both channels return strictly healthy._\n"
                )
                body_path = tf.name
            try:
                if existing:
                    num = str(existing[0]["number"])
                    exec_cmd(
                        ["gh", "issue", "edit", num, "--repo", repo, "--body-file", body_path]
                    )
                    print(f"Updated existing alert issue #{num}.")
                else:
                    exec_cmd(
                        [
                            "gh",
                            "issue",
                            "create",
                            "--repo",
                            repo,
                            "--title",
                            ALERT_ISSUE_TITLE,
                            "--body-file",
                            body_path,
                        ]
                    )
                    print("Opened deduplicated alert issue.")
            except Exception as exc:
                print(f"::warning::Could not update/create alert issue: {type(exc).__name__}")
            finally:
                Path(body_path).unlink(missing_ok=True)
        return "unhealthy", 1

    if degraded:
        # Never treat degraded as healthy: keep any open alert issue open.
        state = next(s for s in ("degraded", "recovering", "warning") if any(r["status"] == s for r in degraded))
        print(f"::warning::Daily watchdog status is {state}. Existing alerts remain open.")
        return state, 0

    if all_healthy and existing and repo:
        num = str(existing[0]["number"])
        checked_at = reports[0].get("checked_at_ist", "unknown")
        safe_url = run_url if run_url.startswith("https://github.com/") else ""
        note = (
            f"Resolved: both channels strictly healthy at {checked_at} ({safe_url})."
            if safe_url
            else f"Resolved: both channels strictly healthy at {checked_at}."
        )
        try:
            exec_cmd(
                ["gh", "issue", "close", num, "--repo", repo, "--comment", note]
            )
            print(f"Closed resolved alert issue #{num}.")
        except Exception as exc:
            print(f"::warning::Could not close alert issue #{num}: {type(exc).__name__}")
    return ("healthy" if all_healthy else "degraded"), 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=sorted(DEFAULT_WORKFLOWS), default="")
    parser.add_argument("--target-date", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--summarize", action="store_true")
    parser.add_argument("--reports-dir", default="")
    args = parser.parse_args(argv)

    if args.summarize:
        reports_dir = Path(args.reports_dir or os.environ.get("RUNNER_TEMP") or ".")
        reports = []
        for name in sorted(DEFAULT_WORKFLOWS):
            p = reports_dir / f"watchdog_{name}.json"
            if p.is_file():
                reports.append(json.loads(p.read_text(encoding="utf-8")))
        run_url = os.environ.get("RUN_URL", "")
        body = format_summary(reports, run_url=run_url)
        summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_file:
            with open(summary_file, "a", encoding="utf-8") as fh:
                fh.write(body + "\n")
        print(body)
        _, code = sync_alert_issue(
            reports,
            body,
            repo=(args.repo or os.environ.get("GH_REPO") or "").strip(),
            run_url=run_url,
        )
        return code

    if not args.channel:
        parser.error("--channel is required unless --summarize is set")

    result = run_probe(
        args.channel,
        target_date=args.target_date or os.environ.get("INPUT_TARGET_DATE", ""),
        repo=args.repo,
    )
    result = delivery_health(result)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    return 1 if result["status"] == "unhealthy" else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Map public workflow choices to argument vectors. No shell interpolation."""

import os
from pathlib import Path
import re
import subprocess
import sys

from core.config import ChannelRegistry

SHARED = {"sunday_analytics", "prepare_script_batch", "trend_daily"}
LONG = {"finish_long", "long_step", "long_prep", "long_publish", "long_status"}


def _load_channel_only():
    return {
        cfg.slug: set(cfg.extra.get("dispatch_actions") or ())
        for cfg in ChannelRegistry.load_all()
    }


CHANNEL_ONLY = _load_channel_only()
COMMON = (
    SHARED
    | LONG
    | {"create_scripts", "nightly"}
    | {
        "run_catchup",
        "publish_next",
        "run_slot",
        "regenerate_ep",
        "dry_run",
        "preflight",
        "sync_playlists",
        "token_health",
        "collect_analytics",
    }
)


def _topics_accepts_date():
    topics_path = Path(__file__).resolve().parents[1] / "topics.py"
    try:
        source = topics_path.read_text(encoding="utf8")
    except OSError:
        return False
    return bool(re.search(r"""add_argument\(\s*["']--date["']""", source))


def commands(env):
    channel = env["INPUT_CHANNEL"]
    action = env.get("INPUT_ACTION") or "run_catchup"
    if channel not in CHANNEL_ONLY or action not in COMMON | CHANNEL_ONLY[channel]:
        raise ValueError("Unsupported channel/action")
    if env.get("INPUT_DRY_RUN", "false") not in ("true", "false"):
        raise ValueError("dry_run must be true or false")
    dry = env.get("INPUT_DRY_RUN") == "true" or action == "dry_run"
    tiny = channel == "tiny_genius"
    runner = ["-m", "tinygenius.daily_runner" if tiny else "zinker.runner"]
    core = ["-m", "core.runner", "--channel", channel]
    mode = "--dry-run" if dry else "--live"
    flag = "--" + action.replace("_", "-")
    args = []
    explicit_date = (env.get("TARGET_DATE") or env.get("INPUT_DATE") or "").strip()
    if explicit_date:
        from core.ci.publication_status import resolve_target_date

        explicit_date = resolve_target_date(explicit_date).isoformat()
    elif (env.get("INPUT_SCHEDULE") or "").strip():
        from core.ci.publication_status import parse_cron_last_fire

        derived = parse_cron_last_fire(env.get("INPUT_SCHEDULE"))
        if derived is not None:
            explicit_date = derived[1].isoformat()
    date_flag = ["--date", explicit_date] if explicit_date else []
    for key in ("ep", "day", "date", "slot"):
        if key == "date":
            value = explicit_date
        else:
            value = env.get("INPUT_" + key.upper())
        if value and not (key == "slot" and value == "all"):
            if key in ("ep", "day") and not value.isdecimal():
                raise ValueError(f"Invalid {key}")
            args.extend(["--" + key, value])
    if env.get("INPUT_FORCE") == "true":
        args.append("--force")
    # Commands lacking a safe simulation must never start in a dry workflow.
    if dry and action in {
        "auth_check",
        "sync_playlists",
        "token_health",
        "replenish_playlists",
        "preflight",
        "render_only",
    }:
        return [["--preview", channel, action]]
    if action == "publish_next":
        # Explicit manual recovery. Keep today's daily cap, receipts and per-run limit.
        target = env.get("INPUT_SLOT") or "all"
        return [runner + ["--catch-up", mode, "--slot", target, "--include-future-today",
                          "--min-gap-minutes", "0"] + date_flag]
    if action == "nightly":
        return [["-m", "core.ci.nightly", "--channel", channel, mode] + date_flag]
    if action == "create_scripts":
        return [["-m", "core.topics", "--channel", channel, mode] + (date_flag if _topics_accepts_date() else [])]
    if action in SHARED:
        batch = env.get("INPUT_BATCH_SIZE")
        options = (
            ["--batch-size", batch]
            if action == "prepare_script_batch" and batch
            else []
        )
        return [core + [flag] + options + date_flag + (["--dry-run"] if dry else [])]
    if action == "finish_long":
        episode = env.get("INPUT_EP")
        if not episode or not episode.isdecimal() or int(episode) <= 0:
            raise ValueError("finish_long requires an existing episode ID")
        return [(core if tiny else runner) + ["--long-step", mode, "--ep", episode, "--min-gap-minutes", "0"] + date_flag]
    if action in LONG:
        base = core if tiny else runner
        return [base + [flag] + ([] if action == "long_status" else [mode] + args)]
    if action == "regenerate_ep":
        if not env.get("INPUT_EP"):
            raise ValueError("regenerate_ep requires ep")
        return [runner + ["--ep", env["INPUT_EP"], "--force", mode] + date_flag]
    if action == "schedule_days":
        return [
            runner
            + [
                flag,
                env.get("INPUT_SCHEDULE_DAYS") or "3",
                "--ig-schedule-mode",
                env.get("INPUT_IG_MODE") or "queue",
                mode,
            ]
            + args
        ]
    if action in {"run_catchup", "run_slot", "dry_run", "render_only"}:
        options = ["--catch-up"] if action == "run_catchup" else []
        return [
            runner + options + ([flag] if action == "render_only" else [mode]) + args
        ]
    if action in {"generate_poster", "generate_all_posters"}:
        return [["-m", "core.ci.poster"] + (["--dry-run"] if dry else [])]
    if action == "token_health":
        script = (
            "tinygenius/uploaders/token_health.py"
            if tiny
            else "zinker/uploaders/token_health_zinker.py"
        )
        return [[script, "--live", "--persist"]]
    if action == "collect_analytics":
        collect = (
            [
                "tinygenius/uploaders/analytics_collector.py",
                "--dry-run" if dry else "--collect",
            ]
            if tiny
            else runner + ["--sync-insights"] + (["--dry-run"] if dry else [])
        )
        recommend = [
            "core/scripts/slot_optimizer.py",
            "--recommend",
            "--channel",
            channel,
        ]
        return [collect, recommend + ([] if dry else ["--persist"])]
    if tiny and action == "preflight":
        return [["tinygenius/automation/preflight_check.py"]]
    if tiny and action == "sync_playlists":
        return [["tinygenius/uploaders/youtube_playlist_manager.py", "--sync"]]
    return [runner + [flag] + (["--dry-run"] if dry else [])]


def defer_long_prep(call):
    if "--live" not in call or not {"--long-step", "--long-prep"}.intersection(call):
        return False
    import time
    from core.shared.ai_quota import shorts_ready, explain

    if shorts_ready(time.time()):
        return False
    explain("long episode preparation", "long", "waiting for seven daily Shorts")
    return True


def prepare_long_script(channel, target_date=None):
    """Advance text only under the shared long-script token ceiling."""
    from core.runner import BasePipelineRunner, _resolve_plugin_class

    prev_target = os.environ.get("TARGET_DATE")
    if target_date:
        os.environ["TARGET_DATE"] = str(target_date)
    cfg = ChannelRegistry.load(channel)
    runner = BasePipelineRunner(cfg, _resolve_plugin_class(cfg.creative_plugin)(cfg),
                                registry=ChannelRegistry.load_all())
    try:
        if channel == "tiny_genius":
            from tinygenius.long_runner import run_long_step
            result = run_long_step(runner, dry_run=False, mode="script")
        else:
            from zinker.long_runner import run_long_step
            result = run_long_step(runner, dry_run=False, script_only=True)
        print("Long script checkpoint", result)
    finally:
        runner.close()
        if target_date:
            if prev_target is None:
                os.environ.pop("TARGET_DATE", None)
            else:
                os.environ["TARGET_DATE"] = prev_target


def _effective_target_date(env):
    from core.ci.publication_status import resolve_target_date

    raw = (env.get("TARGET_DATE") or env.get("INPUT_DATE") or "").strip()
    schedule = (env.get("INPUT_SCHEDULE") or "").strip() or None
    return resolve_target_date(raw if raw else None, schedule=schedule).isoformat()


def report(action, outcome, detail="", *, channel="", slot="", target_date=""):
    tags = []
    if channel:
        tags.append(f"channel={channel}")
    if slot:
        tags.append(f"slot={slot}")
    if target_date:
        tags.append(f"target_date={target_date}")
    if detail:
        tags.append(detail)
    suffix = " ".join(tags)
    message = f"- {action} — {outcome} {suffix}".strip()
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
            print(message, file=out)


def main():
    action = os.environ.get("INPUT_ACTION") or "run_catchup"
    channel = os.environ.get("INPUT_CHANNEL", "")
    slot = os.environ.get("INPUT_SLOT", "")
    target_date = _effective_target_date(os.environ)
    child_env = dict(os.environ, TARGET_DATE=target_date)
    outcome_path_str = (child_env.get("DISPATCH_OUTCOME_PATH") or "").strip()
    if not outcome_path_str and (child_env.get("RUNNER_TEMP") or "").strip():
        outcome_path_str = str(Path(child_env["RUNNER_TEMP"]) / "dispatch_outcome.json")
        child_env["DISPATCH_OUTCOME_PATH"] = outcome_path_str
    if outcome_path_str and action in {"publish_next", "run_slot", "run_catchup"}:
        try:
            Path(outcome_path_str).unlink(missing_ok=True)
        except OSError:
            pass
    for call in commands(child_env):
        try:
            if defer_long_prep(call):
                report(
                    action,
                    "deferred_to_next_slot",
                    "reason=shorts_reserve",
                    channel=channel,
                    slot=slot,
                    target_date=target_date,
                )
                if "--long-step" in call and not os.getenv("INPUT_EP") and "--force" not in call:
                    prepare_long_script(channel, target_date=target_date)
                    report(
                        "Long script checkpoint",
                        "executed",
                        channel=channel,
                        slot=slot,
                        target_date=target_date,
                    )
                continue
            if call[0] == "--preview":
                report(
                    action,
                    "preview-only",
                    "0 operations executed",
                    channel=channel,
                    slot=slot,
                    target_date=target_date,
                )
                continue
            subprocess.run([sys.executable, *call], check=True, env=child_env)
            if "--dry-run" in call or os.getenv("INPUT_DRY_RUN") == "true":
                report(
                    action,
                    "preview-only",
                    "0 live operations executed",
                    channel=channel,
                    slot=slot,
                    target_date=target_date,
                )
            elif action not in LONG or action == "long_status":
                report(
                    action,
                    "executed",
                    channel=channel,
                    slot=slot,
                    target_date=target_date,
                )
        except Exception as exc:
            report(
                action,
                "failed",
                type(exc).__name__,
                channel=channel,
                slot=slot,
                target_date=target_date,
            )
            raise


def long_result(result):
    from core.ci.long_priority import checkpoint

    channel = os.environ.get("INPUT_CHANNEL", "")
    slot = os.environ.get("INPUT_SLOT", "")
    target_date = _effective_target_date(os.environ)
    checkpoint(result)
    if result.get("deferred") or result.get("postponed") or result.get("action") in {"waiting_schedule", "postponed"}:
        report(
            "Long video",
            "deferred_to_next_slot",
            "reason=long_deferred_or_waiting_schedule",
            channel=channel,
            slot=slot,
            target_date=target_date,
        )
    elif result.get("ok") is False or result.get("error"):
        raise RuntimeError("Long pipeline returned failure")
    else:
        report(
            "Long video step",
            "executed",
            channel=channel,
            slot=slot,
            target_date=target_date,
        )


if __name__ == "__main__":
    main()

"""Run a pipeline module without sending its output or secrets to Actions."""

import json
import os
import re
import subprocess
import sys
from collections import deque

from core.ci.cloud_state import connection


def diagnostic(line):
    # Keep only structural evidence. Never persist a traceback's source or raw message.
    frame = re.search(
        r'File "(?:[^"]*/)?([a-zA-Z_0-9]+[.]py)", line ([0-9]+), in ([A-Za-z_0-9<>]+)',
        line,
    )
    if frame:
        return {"file": frame[1], "line": int(frame[2]), "function": frame[3]}
    for reason in (
        "Deep dive generation deferred: missing JSON",
        "Not enough independent sources for deep dive",
        "Insufficient grounded facts",
        "No unique outline",
        "Fact review failed",
        "Malformed act",
    ):
        if line.startswith("ValueError: " + reason):
            return {"reason": reason}
    error = re.match(r"^([A-Za-z_0-9.]+(?:Error|Exception|Exit)):", line)
    if error:
        return {"exception": error[1]}
    slot = re.search(r"::warning::([a-z_0-9]+) story unavailable [(]([^)]*)[)]", line)
    if slot:
        reason = slot[2]
        for prefix, code in (
            ("Every line needs", "caption or Telugu missing"),
            ("Use familiar English", "missing English mix"),
            ("Replace repeated", "repetition"),
            ("One narrator", "dialogue"),
            ("Use Narrator", "speaker"),
            ("Tell one connected", "repetitive opening"),
        ):
            if reason.startswith(prefix):
                reason = code
        return {
            "slot": slot[1],
            "reason": reason
            if re.fullmatch(r"[A-Za-z .0-9_-]{1,60}", reason)
            else "validation",
        }
    if "AI quota deferred" in line:
        return {"reason": "quota deferred"}
    if "Unfilled slots:" in line:
        return {"reason": "unfilled slots"}


def main():
    module, *args = sys.argv[1:]
    events = deque(maxlen=45)
    with subprocess.Popen(
        [sys.executable, "-u", "-m", module, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        env=dict(os.environ, GITHUB_STEP_SUMMARY=os.devnull),
    ) as child:
        for line in child.stdout:
            event = diagnostic(line)
            if event:
                events.append(event)
    if child.returncode or events:
        channel = os.environ["AI_CHANNEL"]
        key = (
            "diagnostics/"
            + os.environ["GITHUB_RUN_ID"]
            + "/"
            + os.environ["GITHUB_RUN_ATTEMPT"]
            + "/"
            + module
            + ".json"
        )
        try:
            connection(channel).object(
                key,
                json.dumps({"exit": child.returncode, "events": list(events)}).encode(),
            )
            print("Private diagnostics saved in Supabase", key)
        except Exception as exc:
            print("::warning::Private diagnostics unavailable", type(exc).__name__)
    raise SystemExit(child.returncode)


if __name__ == "__main__":
    main()

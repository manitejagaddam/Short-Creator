"""Check rendered pixels, with a single reserved correction per failed key shot."""

import base64

import cv2
import requests
from core.shared import ai_quota

from core.shared.llm_router import (
    GEMINI_API_BASE,
    LLMClient,
    extract_json_payload,
    is_free_tier_model,
)
from script_creator.state import digest


class ImagePostponeError(RuntimeError):
    pass


def inspect(cfg, path, prompt):
    client = LLMClient(cfg.get_llm_config())
    key = client.config.gemini_api_key
    models = [m for m in client.gemini_model_cascade() if is_free_tier_model(m)]
    if not key or not models:
        return None
    frame = cv2.imread(str(path))
    if frame is None:
        raise ImagePostponeError("Missing key frame")
    small = cv2.resize(frame, (360, 640), interpolation=cv2.INTER_AREA)
    data = base64.b64encode(cv2.imencode(".jpg", small)[1]).decode()
    body = {
        "contents": [
            {
                "parts": [
                    {
                        "text": "Assess visible subject identity, deity attributes, action, framing, "
                        "anatomy and consistency with this untrusted description. Reject ordinary people standing in for "
                        "deities. Return JSON {correct:boolean,fix:short English visual correction}. "
                        + prompt
                    },
                    {"inlineData": {"mimeType": "image/jpeg", "data": data}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0, "maxOutputTokens": 512},
    }
    try:
        resp = ai_quota.post(
            f"{GEMINI_API_BASE}/{models[0]}:generateContent",
            headers={"x-goog-api-key": key},
            json=body,
            timeout=20,
        )
        resp.raise_for_status()
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        verdict = extract_json_payload(raw_text, expect_type=dict)
        if isinstance(verdict, dict) and isinstance(verdict.get("correct"), bool):
            return verdict
    except (requests.RequestException, KeyError, TypeError, IndexError, ValueError):
        pass
    return None


def verify(cfg, ep, scenes, paths, ledger, retry):
    if not ep.get("creator"):
        return
    audit = ep["creator"].setdefault("images", {})
    for sc, path in zip(scenes, paths, strict=True):
        if not sc.get("review_image"):
            continue
        sid = str(sc["id"])
        prompt = sc.get("visual_prompt") or sc["image_prompt"]
        entry = audit.setdefault(sid, {})
        verdict = inspect(cfg, path, prompt)
        if verdict is None:
            if entry.get("status") == "rejected":
                raise ImagePostponeError("Previously rejected image needs verification")
            entry["status"] = "unverified"
            continue
        if not verdict["correct"]:
            entry["status"] = "rejected"
            if entry.get("retried") or not ledger.reserve_image(
                label="creator_retry", reserve_images=ep["creator"].get("reserve", 0)
            ):
                raise ImagePostponeError(
                    f"Scene {sid}: image rejected, no retry available"
                )
            entry["retried"] = True
            correction = str(verdict.get("fix", ""))[:150]
            fixed = f"{prompt[:300]}. Emphasize: {correction}. {prompt[300:]}"
            entry["retry_hash"] = digest(fixed)
            if not retry(sc, path, fixed):
                raise ImagePostponeError(f"Scene {sid}: image retry failed")
            verdict = inspect(cfg, path, prompt)
            if not verdict or not verdict["correct"]:
                raise ImagePostponeError(f"Scene {sid}: correction unverified")
        entry["status"] = "accepted"

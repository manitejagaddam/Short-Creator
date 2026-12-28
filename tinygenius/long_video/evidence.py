"""Normalize evidence and identify syndicated copies before claim verification."""

import re
from urllib.parse import urlsplit

_MULTI_LABEL_PUBLIC_SUFFIXES: frozenset[str] = frozenset(
    {
        "co.in",
        "ac.in",
        "gov.in",
        "org.in",
        "net.in",
        "edu.in",
        "nic.in",
        "res.in",
        "gen.in",
        "ind.in",
        "co.uk",
        "ac.uk",
        "gov.uk",
        "org.uk",
        "net.uk",
        "me.uk",
        "com.au",
        "org.au",
        "edu.au",
        "gov.au",
        "net.au",
        "co.nz",
        "org.nz",
        "govt.nz",
        "ac.nz",
        "co.jp",
        "ac.jp",
        "go.jp",
        "or.jp",
        "co.za",
        "org.za",
        "gov.za",
        "ac.za",
        "com.br",
        "org.br",
        "gov.br",
        "edu.cn",
        "gov.cn",
        "org.cn",
        "com.cn",
        "gov.sg",
        "com.sg",
        "gc.ca",
        "or.id",
        "gov.ph",
    }
)


_QUOTE_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


def _normalize_evidence_text(text):
    return " ".join(text.translate(_QUOTE_TRANSLATION).split()).casefold()


def _parse_source_index(raw_idx, limit):
    if isinstance(raw_idx, bool):
        return None
    if isinstance(raw_idx, int):
        idx = raw_idx
    elif isinstance(raw_idx, str) and re.fullmatch(r"[0-9]+", raw_idx.strip()):
        idx = int(raw_idx.strip())
    else:
        return None
    return idx if 0 <= idx < limit else None


def _normalize_host(url):
    host = (urlsplit(url).hostname or "").strip().lower().rstrip(".")
    if not host:
        return ""
    parts = host.split(".")
    while len(parts) >= 3 and parts[0] in ("www", "m"):
        parts.pop(0)
    parts = [p for i, p in enumerate(parts) if not (0 < i < len(parts) - 2 and p == "m")]
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_LABEL_PUBLIC_SUFFIXES:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return ".".join(parts)


def _canonicalize_query(query):
    if not isinstance(query, str):
        return ""
    text = " ".join(query.split()).strip()
    if not text or re.search(r"[\u0c00-\u0c7f]", text):
        return ""
    canon = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return canon if re.search(r"[a-z]", canon) else ""


def _dedupe_queries(raw_queries, *, limit=3):
    if not isinstance(raw_queries, list):
        return [], 0, 0
    total = 0
    deduped = []
    seen = set()
    for item in raw_queries:
        if not isinstance(item, str) or not item.strip():
            continue
        total += 1
        canon = _canonicalize_query(item)
        if not canon or canon in seen:
            continue
        seen.add(canon)
        deduped.append(" ".join(item.split()).strip())
        if len(deduped) >= limit:
            break
    return deduped, total, len(deduped)


def _normalized_alnum(text):
    return re.sub(r"[^a-z0-9]+", " ", _normalize_evidence_text(str(text or ""))).strip()


def _body_shingles(norm_text, k=5):
    tokens = norm_text.split()
    if len(tokens) < k:
        return set()
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def _is_syndicated_duplicate(body, seen_norm_and_shingles):
    norm = _normalized_alnum(body)
    if not norm:
        return False
    shingles = _body_shingles(norm)
    for other_norm, other_shingles in seen_norm_and_shingles:
        if norm == other_norm:
            return True
        if min(len(norm), len(other_norm)) >= 60 and (norm in other_norm or other_norm in norm):
            return True
        if shingles and other_shingles:
            inter = len(shingles & other_shingles)
            if not inter:
                continue
            union = len(shingles | other_shingles)
            min_len = min(len(shingles), len(other_shingles))
            if (union and inter / union >= 0.55) or (min_len >= 8 and inter / min_len >= 0.70):
                return True
    return False

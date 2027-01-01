#!/usr/bin/env python3
"""
GitHub Skill & Tool Radar (Pure Python 3 stdlib, zero pip dependencies).

- Queries GitHub Search API across configurable tracks (`config/tracks.json`).
- Deduplicates against `state/seen_repos.json` (only resurfaces a seen repo on major star surges).
- Optionally generates grounded Chinese interpretations via:
  1) Native Google Gemini API (`GEMINI_API_KEY`, default `gemini-2.5-flash`), OR
  2) Custom OpenAI-compatible API (`LLM_API_KEY` + optional `LLM_BASE_URL` / `LLM_MODEL`), OR
  3) Built-in GitHub Models (`GITHUB_TOKEN` with `models: read`, zero external API key).
  Gracefully falls back to pure-script summaries if AI is disabled or unavailable.
- Archives weekly Markdown digests to `digests/YYYY-Www.md`.
- Pushes summaries to any configured notification channels:
  Feishu (`FEISHU_WEBHOOK`), Bark (`BARK_URL`), ServerChan (`SERVERCHAN_KEY`),
  WeCom (`WECOM_WEBHOOK`), and/or GitHub Issue (`CREATE_ISSUE=1`).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import hmac
import json
import math
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "tracks.json"
PROFILE_PATH = ROOT_DIR / "config" / "profile.md"
STATE_PATH = ROOT_DIR / "state" / "seen_repos.json"
DIGESTS_DIR = ROOT_DIR / "digests"

VERDICT_META: dict[str, tuple[int, str, str]] = {
    "install": (3, "✅ 直接试用", "补齐缺口，Windows 可落地"),
    "borrow": (2, "💡 借鉴升级", "不必替换现有体系，可吸收其设计"),
    "watch": (1, "👀 持续观察", "方向契合，暂偏早期"),
    "skip": (0, "❌ 已过滤", "与当前环境/需求无关或重复"),
}

USER_AGENT = "github-skill-radar/1.0"


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def beijing_now() -> datetime.datetime:
    return utc_now().astimezone(datetime.timezone(datetime.timedelta(hours=8)))


def http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: int = 20,
) -> tuple[int, Any]:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body) if body.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": body[:400]}
        return exc.code, parsed
    except Exception as exc:
        return 0, {"error": str(exc)}


def github_headers(token: str) -> dict[str, str]:
    h = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def search_github_repos(
    query: str,
    *,
    token: str,
    per_page: int = 15,
    sort: str = "stars",
) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {"q": query, "sort": sort, "order": "desc", "per_page": str(per_page)}
    )
    url = f"https://api.github.com/search/repositories?{params}"
    status, data = http_json(url, headers=github_headers(token), timeout=20)
    if status == 403 or status == 429:
        # Respect secondary rate limit with one brief backoff retry
        time.sleep(3)
        status, data = http_json(url, headers=github_headers(token), timeout=20)
    if status != 200 or not isinstance(data, dict):
        msg = data.get("message") if isinstance(data, dict) else str(data)
        print(f"[warn] GitHub search failed (HTTP {status}) for {query!r}: {msg}", file=sys.stderr)
        return []
    return list(data.get("items") or [])


def fetch_readme_snippet(full_name: str, token: str, max_chars: int = 1200) -> str:
    url = f"https://api.github.com/repos/{full_name}/readme"
    status, data = http_json(url, headers=github_headers(token), timeout=15)
    if status != 200 or not isinstance(data, dict):
        return ""
    encoded = data.get("content") or ""
    if not encoded:
        return ""
    try:
        raw = base64.b64decode(encoded).decode("utf-8", errors="replace")
    except Exception:
        return ""
    # Strip HTML tags, badges, code fences, and blank noise lines
    text = re.sub(r"```[\s\S]*?```", " ", raw)
    text = re.sub(r"!\[[^\]]*\]\([^\)]*\)", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    lines = [re.sub(r"\s+", " ", ln).strip(" #>-*") for ln in text.splitlines()]
    useful = [ln for ln in lines if len(ln) >= 16 and not ln.lower().startswith("http")]
    snippet = " | ".join(useful[:10])
    if len(snippet) > max_chars:
        snippet = snippet[:max_chars].rstrip() + "..."
    return snippet


def parse_iso_utc(ts: str) -> datetime.datetime:
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(datetime.timezone.utc)
    except Exception:
        return utc_now()


def load_seen_state() -> dict[str, dict[str, Any]]:
    if not STATE_PATH.exists():
        return {}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_seen_state(state: dict[str, dict[str, Any]]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Keep state bounded to the most recent 800 repos
    if len(state) > 800:
        ordered = sorted(state.items(), key=lambda kv: kv[1].get("last_seen", ""), reverse=True)[:800]
        state = dict(ordered)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def score_repo(item: dict[str, Any], now: datetime.datetime) -> float:
    stars = int(item.get("stargazers_count") or 0)
    forks = int(item.get("forks_count") or 0)
    created = parse_iso_utc(str(item.get("created_at") or ""))
    pushed = parse_iso_utc(str(item.get("pushed_at") or ""))
    age_days = max(1.0, (now - created).total_seconds() / 86400.0)
    push_days = max(0.0, (now - pushed).total_seconds() / 86400.0)

    velocity = stars / math.sqrt(age_days + 2.0)
    recency_mult = 1.15 if push_days <= 3 else (1.05 if push_days <= 10 else 0.92)
    desc_bonus = 1.05 if (item.get("description") or "").strip() else 0.85
    # Slight boost for practical code repos vs pure markdown link lists
    lang_bonus = 1.08 if item.get("language") else 0.95
    return round((velocity + math.log1p(forks) * 1.5) * recency_mult * desc_bonus * lang_bonus, 2)


def build_query_string(q_spec: dict[str, Any], now: datetime.datetime, lookback_override: int | None) -> str:
    parts = [str(q_spec["q"]).strip(), "archived:false", "fork:false"]
    created_days = q_spec.get("created_within_days")
    if lookback_override is not None and created_days is not None:
        created_days = min(int(created_days), lookback_override * 2)
    if created_days:
        dt = (now - datetime.timedelta(days=int(created_days))).strftime("%Y-%m-%d")
        parts.append(f"created:>={dt}")
    pushed_days = q_spec.get("pushed_within_days")
    if pushed_days:
        dt = (now - datetime.timedelta(days=int(pushed_days))).strftime("%Y-%m-%d")
        parts.append(f"pushed:>={dt}")
    min_stars = int(q_spec.get("min_stars") or 0)
    if min_stars > 0:
        parts.append(f"stars:>={min_stars}")
    return " ".join(parts)


def collect_tracks(
    cfg: dict[str, Any],
    seen: dict[str, dict[str, Any]],
    *,
    token: str,
    lookback_override: int | None = None,
) -> list[dict[str, Any]]:
    now = utc_now()
    gcfg = cfg.get("global") or {}
    exclude_kws = [k.lower() for k in (gcfg.get("exclude_keywords") or [])]
    resurface_delta = int(gcfg.get("resurface_star_delta", 500))
    resurface_ratio = float(gcfg.get("resurface_star_ratio", 2.0))

    picked_global: set[str] = set()
    track_results: list[dict[str, Any]] = []

    for track in cfg.get("tracks") or []:
        t_id = str(track["id"])
        t_name = str(track["name"])
        max_items = int(track.get("max_items") or gcfg.get("max_per_track") or 5)
        must_match_any = [k.lower() for k in (track.get("must_match_any") or [])]
        candidates: dict[str, dict[str, Any]] = {}

        for q_spec in track.get("queries") or []:
            q_str = build_query_string(q_spec, now, lookback_override)
            items = search_github_repos(q_str, token=token, per_page=15)
            # Gentle pacing for GitHub Search API (30 req/min authenticated, 10 req/min unauth)
            time.sleep(0.6 if token else 2.2)

            for raw in items:
                full_name = str(raw.get("full_name") or "").strip()
                if not full_name or full_name in picked_global:
                    continue
                if raw.get("archived") or raw.get("disabled") or raw.get("fork"):
                    continue

                blob = f"{full_name} {raw.get('description') or ''} {' '.join(raw.get('topics') or [])}".lower()
                if any(kw in blob for kw in exclude_kws):
                    continue
                if must_match_any and not any(kw in blob for kw in must_match_any):
                    continue

                stars = int(raw.get("stargazers_count") or 0)
                prev = seen.get(full_name)
                resurfaced = False
                star_delta = 0
                if prev is not None:
                    prev_stars = int(prev.get("stars") or 0)
                    star_delta = stars - prev_stars
                    if not (star_delta >= resurface_delta or (prev_stars > 0 and stars >= prev_stars * resurface_ratio and star_delta >= 150)):
                        continue
                    resurfaced = True

                sc = score_repo(raw, now)
                existing = candidates.get(full_name)
                if existing is None or sc > existing["score"]:
                    candidates[full_name] = {
                        "full_name": full_name,
                        "html_url": str(raw.get("html_url") or f"https://github.com/{full_name}"),
                        "description": str(raw.get("description") or "").strip(),
                        "stars": stars,
                        "forks": int(raw.get("forks_count") or 0),
                        "language": str(raw.get("language") or "Markdown/Other"),
                        "topics": list(raw.get("topics") or [])[:6],
                        "created_at": str(raw.get("created_at") or "")[:10],
                        "pushed_at": str(raw.get("pushed_at") or "")[:10],
                        "score": sc,
                        "resurfaced": resurfaced,
                        "star_delta": star_delta,
                        "readme_snippet": "",
                        "ai_verdict": "",
                        "ai_score": 0,
                        "ai_compat": "",
                        "ai_summary": "",
                        "ai_delta": "",
                        "ai_next_step": "",
                    }

        ranked = sorted(candidates.values(), key=lambda r: (r["score"], r["stars"]), reverse=True)[:max_items]
        for repo in ranked:
            picked_global.add(repo["full_name"])
            if token:
                repo["readme_snippet"] = fetch_readme_snippet(repo["full_name"], token)

        track_results.append(
            {
                "id": t_id,
                "name": t_name,
                "description": str(track.get("description") or ""),
                "items": ranked,
            }
        )

    return track_results


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    s = raw_text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    parsed = json.loads(s)
    return parsed if isinstance(parsed, dict) else {}


def _discover_gemini_models(api_key: str) -> list[str]:
    """Query Gemini /v1beta/models dynamically so newly created keys never break on retired model IDs."""
    status, data = http_json(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        headers={"x-goog-api-key": api_key},
        timeout=20,
    )
    if status != 200 or not isinstance(data, dict):
        return []

    skip_tokens = (
        "tts", "image", "audio", "live", "robotics", "computer-use",
        "embedding", "aqa", "deep-research", "veo", "imagen", "nano", "gemma", "learnlm",
    )
    scored: list[tuple[tuple[int, int, int, int, int], str]] = []
    for m in data.get("models") or []:
        if not isinstance(m, dict):
            continue
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = str(m.get("name") or "")
        short = raw_name[len("models/") :] if raw_name.startswith("models/") else raw_name
        low = short.lower()
        if not low.startswith("gemini-"):
            continue
        if any(tok in low for tok in skip_tokens):
            continue

        # Parse semantic version e.g. gemini-3.5-flash -> (3, 5); alias *-latest gets high rank
        if low in ("gemini-flash-latest", "gemini-flash-lite-latest"):
            ver_maj, ver_min = (90, 1 if low == "gemini-flash-latest" else 0)
        else:
            vm = re.match(r"^gemini-(\d+)(?:\.(\d+))?", low)
            if not vm:
                continue
            ver_maj = int(vm.group(1))
            ver_min = int(vm.group(2) or 0)
            # Skip legacy 1.x / 2.0 / 2.5 when newer models exist
            if ver_maj < 2:
                continue

        tier_rank = 3 if ("flash" in low and "lite" not in low) else (2 if "flash-lite" in low else (1 if "pro" in low else 0))
        stable_rank = 0 if any(tag in low for tag in ("exp", "preview", "001", "002")) else 1
        # Prioritize newest generation first, then flash tier, then stable
        scored.append(((ver_maj, ver_min, tier_rank, stable_rank, -len(short)), short))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _, name in scored:
        if name not in out:
            out.append(name)
    return out[:6]


def _call_gemini_json(api_key: str, model: str, sys_prompt: str, user_payload: str) -> tuple[bool, dict[str, Any], str]:
    clean_model = model.strip()
    if clean_model.startswith("models/"):
        clean_model = clean_model[len("models/") :]
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(clean_model)}:generateContent"

    payload = {
        "systemInstruction": {"parts": [{"text": sys_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }
    status, data = http_json(
        endpoint,
        method="POST",
        headers={"x-goog-api-key": api_key},
        payload=payload,
        timeout=90,
    )
    if status != 200 or not isinstance(data, dict):
        err_msg = ""
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            err_msg = str(data["error"].get("message") or "")[:180]
        return False, {}, f"HTTP {status}: {err_msg or str(data)[:180]}"
    try:
        candidates = data.get("candidates") or []
        parts = candidates[0]["content"]["parts"]
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
        if not text.strip():
            text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        return True, _parse_json_object(text), ""
    except Exception as exc:
        return False, {}, f"parse error: {exc}"


def _call_openai_compat_json(
    endpoint: str, api_key: str, model: str, sys_prompt: str, user_payload: str
) -> tuple[bool, dict[str, Any], str]:
    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 3000,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_payload},
        ],
    }
    status, data = http_json(
        endpoint,
        method="POST",
        headers={"Authorization": f"Bearer {api_key}"},
        payload=payload,
        timeout=75,
    )
    if status != 200 or not isinstance(data, dict):
        err_msg = ""
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            err_msg = str(data["error"].get("message") or "")[:180]
        return False, {}, f"HTTP {status}: {err_msg or str(data)[:180]}"
    try:
        content = data["choices"][0]["message"]["content"]
        return True, _parse_json_object(str(content)), ""
    except Exception as exc:
        return False, {}, f"parse error: {exc}"


def load_user_profile() -> str:
    if not PROFILE_PATH.exists():
        return ""
    try:
        return PROFILE_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def enrich_with_ai_summaries(track_results: list[dict[str, Any]], github_token: str) -> tuple[str, str, str]:
    """
    Personalized usefulness evaluation against `config/profile.md` via:
    1) Native Gemini API (`GEMINI_API_KEY`, default `gemini-2.5-flash` -> fallback `gemini-2.5-flash-lite`)
    2) Custom OpenAI-compatible API (`LLM_API_KEY`)
    3) Built-in GitHub Models (`GITHUB_TOKEN` + `models: read`)
    Returns `(backend_label, weekly_overview, diag_note)`.
    """
    if os.environ.get("ENABLE_AI_SUMMARY", "1").strip() == "0":
        return "", "", "ENABLE_AI_SUMMARY=0"

    all_items = [item for tr in track_results for item in tr["items"]]
    if not all_items:
        return "", "", ""

    profile_text = load_user_profile()

    def _build_payload(readme_cap: int) -> str:
        compact_input = [
            {
                "repo": it["full_name"],
                "track": tr["name"],
                "stars": it["stars"],
                "lang": it["language"],
                "topics": it["topics"][:4],
                "desc": it["description"][:260],
                "readme": it["readme_snippet"][:readme_cap],
            }
            for tr in track_results
            for it in tr["items"]
        ]
        return json.dumps(compact_input, ensure_ascii=False)

    full_payload = _build_payload(650)
    compact_payload = _build_payload(220)

    sys_prompt = (
        "你是用户的个人技术参谋与开源工具严选官。你的核心任务不是罗列项目，而是替用户**严格评估每个 GitHub 仓库对他到底有没有用**，"
        "果断淘汰无关/重复/不兼容的噪音，只把真正值得试用或借鉴的少数项目推到前面。\n\n"
        f"### 用户画像与已有工具链\n{profile_text}\n\n"
        "### 评估硬约束\n"
        "1. 严格依据给定的描述、语言、标签和 README 片段判断，不得臆造未提及的功能。\n"
        "2. 宁缺毋滥：游戏/3D/币圈/渗透测试/仅限 macOS 的本地工具、或与用户现有 `self-memory` 等工具重复且无明显优势的项目，一律判 `skip`（1~5分）。\n"
        "3. 表达平实、克制、直给结论，禁用“赋能/抓手/破局/生态闭环/护城河”等套话。\n"
        "4. 仅返回严格 JSON 对象，结构如下：\n"
        "{\n"
        "  \"overview\": \"2~3 句话给本周总判断：值不值得花时间？最该先看哪 1~2 个？如果没有必装项就直说本周可跳过\",\n"
        "  \"items\": {\n"
        "    \"owner/repo\": {\n"
        "      \"verdict\": \"install | borrow | watch | skip\",\n"
        "      \"score\": 1到10的整数,\n"
        "      \"compat\": \"简短说明平台兼容性，如 Windows可用 / 跨平台CLI / 仅macOS / 纯文档Skill\",\n"
        "      \"summary\": \"35~70字，一句话说清它干什么；若 verdict=skip，只需 15~30字写明淘汰原因\",\n"
        "      \"delta\": \"40~80字，对比用户现有工具链，说清真正的增量价值或具体可借鉴的1~2个设计点（skip可留空）\",\n"
        "      \"next_step\": \"15~35字，明确建议怎么处理（如：直接发给Antigravity安装试用 / 只借鉴XX机制 / 跳过）\"\n"
        "    }\n"
        "  }\n"
        "}"
    )

    attempts: list[tuple[str, Any]] = []
    diag_errors: list[str] = []

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        print(f"[ai] GEMINI_API_KEY detected (len={len(gemini_key)})")
        configured_g = os.environ.get("GEMINI_MODEL", "").strip()
        gemini_models: list[str] = []
        if configured_g and configured_g.lower() != "auto":
            gemini_models.append(configured_g)
        discovered = _discover_gemini_models(gemini_key)
        if discovered:
            print(f"[ai] Discovered Gemini models: {discovered}")
            for dm in discovered:
                if dm not in gemini_models:
                    gemini_models.append(dm)
        for fb in ("gemini-flash-latest", "gemini-flash-lite-latest"):
            if fb not in gemini_models:
                gemini_models.append(fb)
        for gm in gemini_models[:5]:
            attempts.append(
                (
                    f"Gemini API ({gm})",
                    lambda m=gm, k=gemini_key: _call_gemini_json(k, m, sys_prompt, full_payload),
                )
            )
    else:
        print("[ai] GEMINI_API_KEY not set")
        diag_errors.append("未配置 GEMINI_API_KEY")

    llm_key = os.environ.get("LLM_API_KEY", "").strip()
    if llm_key:
        endpoint = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1/chat/completions").strip()
        if not endpoint.endswith("/chat/completions"):
            endpoint = endpoint.rstrip("/") + "/chat/completions"
        model = os.environ.get("LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
        attempts.append(
            (
                f"Custom LLM ({model})",
                lambda e=endpoint, k=llm_key, m=model: _call_openai_compat_json(e, k, m, sys_prompt, full_payload),
            )
        )

    if github_token and os.environ.get("USE_GITHUB_MODELS", "1").strip() != "0":
        gh_model = os.environ.get("GITHUB_MODELS_MODEL", "openai/gpt-4o-mini").strip() or "openai/gpt-4o-mini"
        attempts.append(
            (
                f"GitHub Models ({gh_model})",
                lambda m=gh_model, k=github_token: _call_openai_compat_json(
                    "https://models.github.ai/inference/chat/completions", k, m, sys_prompt, compact_payload
                ),
            )
        )

    for backend_label, caller in attempts:
        ok, parsed, err = caller()
        if not ok:
            print(f"[warn] {backend_label} failed, trying fallback: {err}", file=sys.stderr)
            diag_errors.append(f"{backend_label} 失败({err[:90]})")
            continue
        items_map = parsed.get("items") if isinstance(parsed.get("items"), dict) else parsed.get("summaries")
        overview = str(parsed.get("overview") or "").strip()
        if isinstance(items_map, dict):
            matched = 0
            for it in all_items:
                val = items_map.get(it["full_name"])
                if isinstance(val, dict):
                    v = str(val.get("verdict") or "").strip().lower()
                    if v not in VERDICT_META:
                        v = "watch"
                    try:
                        sc = max(1, min(10, int(val.get("score") or 5)))
                    except (TypeError, ValueError):
                        sc = 5
                    it["ai_verdict"] = v
                    it["ai_score"] = sc
                    it["ai_compat"] = str(val.get("compat") or "").strip()
                    it["ai_summary"] = str(val.get("summary") or "").strip()
                    it["ai_delta"] = str(val.get("delta") or "").strip()
                    it["ai_next_step"] = str(val.get("next_step") or "").strip()
                    matched += 1
                elif isinstance(val, str) and val.strip():
                    it["ai_verdict"] = "watch"
                    it["ai_score"] = 6
                    it["ai_summary"] = val.strip()
                    matched += 1
            if matched > 0:
                print(f"[ok] AI evaluation generated via {backend_label} ({matched}/{len(all_items)} repos)")
                return backend_label, overview, ""
            diag_errors.append(f"{backend_label} 返回 JSON 未匹配到仓库名")

    return "", "", "；".join(diag_errors[:3])


def _split_evaluated_items(track_results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for tr in track_results:
        for it in tr["items"]:
            row = dict(it)
            row["track_name"] = tr["name"]
            if row.get("ai_verdict") == "skip":
                skipped.append(row)
            else:
                kept.append(row)
    kept.sort(
        key=lambda r: (
            VERDICT_META.get(r.get("ai_verdict") or "watch", (1, "", ""))[0],
            int(r.get("ai_score") or 0),
            int(r.get("stars") or 0),
        ),
        reverse=True,
    )
    return kept, skipped


def render_markdown_digest(
    track_results: list[dict[str, Any]],
    *,
    run_dt: datetime.datetime,
    ai_backend: str,
    ai_overview: str = "",
    ai_diag: str = "",
) -> tuple[str, str, str]:
    """
    Returns `(title, archive_markdown, push_markdown)`.
    - When AI evaluation succeeded: leads with actionable verdicts (install / borrow / watch) and
      collapses skipped noise so WeChat pushes stay crisp and decision-first.
    - When AI is off/unavailable: falls back cleanly to grouped raw track digest.
    """
    iso_year, iso_week, _ = run_dt.isocalendar()
    week_id = f"{iso_year}-W{iso_week:02d}"
    date_str = run_dt.strftime("%Y-%m-%d %H:%M CST")
    total_count = sum(len(tr["items"]) for tr in track_results)

    if total_count == 0:
        title = f"GitHub 研判周报（{week_id}｜本周无新增）"
        body = f"# {title}\n\n> 巡检时间：{date_str}\n\n本周未发现符合门槛且尚未看过的新增仓库，省心跳过。\n"
        return title, body, body

    has_eval = bool(ai_backend) and any(it.get("ai_verdict") for tr in track_results for it in tr["items"])

    if has_eval:
        kept, skipped = _split_evaluated_items(track_results)
        install_cnt = sum(1 for r in kept if r.get("ai_verdict") == "install")
        borrow_cnt = sum(1 for r in kept if r.get("ai_verdict") == "borrow")
        title = f"GitHub 实用研判（{week_id}｜精选 {len(kept)}/{total_count}：试用{install_cnt}·借鉴{borrow_cnt}）"

        push_lines = [
            f"# {title}",
            "",
            f"> 巡检时间：{date_str} ｜ 评估引擎：{ai_backend} ｜ 自动过滤噪音 {len(skipped)} 项",
            "",
        ]
        if ai_overview:
            push_lines.extend(["## 🎯 本周总判断", "", ai_overview, ""])

        if not kept:
            push_lines.extend(
                [
                    "## 本周无必装或强推荐项目",
                    "",
                    f"共扫描 {total_count} 个热门候选仓库，均因平台不兼容、领域无关或与现有工具重复被自动过滤，本周可以直接跳过。",
                    "",
                ]
            )
        else:
            push_lines.append(f"## 精选建议（共 {len(kept)} 项，按实用度排序）")
            push_lines.append("")
            for idx, it in enumerate(kept, 1):
                v_label = VERDICT_META.get(it.get("ai_verdict") or "watch", (1, "👀 持续观察", ""))[1]
                score_str = f"{it['ai_score']}/10" if it.get("ai_score") else "-"
                compat_str = f" ｜ {it['ai_compat']}" if it.get("ai_compat") else ""
                badge = f" 🔥+{it['star_delta']}★" if it["resurfaced"] else ""
                push_lines.append(
                    f"### {idx}. {v_label}（{score_str}）— [{it['full_name']}]({it['html_url']})"
                )
                push_lines.append(
                    f"- **基本信息**：⭐ {it['stars']}{badge} ｜ `{it['language']}`{compat_str} ｜ 分类：{it['track_name']}"
                )
                if it.get("ai_summary"):
                    push_lines.append(f"- **核心功能**：{it['ai_summary']}")
                if it.get("ai_delta"):
                    push_lines.append(f"- **相对你现有体系的价值**：{it['ai_delta']}")
                if it.get("ai_next_step"):
                    push_lines.append(f"- **建议行动**：{it['ai_next_step']}")
                push_lines.append("")

        if skipped:
            push_lines.append(f"## 🗑️ 已自动过滤（{len(skipped)} 项）")
            push_lines.append("")
            for it in skipped:
                reason = it.get("ai_summary") or it.get("description") or "与当前场景关联度低"
                if len(reason) > 55:
                    reason = reason[:53].rstrip() + "…"
                push_lines.append(f"- `{it['full_name']}`（⭐{it['stars']}）：{reason}")
            push_lines.append("")

        push_md = "\n".join(push_lines)

        # Archive markdown adds full raw candidate list inside <details> for complete provenance
        archive_lines = list(push_lines)
        archive_lines.append("<details>")
        archive_lines.append(f"<summary>展开查看原始抓取候选明细（共 {total_count} 项）</summary>\n")
        for tr in track_results:
            archive_lines.append(f"### {tr['name']}（{len(tr['items'])}）")
            for it in tr["items"]:
                archive_lines.append(
                    f"- [{it['full_name']}]({it['html_url']}) ⭐{it['stars']} (`{it['language']}`) — {it['description']}"
                )
            archive_lines.append("")
        archive_lines.append("</details>\n")
        return title, "\n".join(archive_lines), push_md

    # Fallback: pure-script grouped digest when AI is disabled or unavailable
    title = f"GitHub 实用 Skill 与工具周报（{week_id}｜共 {total_count} 项）"
    diag_suffix = f" ｜ 原因：{ai_diag}" if ai_diag else ""
    lines = [
        f"# {title}",
        "",
        f"> 巡检时间：{date_str} ｜ 评估模式：纯脚本结构化筛选（AI 未启用或临时降级{diag_suffix}）",
        "",
    ]
    for tr in track_results:
        lines.append(f"## {tr['name']}（{len(tr['items'])}）")
        if tr["description"]:
            lines.append(f"_{tr['description']}_")
        lines.append("")
        if not tr["items"]:
            lines.append("- 本周无新增入选项目。")
            lines.append("")
            continue
        for idx, it in enumerate(tr["items"], 1):
            badge = f" 🔥二次飙升 +{it['star_delta']}★" if it["resurfaced"] else ""
            topics_str = f" ｜ 标签：`{'`, `'.join(it['topics'][:4])}`" if it["topics"] else ""
            lines.append(
                f"{idx}. **[{it['full_name']}]({it['html_url']})** — ⭐ **{it['stars']}**{badge} ｜ `{it['language']}` ｜ 创建 {it['created_at']} / 更新 {it['pushed_at']}{topics_str}"
            )
            if it["description"]:
                lines.append(f"   - **原简介**：{it['description']}")
        lines.append("")

    raw_md = "\n".join(lines)
    return title, raw_md, raw_md


def render_compact_push_body(track_results: list[dict[str, Any]], report_url: str, max_chars: int = 3400) -> str:
    kept, skipped = _split_evaluated_items(track_results)
    lines: list[str] = []
    if any(it.get("ai_verdict") for it in kept) or skipped:
        for it in kept[:8]:
            v_label = VERDICT_META.get(it.get("ai_verdict") or "watch", (1, "👀", ""))[1]
            note = it.get("ai_delta") or it.get("ai_summary") or it["description"] or ""
            if len(note) > 85:
                note = note[:83].rstrip() + "…"
            lines.append(f"- {v_label} [{it['full_name']}]({it['html_url']}) ({it.get('ai_score', '-')}/10, ⭐{it['stars']})：{note}")
        if skipped:
            lines.append(f"\n（已自动过滤 {len(skipped)} 个无关/重复/非 Windows 项目）")
    else:
        for tr in track_results:
            if not tr["items"]:
                continue
            lines.append(f"**{tr['name']}**")
            for it in tr["items"]:
                note = it["description"] or "（无简介）"
                if len(note) > 90:
                    note = note[:88].rstrip() + "…"
                surge = f" (+{it['star_delta']})" if it["resurfaced"] else ""
                lines.append(f"- [{it['full_name']}]({it['html_url']}) ⭐{it['stars']}{surge}：{note}")
            lines.append("")
    if report_url:
        lines.append(f"\n完整周报：{report_url}")
    body = "\n".join(lines).strip()
    if len(body) > max_chars:
        body = body[: max_chars - 60].rstrip() + f"\n…\n完整周报：{report_url or '请查看仓库 digests/'}"
    return body


def push_feishu(title: str, body_md: str, report_url: str) -> bool:
    webhook = os.environ.get("FEISHU_WEBHOOK", "").strip()
    if not webhook:
        return False
    secret = os.environ.get("FEISHU_SECRET", "").strip()
    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": "blue",
            },
            "elements": [
                {"tag": "markdown", "content": body_md},
            ],
        },
    }
    if report_url:
        payload["card"]["elements"].append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "查看完整周报"},
                        "type": "primary",
                        "url": report_url,
                    }
                ],
            }
        )
    if secret:
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        sign = base64.b64encode(hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()).decode("utf-8")
        payload["timestamp"] = ts
        payload["sign"] = sign

    status, resp = http_json(webhook, method="POST", payload=payload, timeout=15)
    ok = status == 200 and (isinstance(resp, dict) and resp.get("code", 0) == 0 and resp.get("StatusCode", 0) == 0)
    print(f"[push] Feishu -> ok={ok} (HTTP {status})")
    return ok


def push_bark(title: str, track_results: list[dict[str, Any]], report_url: str) -> bool:
    bark_url = os.environ.get("BARK_URL", "").strip().rstrip("/")
    if not bark_url:
        return False
    highlights: list[str] = []
    for tr in track_results:
        for it in tr["items"][:2]:
            highlights.append(f"• {it['full_name']} (⭐{it['stars']})")
    body = "\n".join(highlights[:8]) or "本周无新增项目"
    payload: dict[str, Any] = {
        "title": title,
        "body": body,
        "group": "GitHubRadar",
    }
    if report_url:
        payload["url"] = report_url
    status, resp = http_json(bark_url, method="POST", payload=payload, timeout=15)
    ok = status == 200 and (isinstance(resp, dict) and resp.get("code", 200) == 200)
    print(f"[push] Bark -> ok={ok} (HTTP {status})")
    return ok


def push_serverchan(title: str, full_md: str) -> bool:
    key = os.environ.get("SERVERCHAN_KEY", "").strip()
    if not key:
        return False
    if key.startswith("sctp"):
        m = re.match(r"^sctp(\d+)t", key)
        if not m:
            print("[warn] Invalid ServerChan3 key format", file=sys.stderr)
            return False
        url = f"https://{m.group(1)}.push.ft07.com/send/{key}.send"
    else:
        url = f"https://sctapi.ftqq.com/{key}.send"
    status, resp = http_json(url, method="POST", payload={"title": title, "desp": full_md}, timeout=20)
    ok = status == 200 and (isinstance(resp, dict) and resp.get("code", 0) == 0)
    print(f"[push] ServerChan -> ok={ok} (HTTP {status})")
    return ok


def push_wecom(title: str, body_md: str) -> bool:
    webhook = os.environ.get("WECOM_WEBHOOK", "").strip()
    if not webhook:
        return False
    content = f"### {title}\n{body_md}"
    # WeCom markdown limit is 4096 UTF-8 bytes
    encoded = content.encode("utf-8")
    if len(encoded) > 3950:
        content = encoded[:3900].decode("utf-8", errors="ignore").rstrip() + "\n..."
    payload = {"msgtype": "markdown", "markdown": {"content": content}}
    status, resp = http_json(webhook, method="POST", payload=payload, timeout=15)
    ok = status == 200 and (isinstance(resp, dict) and resp.get("errcode", 0) == 0)
    print(f"[push] WeCom -> ok={ok} (HTTP {status})")
    return ok


def create_github_issue(title: str, full_md: str, token: str) -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repo or not token or os.environ.get("CREATE_ISSUE", "0").strip() != "1":
        return ""
    url = f"https://api.github.com/repos/{repo}/issues"
    status, resp = http_json(
        url,
        method="POST",
        headers=github_headers(token),
        payload={"title": title, "body": full_md, "labels": ["weekly-radar"]},
        timeout=20,
    )
    if status == 422:
        # Retry without labels if label doesn't exist yet
        status, resp = http_json(
            url,
            method="POST",
            headers=github_headers(token),
            payload={"title": title, "body": full_md},
            timeout=20,
        )
    if status in (200, 201) and isinstance(resp, dict):
        issue_url = str(resp.get("html_url") or "")
        print(f"[push] GitHub Issue -> {issue_url}")
        return issue_url
    print(f"[warn] GitHub Issue creation failed (HTTP {status}): {str(resp)[:200]}", file=sys.stderr)
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Run GitHub Skill & Tool Radar")
    parser.add_argument("--dry-run", action="store_true", help="Do not update seen_repos.json or send external pushes")
    parser.add_argument("--lookback-days", type=int, default=None, help="Optional lookback override in days")
    parser.add_argument("--output", type=str, default="", help="Optional custom output Markdown path")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    seen = load_seen_state()

    run_dt = beijing_now()
    iso_year, iso_week, _ = run_dt.isocalendar()
    week_id = f"{iso_year}-W{iso_week:02d}"

    track_results = collect_tracks(cfg, seen, token=token, lookback_override=args.lookback_days)
    ai_backend, ai_overview, ai_diag = enrich_with_ai_summaries(track_results, token)
    title, full_md, push_md = render_markdown_digest(
        track_results,
        run_dt=run_dt,
        ai_backend=ai_backend,
        ai_overview=ai_overview,
        ai_diag=ai_diag,
    )

    DIGESTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = pathlib.Path(args.output) if args.output else (DIGESTS_DIR / f"{week_id}.md")
    out_path.write_text(full_md, encoding="utf-8", newline="\n")
    print(f"[ok] Saved digest: {out_path} ({len(full_md)} chars)")

    # Write GitHub Actions job summary when running in Actions
    gh_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if gh_summary:
        try:
            with open(gh_summary, "a", encoding="utf-8") as f:
                f.write(full_md + "\n")
        except OSError:
            pass

    if args.dry_run:
        print("[dry-run] Skipped state update and external notifications.")
        return 0

    # Update deduplication state
    now_str = run_dt.isoformat(timespec="seconds")
    for tr in track_results:
        for it in tr["items"]:
            seen[it["full_name"]] = {
                "stars": it["stars"],
                "track": tr["id"],
                "last_seen": now_str,
            }
    save_seen_state(seen)

    repo_slug = os.environ.get("GITHUB_REPOSITORY", "").strip()
    branch = os.environ.get("GITHUB_REF_NAME", "main").strip() or "main"
    report_url = f"https://github.com/{repo_slug}/blob/{branch}/digests/{week_id}.md" if repo_slug else ""

    issue_url = create_github_issue(title, full_md, token)
    link_url = issue_url or report_url
    compact_md = render_compact_push_body(track_results, link_url)

    pushed_any = False
    for fn in (
        lambda: push_feishu(title, compact_md, link_url),
        lambda: push_bark(title, track_results, link_url),
        lambda: push_serverchan(title, push_md),
        lambda: push_wecom(title, compact_md),
    ):
        try:
            if fn():
                pushed_any = True
        except Exception as exc:
            print(f"[warn] Notification error: {exc}", file=sys.stderr)

    if not pushed_any and not issue_url:
        print("[info] No external webhook secret configured; digest archived in digests/ and Actions summary.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

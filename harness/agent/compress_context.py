"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_PROMPT_CHARS = 60_000
MAX_TRIED_LOG_ITEMS = 6
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_DECORATIVE_LINE_RE = re.compile(r"^[\s\-_=~*•·]+$")
_TAG_BLOCK_RE = re.compile(
    r"<(delegation|progress_log|verified_facts|unverified_hypotheses|route_and_tools)>\s*(.*?)\s*</\1>",
    re.DOTALL,
)
_REFS_SECTION_RE = re.compile(
    r"(interactive_refs:\s*)(\[.*?\])(\s*</current_snapshot>)",
    re.DOTALL,
)


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _compact_progress_log(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw.strip()
    if not isinstance(data, Mapping):
        return _compact_json(data)

    tried = data.get("tried_actions_log")
    compact_tried: list[dict[str, Any]] = []
    if isinstance(tried, list):
        tail = tried[-MAX_TRIED_LOG_ITEMS:]
        for item in tail:
            if not isinstance(item, Mapping):
                continue
            rec: dict[str, Any] = {
                "st": item.get("step"),
                "act": item.get("action_type"),
                "name": item.get("name"),
                "ok": item.get("ok"),
            }
            if item.get("region"):
                rec["reg"] = item.get("region")
            if item.get("error_code") and item.get("error_code") != "OK":
                rec["err"] = item.get("error_code")
            if item.get("gate_verdict") and item.get("gate_verdict") != "ALLOW":
                rec["gate"] = item.get("gate_verdict")
            compact_tried.append(rec)

    out: dict[str, Any] = {
        "rooms_completed": data.get("rooms_completed") or [],
        "page_events": data.get("page_events") or {},
        "recent_actions": compact_tried,
    }
    return _compact_json(out)


def _compact_verified_facts(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw.strip()
    if isinstance(data, Mapping):
        slim: dict[str, Any] = {}
        for k, v in data.items():
            if isinstance(v, Mapping):
                rec: dict[str, Any] = {"value": v.get("value"), "status": v.get("status", "verified_active")}
                if v.get("durability"):
                    rec["dur"] = v.get("durability")
                slim[str(k)] = rec
            else:
                slim[str(k)] = v
        return _compact_json(slim)
    if isinstance(data, list):
        slim_list: list[Any] = []
        for item in data:
            if isinstance(item, Mapping):
                rec = {"key": item.get("key"), "value": item.get("value"), "status": item.get("status", "verified_active")}
                if item.get("durability"):
                    rec["dur"] = item.get("durability")
                slim_list.append(rec)
            else:
                slim_list.append(item)
        return _compact_json(slim_list)
    return _compact_json(data)


def _compact_unverified(raw: str) -> str:
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return raw.strip()
    header = ""
    json_part = raw.strip()
    if not lines[0].startswith(("[", "{")):
        header = lines[0]
        json_part = "\n".join(lines[1:]).strip()
    try:
        data = json.loads(json_part)
    except Exception:  # noqa: BLE001
        return "\n".join(lines)
    if isinstance(data, list):
        slim_list = [
            {"key": x.get("key"), "value": x.get("value"), "status": x.get("status", "unverified")}
            if isinstance(x, Mapping)
            else x
            for x in data
        ]
        body = _compact_json(slim_list)
    else:
        body = _compact_json(data)
    return f"{header}\n{body}" if header else body


def _compact_generic_json(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw.strip()
    return _compact_json(data)


def _compact_refs_match(match: re.Match[str]) -> str:
    prefix, raw_arr, suffix = match.group(1), match.group(2), match.group(3)
    try:
        items = json.loads(raw_arr)
    except Exception:  # noqa: BLE001
        return match.group(0)
    if not isinstance(items, list):
        return match.group(0)
    lines: list[str] = []
    for it in items:
        if not isinstance(it, Mapping):
            lines.append(_compact_json(it))
            continue
        slim: dict[str, Any] = {}
        for k, v in it.items():
            if v is None or v == "" or v is False or v == []:
                continue
            slim[str(k)] = v
        lines.append(_compact_json(slim))
    return f"{prefix}\n" + "\n".join(lines) + f"\n{suffix.lstrip()}"


def _replace_tag_block(match: re.Match[str]) -> str:
    tag, body = match.group(1), match.group(2)
    if tag == "progress_log":
        comp = _compact_progress_log(body)
    elif tag == "verified_facts":
        comp = _compact_verified_facts(body)
    elif tag == "unverified_hypotheses":
        comp = _compact_unverified(body)
    else:
        comp = _compact_generic_json(body)
    return f"<{tag}>\n{comp}\n</{tag}>"


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Giữ trọn các khối bằng chứng (`<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`,
    `<progress_log>`, `alerts`, danh sách `refs`) nhưng nén JSON 1 dòng, cắt `tried_actions_log`
    chỉ giữ các bước gần nhất và loại bỏ khoảng trắng/dòng trang trí thừa để giảm ~50-65% token.
    """
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt if isinstance(default_prompt, str) else ""

    text = _TAG_BLOCK_RE.sub(_replace_tag_block, default_prompt)
    text = _REFS_SECTION_RE.sub(_compact_refs_match, text)

    cleaned_lines: list[str] = []
    prev_line: str | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _DECORATIVE_LINE_RE.match(stripped):
            continue
        line = _MULTI_SPACE_RE.sub(" ", stripped)
        if line == prev_line:
            continue
        cleaned_lines.append(line)
        prev_line = line

    compressed = "\n".join(cleaned_lines).strip()
    if not compressed:
        return default_prompt[:MAX_PROMPT_CHARS]
    if len(compressed) > MAX_PROMPT_CHARS:
        compressed = compressed[:MAX_PROMPT_CHARS]
    return compressed

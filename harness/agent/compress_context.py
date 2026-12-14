"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_PROMPT_CHARS = 60_000
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_DECORATIVE_LINE_RE = re.compile(r"^[\s\-_=~*•·]+$")


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Giữ trọn các khối bằng chứng (`<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`,
    `<progress_log>`, `alerts`, danh sách `refs`) nhưng loại bỏ dòng trống thừa, dòng trang trí
    và dòng lặp liên tiếp để tiết kiệm token đầu vào.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự
    """
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt if isinstance(default_prompt, str) else ""

    cleaned_lines: list[str] = []
    prev_line: str | None = None
    in_ax_tree = False
    ax_lines_kept = 0
    max_ax_lines = 80

    for raw_line in default_prompt.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if _DECORATIVE_LINE_RE.match(stripped):
            continue

        lower = stripped.lower()
        if "<ax_tree" in lower or "aria_snapshot" in lower:
            in_ax_tree = True
        elif "</ax_tree" in lower or (in_ax_tree and stripped.startswith("<") and not stripped.startswith("<ax_tree")):
            in_ax_tree = False

        if in_ax_tree:
            ax_lines_kept += 1
            if ax_lines_kept > max_ax_lines:
                continue

        # Bảo toàn thụt lề nhẹ trong ax_tree, rút gọn khoảng trắng thừa ở dòng thường
        if in_ax_tree:
            line = raw_line.rstrip()
        else:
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

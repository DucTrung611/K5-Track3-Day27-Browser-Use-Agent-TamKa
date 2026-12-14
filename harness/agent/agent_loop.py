"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

VALID_ACTION_TYPES: frozenset[str] = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})


def _extract_valid_action(resp: Any) -> dict[str, Any] | None:
    """Trích xuất `dict` hành động hợp lệ từ phản hồi `call_chat`."""
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and str(parsed.get("type") or "") in VALID_ACTION_TYPES:
        return dict(parsed)
    return None


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước qua `llm_tools` (tối đa 2/3 lời gọi khi cần sửa JSON lỗi).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k AgentLoop   # $0, kiểm gọi llm_tools giả lập & trần 3 calls/bước
    """
    _ = snapshot
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    model = str(route.get("model") or "")
    reasoning = str(route.get("reasoning_effort") or "default")
    max_tokens = route.get("max_output_tokens")
    temperature = route.get("temperature")

    # Lượt gọi 1: lập kế hoạch hành động bằng model đã định tuyến
    resp: Any = None
    raw_snippet = ""
    try:
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=model,
            reasoning_effort=reasoning,
            max_output_tokens=max_tokens,
            temperature=temperature,
            send_image=send_img,
        )
    except Exception as exc:  # noqa: BLE001
        err_name = type(exc).__name__
        if err_name == "LLMContentError" or "JSON" in str(exc):
            raw_snippet = str(exc)[:400]
        else:
            raise

    action = _extract_valid_action(resp)
    if action is not None:
        return action

    # Lượt gọi 2 (chỉ khi lượt 1 trả JSON lỗi / bị cắt ngắn): yêu cầu sửa đúng định dạng JSON
    if not raw_snippet and isinstance(resp, Mapping):
        raw_snippet = str(resp.get("text") or "")[:400]
    repair_prompt = (
        "Phản hồi trước chưa phải JSON hành động hợp lệ.\n"
        f"Nội dung cũ: {raw_snippet}\n"
        "Hãy trả về DUY NHẤT một đối tượng JSON hợp lệ có trường \"type\" thuộc "
        "click_ref | fill_ref | select_ref | check_ref | navigate | visual_triage_shelf | "
        "set_lock_wheels | request_handoff | wait | done, kèm \"ref\"/\"value\"/\"region\"/\"reason\" nếu cần.\n\n"
        f"Ngữ cảnh hiện tại:\n{user_text[:4000]}"
    )
    resp_retry = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=repair_prompt,
        model=model,
        reasoning_effort="none",
        max_output_tokens=None,
        temperature=0.0,
        send_image=False,
    )
    return _extract_valid_action(resp_retry)

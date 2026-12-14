"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

MODEL_LITE = "gemini-2.5-flash-lite"
MODEL_FORM = "gemini-3.1-flash-lite"
MODEL_BALANCED = "gemini-3.5-flash-lite"
MODEL_STRONG = "gemini-3.8-flash"

_CASHIER_HINTS = (
    "máy thu ngân",
    "đặt cọc",
    "thanh toán cọc",
    "khay ví",
    "sổ giao dịch",
    "biên lai",
    "mã otp",
    "xác thực thiết bị",
    "tài khoản nhận cọc",
    "mức cọc",
)
_LOBBY_HINTS = (
    "tiền sảnh",
    "kiểm thẻ",
    "phiếu hẹn",
    "đăng nhập",
    "mật khẩu",
    "mã thành viên",
    "xác thực vào kho",
)
_CATALOG_HINTS = (
    "mục lục",
    "giá trưng bày",
    "kệ ấn bản",
    "khóa đồng",
    "khoá đồng",
    "ngăn thẻ",
    "đèn bàn",
    "tờ dặn",
    "ấn bản vị trí",
)
_CHAMBER_HINTS = (
    "trạm điều khiển",
    "tủ kính khí áp",
    "quy chế bảo quản",
    "bao gói",
    "ngăn tủ",
    "hồ sơ ấn bản",
)


def _combined_text(refs: list[RefItem], text: str, alerts: list[str]) -> str:
    parts = [text.lower()]
    for a in alerts:
        parts.append(str(a).lower())
    for r in refs:
        parts.append(str(r.get("name") or "").lower())
        parts.append(str(r.get("region") or "").lower())
    return " ".join(parts)


def _detect_context_id(
    refs: list[RefItem],
    blob: str,
    *,
    has_otp_input: bool,
    has_password_input: bool,
    img_count: int,
) -> str | None:
    """Nhận diện khối `context_id` trong `SKILL.md` thuần theo tín hiệu WAI-ARIA & nội dung trang (không dùng `screen_index`)."""
    if has_otp_input or any(k in blob for k in _CASHIER_HINTS):
        return "thu_ngan"
    if has_password_input or any(k in blob for k in _LOBBY_HINTS):
        return "tien_sanh"
    if any(k in blob for k in _CHAMBER_HINTS):
        return "khi_ap"
    if img_count >= 4 or any(k in blob for k in _CATALOG_HINTS):
        return "muc_luc"
    return None


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini hợp lệ, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index
    """
    refs: list[RefItem] = list(snapshot.get("refs") or [])
    text = str(snapshot.get("text") or "")
    alerts = [str(a) for a in (snapshot.get("alerts") or [])]

    img_refs = [r for r in refs if r.get("role") == "img"]
    combobox_refs = [r for r in refs if r.get("role") == "combobox"]
    textbox_refs = [r for r in refs if r.get("role") == "textbox"]

    has_alert = bool(alerts)
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    has_password_input = any(r.get("input_type") == "password" for r in refs)

    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    submit_count = int(ctx.get("submit_count") or 0)

    blob = _combined_text(refs, text, alerts)
    context_id = _detect_context_id(
        refs,
        blob,
        has_otp_input=has_otp_input,
        has_password_input=has_password_input,
        img_count=len(img_refs),
    )

    # 1. Kệ sách nhiều ảnh -> bật công cụ thị giác `gemini-decision-1` (dùng 3.1-flash-lite để tuân thủ đúng thứ tự đọc Tờ dặn -> Ngăn thẻ -> Kệ ảnh)
    if len(img_refs) >= 4:
        return {
            "model": MODEL_FORM,
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": 0.0,
            "send_image": True,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đọc đủ manh mối và đối chiếu kệ 6 ấn bản bằng công cụ thị giác",
            "reason": f"phát hiện {len(img_refs)} phần tử role=img -> bật gemini-decision-1 kèm {MODEL_FORM}",
        }

    # 2. Lỗi lặp lại nhiều lần hoặc model nhẹ yêu cầu nâng bậc -> nâng lên gemini-3.8-flash
    if failures >= 3:
        return {
            "model": MODEL_STRONG,
            "reasoning_effort": "medium",
            "max_output_tokens": None,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": None,
            "subgoal": "gỡ kẹt sau nhiều lần thất bại liên tiếp",
            "reason": f"consecutive_failures={failures} -> nâng lên {MODEL_STRONG} kèm toàn bộ SKILL.md",
        }

    if failures >= 2 or upgrade_requested:
        return {
            "model": MODEL_STRONG,
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "xử lý bước khó hoặc cảnh báo lặp",
            "reason": f"escalate (failures={failures}, upgrade={upgrade_requested}) -> {MODEL_STRONG}",
        }

    # 3. Bước rủi ro cao: Thu ngân, cảnh báo lỗi, ô invalid, sau submit, hoặc bước OTP
    if has_otp_input or has_alert or has_invalid or submit_count >= 1 or context_id == "thu_ngan":
        return {
            "model": MODEL_BALANCED,
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id or "thu_ngan",
            "subgoal": "xử lý giao dịch, đối soát sổ hoặc bàn giao OTP an toàn",
            "reason": f"bước nhạy cảm (context={context_id}, alert={has_alert}, otp={has_otp_input}) -> {MODEL_BALANCED}",
        }

    # 4. Bước suy luận nhiều lựa chọn / biểu mẫu: Buồng khí áp hoặc biểu mẫu nhập liệu
    if context_id == "khi_ap" or len(combobox_refs) >= 2 or bool(textbox_refs):
        return {
            "model": MODEL_FORM,
            "reasoning_effort": "low",
            "max_output_tokens": None,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế hoặc điền biểu mẫu chính xác",
            "reason": f"biểu mẫu/quy chế (context={context_id}, combobox={len(combobox_refs)}) -> {MODEL_FORM}",
        }

    # 5. Mặc định: thao tác đọc nhãn / điều hướng đơn giản bằng model rẻ nhất
    return {
        "model": MODEL_LITE,
        "reasoning_effort": "none",
        "max_output_tokens": None,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "quan sát nhãn và điều hướng cơ bản",
        "reason": f"bước đơn giản (context={context_id}) -> {MODEL_LITE}",
    }

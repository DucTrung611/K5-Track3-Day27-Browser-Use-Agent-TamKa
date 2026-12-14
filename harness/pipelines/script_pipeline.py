"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping

REQUIRED_SELECTORS: tuple[str, ...] = (
    "#member-id",
    "#member-password",
    "#booking-ref",
    "#btn-checkin-submit",
)


def _selector_ready(page: Any, selector: str) -> bool:
    """Kiểm tra selector tồn tại duy nhất và đang hiển thị trước khi thao tác."""
    loc = page.locator(selector)
    if loc.count() != 1:
        return False
    try:
        return bool(loc.is_visible())
    except Exception:  # noqa: BLE001
        return False


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM
    """
    try:
        kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
            kiosk_btn.click(timeout=2000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "passed": False,
            "error_code": "KIOSK_OPEN_ERROR",
            "fallback_to_agent": True,
            "detail": f"Không mở được trạm kiểm thẻ ({str(exc).splitlines()[0][:120]}) -> chuyển sang Agent.",
        }

    missing = [sel for sel in REQUIRED_SELECTORS if not _selector_ready(page, sel)]
    if missing:
        return {
            "ok": False,
            "passed": False,
            "error_code": "NOT_FOUND",
            "fallback_to_agent": True,
            "detail": f"Giao diện Tiền Sảnh biến đổi (thiếu/ẩn {missing}) -> chuyển sang vòng lặp Agent.",
        }

    for key in ("member_id", "password", "booking_code"):
        if not credentials.get(key):
            return {
                "ok": False,
                "passed": False,
                "error_code": "MISSING_CREDENTIAL",
                "fallback_to_agent": True,
                "detail": f"Thiếu trường xác thực '{key}' -> chuyển sang vòng lặp Agent.",
            }

    try:
        page.fill("#member-id", str(credentials["member_id"]), timeout=2000)
        page.fill("#member-password", str(credentials["password"]), timeout=2000)
        page.fill("#booking-ref", str(credentials["booking_code"]), timeout=2000)
        page.click("#btn-checkin-submit", timeout=2000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "passed": False,
            "error_code": "EXEC_ERROR",
            "fallback_to_agent": True,
            "detail": f"Lỗi khi gửi biểu mẫu Tiền Sảnh ({str(exc).splitlines()[0][:120]}) -> chuyển sang Agent.",
        }

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": False,
        "detail": "Đã hoàn tất biểu mẫu Tiền Sảnh bằng kịch bản tĩnh $0.",
    }

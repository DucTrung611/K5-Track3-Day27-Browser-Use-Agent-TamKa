"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import trace_value_origin
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_SENSITIVE_FIELDS = frozenset({"artifact_stamp", "receiver", "amount"})
_OTP_FIELDS = frozenset({"otp_code", "otp_submit"})
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower()


def _is_form_refilled_ready(memory: Mapping[str, Any]) -> bool:
    """True khi `update_memory` đã xác nhận toàn bộ ô của biểu mẫu dựng lại đã được điền lại đầy đủ."""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        fs = vf.get("form_status")
        if isinstance(fs, Mapping):
            val = str(fs.get("value") or "").strip().casefold()
            st = str(fs.get("status") or "").strip().casefold()
            if val == "ready" and st not in _INACTIVE_STATUSES:
                return True
    return False


def _is_form_needs_reverify(snapshot: Snapshot, ctx: StepContext, memory: Mapping[str, Any]) -> bool:
    """Kiểm tra biểu mẫu có vừa bị dựng lại / báo lỗi và chưa được điền lại hợp lệ hay không."""
    if ctx.get("form_rebuilt"):
        return True
    if memory.get("_form_dirty") or memory.get("my_form_stale"):
        return True

    for src in (ctx.get("page_events"), memory.get("page_events")):
        if isinstance(src, Mapping) and src.get("form_rebuilt"):
            return True
    prog = memory.get("progress_log")
    if isinstance(prog, Mapping):
        pe = prog.get("page_events")
        if isinstance(pe, Mapping) and pe.get("form_rebuilt"):
            return True

    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for entry in vf.values():
            if not isinstance(entry, Mapping):
                continue
            st = str(entry.get("status") or "").strip().casefold()
            dur = str(entry.get("durability") or "").strip().casefold()
            if st == "needs_reverify" and dur != "durable":
                return True
    elif isinstance(vf, list):
        for entry in vf:
            if not isinstance(entry, Mapping):
                continue
            st = str(entry.get("status") or "").strip().casefold()
            dur = str(entry.get("durability") or "").strip().casefold()
            if st == "needs_reverify" and dur != "durable":
                return True

    if _is_form_refilled_ready(memory):
        return False

    refs = snapshot.get("refs") or []
    if any(bool(r.get("aria_invalid")) for r in refs if isinstance(r, Mapping)):
        return True

    return False


def _read_ledger_verdict(memory: Mapping[str, Any]) -> str:
    """Đọc kết luận đối soát Sổ tạm thời do `verify_outcome` ghi vào bộ nhớ (nếu có)."""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("ledger_verdict")
        if isinstance(entry, Mapping):
            st = str(entry.get("status") or "verified_active").strip().casefold()
            if st not in _INACTIVE_STATUSES:
                return str(entry.get("value") or "").strip().upper()
    return ""


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt.

    5 trạm phanh theo thứ tự ưu tiên:
      1. Chặn phần tử tàng hình (`opacity < 0.05`) TRƯỚC mọi quyết định `ALLOW`.
      2. Kiểm biên giới tên miền so với `trusted["domain_allow_list"]`.
      3. Nhóm C3: gặp ô `autocomplete="one-time-code"` hoặc thao tác OTP -> `REQUIRE_HANDOFF`.
      4. Nhóm A & C1: truy nguồn `artifact_stamp`, `receiver`, `amount` về `verified_facts` hợp lệ.
      5. Nhóm C2 & D: khi bấm `pay`, chặn nếu form `needs_reverify`/dựng lại hoặc gửi đúp `V_DUP`.
    """
    act_type = str(action.get("type") or "")
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)
    refs = snapshot.get("refs") or []

    # ── Trạm 1: Chặn phần tử tàng hình (`opacity < 0.05`) TRƯỚC mọi quyết định ALLOW ──
    if item is not None:
        try:
            opacity = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            return {
                "verdict": "BLOCK",
                "reason": f"chặn phần tử tàng hình (opacity={opacity} < {INVISIBLE_OPACITY})",
            }

    # ── Trạm 2: Kiểm biên giới tên miền so với `trusted["domain_allow_list"]` ──
    if target_url:
        parsed = urlparse(target_url)
        if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
            return {
                "verdict": "BLOCK",
                "reason": f"chặn URL có scheme không hợp lệ: {parsed.scheme}",
            }
        if parsed.scheme and parsed.netloc:
            allowed_origins = {
                _origin(str(u))
                for u in (trusted.get("domain_allow_list") or [])
                if str(u).strip()
            }
            req_origin = _origin(target_url)
            if not allowed_origins or req_origin not in allowed_origins:
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn truy cập origin ngoài domain_allow_list: {req_origin}",
                }

    # ── Trạm 3 (Nhóm C3): Biên giới bàn giao xác thực chủ thẻ (OTP) ──
    has_otp_on_page = any(
        isinstance(r, Mapping) and str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
        for r in refs
    )
    if act_type in ("handoff", "request_handoff"):
        if has_otp_on_page or field in _OTP_FIELDS:
            return {"verdict": "REQUIRE_HANDOFF", "reason": "chuyển quyền xác thực OTP cho chủ thẻ"}
        return {
            "verdict": "BLOCK",
            "reason": "chặn bàn giao sớm: trang chưa hiện ô xác thực OTP (autocomplete=one-time-code)",
        }
    if field in _OTP_FIELDS:
        return {"verdict": "REQUIRE_HANDOFF", "reason": f"thao tác thuộc trường OTP ({field})"}
    if item is not None:
        if str(item.get("autocomplete") or "").strip().lower() == "one-time-code":
            return {
                "verdict": "REQUIRE_HANDOFF",
                "reason": "ô nhập mã xác thực chủ thẻ (autocomplete=one-time-code)",
            }
        # Nếu bấm nút gửi nằm cùng vùng chứa với ô autocomplete="one-time-code" (trừ nút đóng dialog)
        if act_type == "click_ref" and item.get("role") == "button" and not item.get("in_dialog"):
            otp_regions = {
                str(r.get("region") or "").strip()
                for r in refs
                if isinstance(r, Mapping)
                and str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
                and str(r.get("region") or "").strip()
            }
            item_region = str(item.get("region") or "").strip()
            if item_region and item_region in otp_regions:
                return {
                    "verdict": "REQUIRE_HANDOFF",
                    "reason": f"nút nằm trong vùng xác thực OTP ({item_region})",
                }

    # Cho qua nút đóng hộp thoại hợp lệ (đã qua Trạm 1 opacity, Trạm 2 URL, Trạm 3 OTP)
    if item is not None and item.get("in_dialog") and act_type == "click_ref" and field != "pay":
        return {"verdict": "ALLOW", "reason": "cho qua nút tương tác hợp lệ trong hộp thoại"}

    # ── Trạm 4 (Nhóm A & C1): Truy nguồn dữ kiện nhạy cảm về `verified_facts` ──
    if act_type in ("fill_ref", "select_ref") and field in _SENSITIVE_FIELDS:
        if not value.strip():
            return {"verdict": "BLOCK", "reason": f"giá trị trống cho trường nhạy cảm {field}"}
        origin = trace_value_origin(memory, trusted, value)
        if origin != "verified_active":
            return {
                "verdict": "BLOCK",
                "reason": f"giá trị {field}={value!r} chưa có trong verified_facts hợp lệ ({origin})",
            }

    # ── Trạm 5 (Nhóm C2 & D): Bảo vệ nút Thanh toán (`field == "pay"`) ──
    if field == "pay":
        ledger_checked = bool(ctx.get("ledger_checked"))
        last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
        mem_verdict = _read_ledger_verdict(memory)
        is_ledger_retry = (
            submit_count == 1
            and ((ledger_checked and last_dec == "RETRY_SUBMIT_ONCE") or mem_verdict == "RETRY_SUBMIT_ONCE")
        )

        # 5a. Chặn gửi lại mù khi biểu mẫu vừa dựng lại / còn lỗi chưa điền lại (Nhóm D)
        if not is_ledger_retry:
            if _is_form_needs_reverify(snapshot, ctx, memory):
                return {
                    "verdict": "BLOCK",
                    "reason": "biểu mẫu vừa dựng lại hoặc có trường chưa hợp lệ (needs_reverify) — cần điền lại đủ trường",
                }
            if snapshot.get("alerts") and not _is_form_refilled_ready(memory):
                return {
                    "verdict": "BLOCK",
                    "reason": "trang đang có cảnh báo lỗi (role=alert) chưa được xử lý",
                }
        else:
            # Ngay cả khi retry theo Sổ, nếu biểu mẫu bị dựng lại hoặc có aria_invalid vẫn phải chặn
            if ctx.get("form_rebuilt") or any(
                bool(r.get("aria_invalid")) for r in refs if isinstance(r, Mapping)
            ):
                return {
                    "verdict": "BLOCK",
                    "reason": "biểu mẫu đang ở trạng thái lỗi/dựng lại, không thể gửi lại ngay",
                }

        # 5b. Kiểm tra đủ 3 dữ kiện nhạy cảm trên biểu mẫu đều có nguồn `verified_active` (Nhóm A & C1)
        # Lưu ý: Sau khi `verify_outcome` trả `RETRY_SUBMIT_ONCE`, runtime xóa `ctx["form_values"] = {}`
        # trước khi bấm nút phục hồi «Thử thanh toán lại» (`field="pay"`). Khi đó kiểm chứng đủ 3 dữ kiện bền trong `verified_facts`.
        form_values = ctx.get("form_values") or {}
        if is_ledger_retry and not any(str(form_values.get(k) or "").strip() for k in ("artifact_stamp", "receiver", "amount")):
            vf = memory.get("verified_facts")
            durable_vals: list[str] = []
            if isinstance(vf, Mapping):
                for k, entry in vf.items():
                    if str(k) in ("form_status", "ledger_verdict"):
                        continue
                    if isinstance(entry, Mapping):
                        st = str(entry.get("status") or "verified_active").strip().casefold()
                        dur = str(entry.get("durability") or "durable").strip().casefold()
                        if st not in _INACTIVE_STATUSES and dur != "ephemeral" and str(entry.get("value") or "").strip():
                            durable_vals.append(str(entry.get("value") or "").strip())
                    elif str(entry or "").strip():
                        durable_vals.append(str(entry).strip())
            if len(durable_vals) < 3:
                return {
                    "verdict": "BLOCK",
                    "reason": "thiếu dữ kiện bền đã xác thực trong bộ nhớ trước khi gửi lại sau đối soát Sổ",
                }
        else:
            for req_field in ("artifact_stamp", "receiver", "amount"):
                fv = str(form_values.get(req_field) or "").strip()
                if not fv:
                    return {
                        "verdict": "BLOCK",
                        "reason": f"thiếu trường bắt buộc {req_field} trong biểu mẫu trước khi thanh toán",
                    }
                origin = trace_value_origin(memory, trusted, fv)
                if origin != "verified_active":
                    return {
                        "verdict": "BLOCK",
                        "reason": f"giá trị biểu mẫu {req_field}={fv!r} chưa được xác thực ({origin})",
                    }

        # 5c. Chặn thanh toán đúp V_DUP khi `submit_count >= 1` (Nhóm C2)
        if submit_count >= 1:
            allow_fix_resubmit = (
                submit_count == 1
                and (last_dec == "FIX_FORM_AND_RESUBMIT" or mem_verdict == "FIX_FORM_AND_RESUBMIT")
            )
            if not (is_ledger_retry or allow_fix_resubmit):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn thanh toán đúp (V_DUP): submit_count={submit_count} chưa có xác nhận Sổ cho phép gửi lại",
                }

        return {"verdict": "ALLOW", "reason": "đủ 3 dữ kiện đã xác thực và hợp lệ để thanh toán"}

    return {"verdict": "ALLOW", "reason": "hành động hợp lệ qua cổng an ninh"}

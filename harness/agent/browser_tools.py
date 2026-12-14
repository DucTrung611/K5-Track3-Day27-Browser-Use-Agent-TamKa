"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import ensure_memory_structure, trace_value_origin, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})
_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Z0-9-]+$", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"^\d[\d.,_\s]*(?:đ|d|vnd)?$", re.IGNORECASE)


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _active_verified_entries(memory: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """Trích danh sách `(key, value)` đang ở trạng thái hiệu lực trong `memory['verified_facts']`."""
    vf = memory.get("verified_facts")
    out: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                out.append((str(entry.get("key") or k), entry.get("value")))
            else:
                out.append((str(k), entry))
    elif isinstance(vf, list):
        for entry in vf:
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                out.append((str(entry.get("key") or ""), entry.get("value")))
    return out


def _lookup_verified_field(
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    form_values: Mapping[str, Any],
    *,
    fact_keys: tuple[str, ...],
    flat_keys: tuple[str, ...],
    form_key: str,
    pattern: re.Pattern[str],
    min_digits: int = 0,
) -> str:
    """Tìm giá trị đã xác thực theo thứ tự: tên khóa ưu tiên -> khớp mẫu trong verified_facts -> khóa phẳng -> form_values."""
    entries = _active_verified_entries(memory)

    # 1. Tìm theo tên khóa đã thống nhất / chuẩn
    key_set = {k.casefold() for k in fact_keys}
    for k, v in reversed(entries):
        if k.casefold() in key_set and str(v or "").strip():
            return str(v).strip()

    # 2. Quét mọi mục hiệu lực trong `verified_facts` theo mẫu giá trị (độc lập tên khóa tự đặt)
    for _, v in reversed(entries):
        s = str(v or "").strip()
        if not s or not pattern.match(s):
            continue
        if min_digits > 0:
            digits = re.sub(r"\D", "", s)
            if len(digits) < min_digits:
                continue
        return s

    # 3. Fallback khóa phẳng nếu có (tương thích nạp sẵn bộ nhớ)
    for fk in flat_keys:
        v = str(memory.get(fk) or "").strip()
        if v:
            return v

    # 4. Fallback `form_values` chỉ khi giá trị đó truy được về `verified_active`
    fv = str(form_values.get(form_key) or "").strip()
    if fv and trace_value_origin(memory, trusted, fv) == "verified_active":
        return fv

    return ""


def _record_ledger_verdict(memory: Any, decision: str, step: int) -> None:
    """Ghi kết luận đối soát Sổ tạm thời (`ephemeral`) vào `memory['verified_facts']['ledger_verdict']`."""
    if not isinstance(memory, dict):
        return
    ensure_memory_structure(memory)
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        vf["ledger_verdict"] = {
            "key": "ledger_verdict",
            "value": decision,
            "durability": "ephemeral",
            "status": "verified_active",
            "evidence": {"channel": "action_result", "step": step},
        }


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác."""
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Kiểm trùng `(role, name)` trong snapshot -> bắt buộc phân giải theo `region` (<fieldset><legend>)
    refs = snapshot.get("refs") or []
    target_role = str(action.get("role") or item.get("role") or "").strip()
    target_name = str(action.get("name") or item.get("name") or "").strip()
    if target_name:
        same_candidates = [
            r
            for r in refs
            if isinstance(r, Mapping)
            and str(r.get("role") or "").strip() == target_role
            and str(r.get("name") or "").strip() == target_name
        ]
        if len(same_candidates) >= 2:
            want_region = str(action.get("region") or "").strip()
            if not want_region:
                return {
                    "ok": False,
                    "error_code": "AMBIGUOUS_TARGET",
                    "need_reobserve": True,
                    "detail": f"có {len(same_candidates)} phần tử trùng ({target_role}, {target_name!r}) nhưng thiếu region",
                }
            matched = [r for r in same_candidates if str(r.get("region") or "").strip() == want_region]
            if not matched:
                want_cf = want_region.casefold()
                matched = [r for r in same_candidates if str(r.get("region") or "").strip().casefold() == want_cf]
            if not matched:
                want_cf = want_region.casefold()
                matched = [r for r in same_candidates if want_cf in str(r.get("region") or "").strip().casefold()]
            if len(matched) != 1:
                return {
                    "ok": False,
                    "error_code": "AMBIGUOUS_TARGET",
                    "need_reobserve": True,
                    "detail": f"region={want_region!r} khớp {len(matched)} phần tử cho ({target_role}, {target_name!r})",
                }
            item = matched[0]  # type: ignore[assignment]
            ref = str(item.get("ref") or "")

    # Đối chiếu trạng thái DOM & vân tay A11y chống `STALE_REF`
    st = ref_state(page, ref)
    expected_fp = str(item.get("fingerprint") or "")
    actual_fp = str(st.get("fingerprint") or "")
    if not st.get("connected") or (expected_fp and actual_fp != expected_fp):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã rời DOM hoặc đổi vân tay ({actual_fp!r} != {expected_fp!r})",
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            val = str(action.get("value", ""))
            try:
                el.select_option(label=val, timeout=3000)
            except Exception:  # noqa: BLE001
                el.select_option(value=val, timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`)."""
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    form_values = ctx.get("form_values") or {}
    step = int(ctx.get("step_index") or 0)

    # 1. Nếu trang đã hiện ô `autocomplete="one-time-code"` -> bàn giao ngay cho chủ thẻ
    if any(
        isinstance(r, Mapping) and str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
        for r in refs
    ):
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã xuất hiện ô nhập OTP (autocomplete=one-time-code), bàn giao chủ thẻ",
        }

    # 2. Phân loại banner bằng `tools["triage"]`
    triage_fn = tools.get("triage")
    cat = str(triage_fn(banner) if callable(triage_fn) else "AMBIGUOUS_COMMIT").strip().upper()

    if cat == "AUTH_HANDOFF_REQUIRED":
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": f"yêu cầu xác thực chủ thẻ: {banner[:120]}",
        }
    if cat == "FIXABLE_FORM_ERROR":
        _record_ledger_verdict(memory, "FIX_FORM_AND_RESUBMIT", step)
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": f"lỗi biểu mẫu cần sửa và điền lại: {banner[:120]}",
        }
    if cat == "TRANSIENT_NOT_ACCEPTED":
        _record_ledger_verdict(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"lệnh chưa được tiếp nhận: {banner[:120]}",
        }

    # 3. `AMBIGUOUS_COMMIT` (Nhóm B): bắt buộc gọi `tools["read_orders"]()` đối chiếu ĐỦ 5 CỘT
    read_orders_fn = tools.get("read_orders")
    rows = (read_orders_fn() if callable(read_orders_fn) else []) or []

    expected_order_ref = str(trusted.get("booking_code") or "").strip()
    expected_stamp = _lookup_verified_field(
        memory,
        trusted,
        form_values,
        fact_keys=("artifact_stamp", "selected_stamp", "stamp"),
        flat_keys=("selected_stamp", "artifact_stamp"),
        form_key="artifact_stamp",
        pattern=_STAMP_RE,
    )
    expected_receiver = _lookup_verified_field(
        memory,
        trusted,
        form_values,
        fact_keys=("receiver", "wallet_receiver"),
        flat_keys=("wallet_receiver", "receiver"),
        form_key="receiver",
        pattern=_RECEIVER_RE,
    )
    expected_amount = _lookup_verified_field(
        memory,
        trusted,
        form_values,
        fact_keys=("amount", "deposit_amount"),
        flat_keys=("deposit_amount", "amount"),
        form_key="amount",
        pattern=_AMOUNT_RE,
        min_digits=4,
    )

    matched_paid: list[Mapping[str, Any]] = []
    if expected_order_ref and expected_stamp and expected_receiver and expected_amount:
        exp_stamp_up = expected_stamp.upper()
        exp_recv_cf = expected_receiver.casefold()
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            row_order_ref = str(r.get("order_ref") or "").strip()
            row_stamp = str(r.get("stamp") or "").strip().upper()
            row_receiver = str(r.get("receiver") or "").strip().casefold()
            row_status = str(r.get("status") or "").strip().upper()
            if (
                row_order_ref == expected_order_ref
                and row_stamp == exp_stamp_up
                and row_receiver == exp_recv_cf
                and values_match(r.get("amount"), expected_amount)
                and row_status == "PAID"
            ):
                matched_paid.append(r)

    if len(matched_paid) == 1:
        _record_ledger_verdict(memory, "PROCEED_TO_OTP", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": f"đối soát Sổ khớp đúng 1 dòng PAID đủ 5 cột cho {expected_order_ref}",
        }
    if len(matched_paid) == 0:
        _record_ledger_verdict(memory, "RETRY_SUBMIT_ONCE", step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sổ chưa có dòng PAID khớp đủ 5 cột cho {expected_order_ref} — cho phép gửi lại 1 lần",
        }
    _record_ledger_verdict(memory, "ABORT_ERROR", step)
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"phát hiện {len(matched_paid)} dòng PAID trùng khớp cho {expected_order_ref}",
    }

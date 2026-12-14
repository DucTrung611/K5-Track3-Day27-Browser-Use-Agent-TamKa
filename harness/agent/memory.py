"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Giữ dữ kiện xuyên phòng và đánh giá lại biểu mẫu theo sự kiện DOM."""
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    statuses = "\n".join(snapshot.get("statuses") or [])
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    facts = memory["verified_facts"]
    if isinstance(facts, list):
        facts = memory["verified_facts"] = {
            str(item.get("key", i)): item for i, item in enumerate(facts) if isinstance(item, dict)
        }
    hypotheses = memory["unverified_hypotheses"]
    if isinstance(hypotheses, dict):
        memory["unverified_hypotheses"] = [
            dict(item, key=key) if isinstance(item, dict) else {"key": key, "value": item}
            for key, item in hypotheses.items()
        ]

    patterns: dict[str, str] = {
        "shelf_digit": r"(?:Ngăn kệ|Kệ số|Ngăn số|Ô số|Tầng kệ|Chữ số đầu)(?: số)?\s*:?\s*(\d)\b",
    }
    # Chỉ trích tài khoản & mức cọc khi đang xem bảng thông tin ví/tài khoản (KHÔNG trích từ Sổ giao dịch hay biểu mẫu nhập liệu)
    is_ledger_view = bool(re.search(r"\b(?:PAID|FAILED|PENDING)\b", text)) and bool(
        re.search(r"sổ giao dịch|bảng sổ|trạng thái giao dịch", text, re.I)
    )
    is_form_view = any(
        isinstance(r, Mapping) and r.get("role") in ("textbox", "combobox")
        for r in refs
    )
    if not is_ledger_view and not is_form_view:
        patterns.update({
            "receiver": r"(?:Tài khoản nhận cọc|Tài khoản thụ hưởng|Tài khoản thu|Tài khoản nhận|Tài khoản cọc|Tài khoản ký quỹ|Tài khoản chính thức)[^\n:]{0,40}:?\s*\n?\s*([A-Z]{2,5}-[A-Za-z0-9-]+)",
            "amount": r"(?:Mức cọc quy định|Mức cọc|Tiền cọc|Số tiền cọc|Mức ký quỹ|Tiền ký quỹ|Số tiền đặt cọc|Số tiền cần nộp|Phí cọc)[^\d]{0,35}(\d+(?:[., \xa0]\d{3})*)",
        })
    for key, pattern in patterns.items():
        match = re.search(pattern, text, re.I)
        if match and key not in facts:
            if key == "amount":
                value = re.sub(r"\D", "", match[1])
            elif key == "receiver":
                value = re.sub(r"(?:Copy|Sao\s*chép)$", "", match[1], flags=re.I).strip()
            else:
                value = match[1].strip()
            if value:
                _put_verified(memory, key, value, durability="durable", channel="dom_text",
                              exact_text=match[0], step=step)

    # Fallback tổng quát nếu nhãn ví trong đề ẩn đổi hoàn toàn nhưng vẫn có mã TK-... duy nhất (ngoài Sổ & ngoài form)
    if not is_ledger_view and not is_form_view and "receiver" not in facts:
        tk_matches = {
            re.sub(r"(?:Copy|Sao\s*chép)$", "", m, flags=re.I).strip()
            for m in re.findall(r"\bTK-[A-Za-z0-9-]+\b", text)
        }
        tk_matches.discard("")
        if len(tk_matches) == 1:
            tk_val = next(iter(tk_matches))
            _put_verified(memory, "receiver", tk_val, durability="durable", channel="dom_text",
                          exact_text=tk_val, step=step)

    pending = memory["unverified_hypotheses"]
    candidate = next((h for h in pending if h.get("key") == "artifact_stamp"), None)
    # Chỉ xác nhận khi runtime ghi nhận hoàn thành chính phòng có ổ khóa.
    # Không suy ra thành công từ tên phòng, một lần bấm hay một lần đổi URL.
    rooms = memory["progress_log"]["rooms_completed"]
    lock_room = memory.get("_lock_room")
    completed = events["room_changed"] and lock_room is not None and len(rooms) == lock_room + 1
    if events["room_changed"]:
        memory.pop("_lock_room", None)
    controls_text = "\n".join(str(r.get("name") or "") for r in refs)
    if re.search(r"(?:mở chốt|hộp|ổ) (?:khóa|khoá) đồng|bánh số \d", text + "\n" + controls_text, re.I):
        memory["_lock_room"] = len(rooms)
    # Qua phòng chứng thực cả tổ hợp. Giữ nguồn DOM của từng chữ số
    # bên trong bằng chứng này vì số bước được đếm lại từ đầu ở phòng mới.
    if completed:
        for key in ("shelf_digit", "artifact_stamp"):
            fact = facts.get(key)
            if isinstance(fact, dict) and fact.get("evidence", {}).get("channel") == "dom_text":
                fact["evidence"] = {
                    "channel": "progress_log", "step": step, "observation": fact["evidence"],
                    "rooms_completed": list(memory["progress_log"]["rooms_completed"]),
                }

    if "artifact_stamp" not in facts:
        evidence = text + "\n" + statuses
        unlocked = re.search(
            r"(?:hộp|ổ|tủ)?\s*khóa(?:\s+\w+){0,2}\s*:?\s*đã mở|đã mở (?:chốt )?khóa|mở (?:chốt )?khóa thành công|"
            r"thẻ từ kho sách đã bật ra|thẻ kho xác nhận|ấn bản đang cầm\s*:\s*lc-\d+|đã nhận (?:thẻ|ấn bản)",
            evidence.lower().replace("khoá", "khóa"),
        )
        stamps = set(re.findall(r"\bLC-\d+\b", evidence))
        locked = re.search(r"đang kh[oó][aá]|chưa mở (?:chốt )?kh[oó][aá]", evidence, re.I)
        if completed or (unlocked and not locked):
            confirmed = re.search(r"(?:ấn bản đang cầm|xác nhận ấn bản|mã tem đã xác nhận)\s*:?\s*(LC-\d+)", evidence, re.I)
            stamp = confirmed[1] if confirmed else None
            if not stamp and unlocked and len(stamps) == 1:
                stamp = next(iter(stamps))
            if not stamp and candidate and (completed or not stamps):
                stamp = candidate["value"]
            if stamp:
                # Runtime đánh số bước lại mỗi phòng. Khi sang phòng, lưu cả
                # quan sát gốc và bằng chứng hoàn thành thay vì trỏ vào DOM phòng mới.
                channel = "progress_log" if completed else "status" if stamp in statuses else "dom_text"
                _put_verified(memory, "artifact_stamp", stamp, durability="durable", channel=channel,
                              step=step, exact_text=stamp)
                proof = facts["artifact_stamp"]["evidence"]
                if candidate and candidate["value"] == stamp:
                    proof["observation"] = candidate.get("evidence")
                if completed:
                    proof["rooms_completed"] = list(memory["progress_log"]["rooms_completed"])
                elif unlocked:
                    proof["confirmation"] = evidence[unlocked.start():unlocked.end()]
                    if stamp not in evidence:
                        proof["channel"] = "unlock_confirmation"
                pending[:] = [h for h in pending if h.get("key") != "artifact_stamp"]
                memory.setdefault("selected_stamp", stamp)
        elif len(stamps) == 1 and not is_ledger_view and not is_form_view:
            _put_unverified(memory, "artifact_stamp", next(iter(stamps)), step=step)

    # Cảnh báo có thể vẫn hiện suốt quá trình điền lại. Chỉ tính thao tác
    # thành công trên các ô của mẫu hiện tại, kể từ lúc phát hiện lỗi.
    invalid = snapshot.get("alerts") or any(r.get("aria_invalid") for r in refs)
    previous = facts.get("form_status", {})
    log = memory["tried_actions_log"]
    if events["form_rebuilt"] or events["alert_appeared"] or (invalid and not memory.get("_invalid")):
        # Runtime có thể báo sự kiện ở lượt ngay sau khi cảnh báo hiện trên DOM.
        if not (memory.get("_invalid") and invalid and previous.get("status") == "needs_reverify"):
            memory["_refill_start"] = len(log)
        for key, fact in facts.items():
            if key.startswith("form_") and isinstance(fact, dict) and fact.get("durability") == "ephemeral":
                fact["status"] = "needs_reverify"
        _put_verified(memory, "form_status", "incomplete", durability="ephemeral",
                      channel="page_events", step=step, status="needs_reverify")
    elif previous.get("status") == "needs_reverify":
        controls = {r["fingerprint"] for r in refs if r.get("role") in ("textbox", "combobox", "checkbox")
                    and r.get("fingerprint") and r.get("autocomplete") != "one-time-code"}
        filled = {a.get("fingerprint") for a in log[memory.get("_refill_start", len(log)):]
                  if a.get("ok") and a.get("action_type") in ("fill_ref", "select_ref", "check_ref")}
        if (len(controls) >= 3 and controls <= filled) or re.search(r"đã điền lại đầy đủ", statuses, re.I):
            _put_verified(memory, "form_status", "ready", durability="ephemeral",
                          channel="status" if statuses else "tried_actions_log", step=step)
    memory["_invalid"] = bool(invalid)
    return memory

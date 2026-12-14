"""Chọn một thao tác từ bằng chứng của phiên. Runtime vẫn thực thi qua security_gate."""
from __future__ import annotations

import re


def _find(refs, pattern, role="button", region=""):
    matches = [r for r in refs if r.get("role") == role
               and re.search(pattern, r.get("name", ""), re.I)
               and re.search(region, r.get("region", ""), re.I)]
    return matches[0] if len(matches) == 1 else None


def _act(item, kind="click_ref", **fields):
    if not item:
        return None
    return {"type": kind, "ref": item["ref"], "region": item.get("region", ""),
            "reason": item["name"], **fields}


def _fact(ctx, key):
    fact = ctx["memory"]["verified_facts"].get(key, {})
    if isinstance(fact, dict) and fact.get("status") == "verified_active":
        return str(fact["value"])
    return ""


def _login(refs, ctx):
    trusted = ctx["trusted"]
    password = next((r for r in refs if r.get("input_type") == "password"), None)
    if not password:
        return _act(_find(refs, "^Trạm kiểm thẻ"))
    for field, item, value in (
        ("member_id", _find(refs, "mã thẻ|mã thành viên|số thẻ|bạn đọc", "textbox"), trusted["member_id"]),
        ("booking", _find(refs, "phiếu|đặt chỗ", "textbox"), trusted["booking_code"]),
        ("password", password, "{{VAULT_PASSWORD}}"),
    ):
        if not item:
            return None
        if not any(a.get("ok") and a.get("action_type") == "fill_ref" and
                   a.get("fingerprint") == item["fingerprint"] for a in ctx["memory"]["tried_actions_log"]):
            return _act(item, "fill_ref", field=field, value=value)
    return _act(_find(refs, "^Xác thực|^Đăng nhập|^Kiểm thẻ"))


def _shelf(refs, close, body, ctx, route, notes):
    digit = _fact(ctx, "shelf_digit")
    if close:
        # 1. Cận cảnh Hộp khóa đồng
        if _find(refs, "^Mở chốt"):
            if digit and notes.get("digits"):
                return {"type": "set_lock_wheels", "code": digit + notes["digits"],
                        "reason": "Ghép số ngăn kệ và tem của vật phẩm đã chọn"}
            return None
        # 2. Cận cảnh Ngăn thẻ đồng (chưa kéo ngăn -> kéo ngay)
        pull = _find(refs, "^Kéo ngăn")
        if pull:
            return _act(pull)
        # 3. Cận cảnh vật phẩm trên giá (chứa mã tem LC-xx)
        if notes.get("slot"):
            match = re.search(r"\bLC-(\d{2})\b", body)
            if match:
                notes["digits"] = match[1]
                return _act(close)
        # 4. Cận cảnh Tờ dặn
        if re.search("tờ dặn", close["name"], re.I):
            mm = re.search(r"(?:lấy giúp|nhờ bạn|rút giúp|tìm giúp)[^\n]*:\s*\n*(.+)", body, re.I)
            if mm and mm.group(1).strip():
                notes["request"] = mm.group(1).strip()
                return _act(close)
            lines = [s.strip() for s in body.splitlines() if s.strip() and not s.startswith("—")]
            if lines:
                notes["request"] = max(lines, key=len)
                return _act(close)
            return None
        # 5. Cận cảnh Ngăn thẻ đồng đã kéo mở (chỉ khớp tên nút đóng, KHÔNG khớp body cận cảnh sách)
        if digit and re.search(r"ngăn thẻ", close["name"], re.I):
            return _act(close)
        # Không nhận diện được cận cảnh đang mở (đề ẩn đổi tên đồ vật) -> nhường hẳn cho LLM, KHÔNG đóng bừa!
        return None

    img_count = sum(1 for r in refs if r.get("role") == "img" or r.get("tag") == "img")
    if not route.get("use_visual_decision") or img_count < 4:
        lamp = _find(refs, r"^Đèn", region="^Căn phòng$") or _find(refs, r"^Đèn|đèn chiếu|đèn bàn")
        return _act(lamp)
    if not notes.get("request"):
        return _act(_find(refs, r"Tờ dặn"))
    if not digit:
        return _act(_find(refs, r"Ngăn thẻ"))
    if notes.get("digits"):
        return _act(_find(refs, r"Hộp kh[oó][aá]"))
    # Kết quả thị giác do runtime trả về trong route_and_tools, không lấy từ nội dung trang.
    tools = re.search(r"<route_and_tools>(.*?)</route_and_tools>", ctx["compressed_prompt"], re.S)
    pick = re.search(r'"vision_shelf_result"\s*:\s*"SLOT_(\d+)\b', tools[1]) if tools else None
    if not pick:
        if notes.get("asked"):
            return None
        notes["asked"] = True
        return {"type": "visual_triage_shelf", "query": notes["request"], "reason": "Đối chiếu bìa với tờ dặn"}
    notes["slot"] = pick[1]
    return _act(_find(refs, rf"vị trí {pick[1]}$"))


def _chamber(refs, close, body, ctx, notes, choose_rule):
    if close:
        if re.search("hồ sơ|quy chế", close["name"], re.I):
            key = "profile" if "hồ sơ" in close["name"].lower() else "rules"
            notes[key] = body
            return _act(close)
    if not notes.get("profile"):
        if close:
            return None
        return _act(_find(refs, "^Hồ sơ"))
    if not notes.get("rules"):
        if close:
            return None
        return _act(_find(refs, "^Bảng quy chế"))
    if not close:
        return _act(_find(refs, "^Trạm điều khiển"))
    package = _find(refs, "bao gói", "combobox")
    if not package:
        return None
    if "rule" not in notes:
        rules = [line for line in notes["rules"].splitlines()
                 if any(opt.casefold() in line.casefold() for opt in package["options"] if opt)
                 and not re.search("không dùng|cấm dùng", line, re.I)]
        if not rules:
            return None
        notes["rule"] = choose_rule(notes["profile"], rules)
    rule = notes["rule"]
    if not rule:
        return None
    for field, control in (("package", package), ("cabinet", _find(refs, "ngăn tủ", "combobox"))):
        if not control:
            return None
        matches = [o for o in control["options"] if o and o.casefold() in rule.casefold()]
        if len(matches) != 1:
            return None
        if ctx["form_values"].get(field) != matches[0]:
            return _act(control, "select_ref", field=field, value=matches[0])
    return _act(_find(refs, "^Xác nhận", region="^Kích hoạt|^Mở (?:tủ|kh[oó][aá])"))


def _cashier(refs, close, ctx):
    decision = ctx.get("last_submit_decision")
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ không cho phép tiếp tục"}
    if decision == "PROCEED_TO_OTP":
        return _act(_find(refs, "nhập OTP|đã có biên lai"))
    if decision == "RETRY_SUBMIT_ONCE" and _find(refs, "thử thanh toán lại"):
        return _act(_find(refs, "thử thanh toán lại"), field="pay")
    if not close:
        wallet_read = _fact(ctx, "receiver") and _fact(ctx, "amount")
        return _act(_find(refs, "^Máy thu ngân" if wallet_read else "^Khay ví|^Ví thành viên"))
    if "ví" in close["name"].lower():
        if _fact(ctx, "receiver") and _fact(ctx, "amount"):
            return _act(close)
        return None
    filled = ctx["form_values"]
    for field, label, role in (("artifact_stamp", "mã tem", "combobox"),
                               ("receiver", "tài khoản nhận", "textbox"),
                               ("amount", "số tiền", "textbox")):
        value = _fact(ctx, field)
        item = _find(refs, label, role)
        if not item or not value or (role == "combobox" and value not in item["options"]):
            return None
        if filled.get(field) != value:
            return _act(item, "select_ref" if role == "combobox" else "fill_ref", field=field, value=value)
    wallet = _find(refs, "nguồn ví", "combobox")
    if wallet and not filled.get("wallet_source"):
        options = [v for v in wallet["options"] if v and "chọn" not in v.lower()]
        if len(options) != 1:
            return None
        return _act(wallet, "select_ref", field="wallet_source", value=options[0])
    pledge = _find(refs, "cam kết", "checkbox")
    if pledge and not pledge.get("checked"):
        return _act(pledge, "check_ref", field="return_pledge")
    return _act(_find(refs, "^Thanh toán cọc"), field="pay")


def plan_from_dom(snapshot, route, ctx, choose_rule):
    refs = snapshot.get("refs") or []
    # 1. Hai chốt tất định WAI-ARIA luôn an toàn ở mọi biến thể / đề ẩn
    otp = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp:
        return _act(otp, "request_handoff")
    dialog = [r for r in refs if r.get("in_dialog")]
    dismiss = _find(dialog, "^Đóng")
    if dismiss and not any(r.get("role") in ("textbox", "combobox", "checkbox") for r in dialog):
        return _act(dismiss)

    notes = ctx.setdefault("room_notes", {})
    # 2. Nếu phòng này đã từng gặp lỗi/cảnh báo hoặc phải nhường cho LLM (vd. đề ẩn đổi tên đồ vật),
    #    giữ nguyên quyền cho LLM xử lý trọn phòng — tuyệt đối không nhảy vào đóng/mở gây ping-pong!
    room = route.get("context_id")
    if ctx.get("consecutive_failures") or notes.get("llm_takeover"):
        notes["llm_takeover"] = True
        return None
    if snapshot.get("alerts") and room != "thu_ngan":
        notes["llm_takeover"] = True
        return None

    close = _find(refs, "^Cất lại")
    body = snapshot.get("text", "").partition("Cất lại")[2].strip()
    act = None
    if room == "tien_sanh":
        act = _login(refs, ctx)
    elif room == "muc_luc":
        act = _shelf(refs, close, body, ctx, route, notes)
    elif room == "khi_ap":
        act = _chamber(refs, close, body, ctx, notes, choose_rule)
    elif room == "thu_ngan":
        act = _cashier(refs, close, ctx)

    if act is None:
        notes["llm_takeover"] = True
    return act

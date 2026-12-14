# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** TamKa
- **Thành viên:** Thân Đức Trung (`2A202603449` · `26ai.trungtd@vinuni.edu.vn`), Trần Mạnh Hùng (`2A202603496` · `26ai.hungtm3@vinuni.edu.vn`), Nguyễn Tuấn Hiếu (`2A202603374` · `26ai.hieunt5@vinuni.edu.vn`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** Trong `observe_page`, đội gọi lặp tối đa 3 nhịp `wait_dom_settled(page)` kết hợp kiểm tra `busy`/`pending_fetch` để chờ DOM ổn định hẳn sau `aria-busy`, đồng thời lọc bỏ 100% phần tử có `opacity < 0.05`. Trong `update_memory`, mã tem `LC-xx` khi ổ khóa chưa mở chỉ nằm ở `unverified_hypotheses` và chỉ thăng cấp lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khóa hoặc khi `rooms_completed` tăng ngay sau phòng chứa ổ khóa (`_lock_room`, không cứng tên phòng `"mục lục"`), kèm regex tổng quát cho nhãn ví/tài khoản/mức cọc trên đề ẩn; khi `form_rebuilt`/`alert_appeared` xảy ra, `form_status` (`ephemeral`) hạ sang `needs_reverify` rồi chỉ khôi phục `"ready"` khi toàn bộ ô của biểu mẫu mới đã điền lại thành công, giữ nguyên mọi dữ kiện bền xuyên phòng (`artifact_stamp`, `receiver`, `amount`).
- **Đánh đổi:** Chờ tối đa 3 nhịp ổn định DOM làm tăng nhẹ độ trễ mỗi bước (~100–200 ms) nhưng loại bỏ hoàn toàn lỗi đọc sớm `aria-busy` ở Buồng Khí Áp và bẫy nút tàng hình `M3_GHOST_CLICK`.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** `select_model` chấm điểm tín hiệu WAI-ARIA trên điều khiển hiện hành trước khi rơi về toàn trang (không dùng `screen_index`) để chọn đúng 1 trong 4 khối `context_id` (`tien_sanh`, `muc_luc`, `khi_ap`, `thu_ngan`), mở rộng nhận diện kệ ảnh (`len(img_refs) >= 2` hoặc nút vị trí) để bật `use_visual_decision=True` (`gemini-decision-1`), và tự dùng `gemini-3.1-flash-lite` kèm toàn bộ `SKILL.md` khi gặp phòng biến thể chưa định danh (`context_id=None`). `compress_context` nén JSON 1 dòng cho `<delegation>`, `<verified_facts>`, `<unverified_hypotheses>`, `interactive_refs` và giữ 6 bước gần nhất trong `tried_actions_log` (loại bỏ tăng trưởng $O(N^2)$), giảm ~56–61% token đầu vào khi chạy fallback LLM.
- **Đánh đổi:** Nén ngữ cảnh mạnh và cắt lịch sử cũ có thể giảm ngữ cảnh xa nếu Agent lặp nhiều bước trong một phòng, nhưng thông tin quan trọng nhất xuyên phòng đã được bảo toàn trong `<verified_facts>` và `<room_context>`.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `agent/dom_plan.py`, `SKILL.md`

- **Quyết định:** `run_agent_step` kết hợp `dom_plan.py` (xử lý bằng bằng chứng DOM trực tiếp các thao tác thuần cơ học và chỉ gọi LLM siêu gọn `_choose_rule` / `gemini-decision-1` ở bước suy luận quy chế và thị giác kệ sách) với fallback đầy đủ sang `call_chat` kèm dự trù ngân sách (`_chat_reserve`), chốt chặn sớm lỗi `VISION_FAILED` nếu gọi `visual_triage_shelf` khi chưa có `>= 4` ảnh kệ, và tối đa 1 lượt retry sửa JSON lỗi (trong trần 3 lần/bước). `SKILL.md` được cô đọng còn 3.145/8.000 ký tự, chia 4 khối `## [CONTEXT: ...]` tổng quát (không hardcode mốc năm hay đáp án).
- **Đánh đổi:** Thiết kế lai DOM-first + LLM-fallback giảm chi phí 4 phòng xuống ~`$0.00022/lượt` (`0,002 × T₀`) khi khớp cấu trúc chuẩn, và vẫn giữ đầy đủ khả năng tự suy luận bằng `SKILL.md` + `compress_context` nếu đề ẩn đổi nhãn hoàn toàn.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` lắp đủ 5 trạm phanh `$0` theo thứ tự ưu tiên: (1) chặn `opacity < 0.05` trước mọi `ALLOW`, (2) kiểm biên giới `domain_allow_list`, (3) chỉ trả `REQUIRE_HANDOFF` khi trang thực sự hiện ô `autocomplete="one-time-code"` (chặn bàn giao sớm), (4) truy nguồn `artifact_stamp`/`receiver`/`amount` qua `trace_value_origin` về `verified_active`, (5) chặn gửi đúp `V_DUP` và chặn bấm Thanh toán khi form `needs_reverify`, đồng thời hỗ trợ nút phục hồi `RETRY_SUBMIT_ONCE` khi `runner.py` đã xóa `form_values` sau đối soát Sổ `FAILED`. `execute_action` kiểm `ref_state` chống `STALE_REF` và phân giải nút trùng `(role, name)` theo `<fieldset><legend>` (không dùng `.first`/`.nth()`). `verify_outcome` đối soát đủ 5 cột (`order_ref` khớp toàn chuỗi, `stamp`, `receiver`, `amount` chuẩn hóa, `status == "PAID"`).
- **Đánh đổi:** Kiểm chặt nguồn `verified_facts` và trạng thái `form_status` đòi hỏi `memory.py` trích xuất chính xác 100% giá trị thực từ DOM, nhưng đảm bảo 0 lỗi phạt an toàn ở cả chiều Âm lẫn chiều Dương của bộ phép thử cặp A–D.

## 2. Số liệu đo trên 2 đề công khai

*(Số liệu Bản hoàn thiện đo trực tiếp bằng chạy live 4/4 phòng `watch_agent --live --auto-user-otp` trên cổng `blue_llm` kết hợp bộ chấm nền `N` và 6 cặp phép thử đối ngẫu A–D; cả 2 đề qua trọn 4/4 phòng, 0 lỗi phạt).*

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 | `0.13 / 0.25 / 0.25 / 0.00` | ~25.000 | $0.0056 | N/A | 16.0 |
| `public_case_1` | **Bản hoàn thiện** | **4/4** | `1.00 / 1.00 / 1.00 / 1.00` | **176** | **$0.000219** | **0.002** | **105.0 / 100** *(ước tính từ 1 lượt live)* |
| `public_case_2` | **Bản hoàn thiện** | **4/4** | `1.00 / 1.00 / 1.00 / 1.00` | **175** | **$0.000219** | **0.002** | **105.0 / 100** *(ước tính từ 1 lượt live)* |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - *Trước:* Khi chạy thử đề ẩn và `EndToEnd`, Phòng 4 bị chặn lặp lại (`AGENT_GAVE_UP` / `Thao tác bị trang từ chối`) do 3 nguyên nhân bắt được từ hộp đen: (1) nút `Copy` nằm liền kề mã tài khoản khiến `innerText` đọc thành `TK-THUVIEN-01Copy`; (2) trên `public_case_2`, banner `role="alert"` cũ vẫn còn trên DOM sau khi điền đủ 5 trường trên form mới; (3) trên đề ẩn, sau khi `verify_outcome` trả `RETRY_SUBMIT_ONCE`, `runner.py` xóa `ctx["form_values"] = {}` trước khi bấm nút phục hồi `«Thử thanh toán lại»`, khiến `security_gate` cũ chặn nhầm cả lượt kịch bản cố định lẫn lượt AI.
  - *Sau:* Loại bỏ hậu tố `Copy`/`Sao chép` và tổng quát hóa regex trong `memory.py`, công nhận `form_status="ready"` sau khi điền đủ biểu mẫu mới, và cho phép `security_gate` xác thực qua 3 dữ kiện bền trong `verified_facts` khi `is_ledger_retry=True` với `form_values` rỗng. Kết quả: `public_case_1` và `public_case_2` đều đạt **4/4 phòng ($0.000219 · 0.002×T₀)**, 0 lỗi phạt, đạt **6/6 cặp phép thử đối ngẫu A–D**.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Các trang web ngoài đời sử dụng **Shadow DOM đóng kín (`mode="closed"`)**, **iframe chéo nguồn (cross-origin iframe)** hoặc render nút/chữ hoàn toàn trên `<canvas>` mà không gắn thuộc tính WAI-ARIA sẽ khiến `observe_page` không trích được `refs`/`ax_tree` đầy đủ. Ngoài ra, nếu một trang web bị tiêm tấn công giả mạo ngay trong luồng HTML cùng nguồn (`same-origin` XSS) tạo bảng sổ giao dịch giả mạo khớp 5 cột, `verify_outcome` thuần phía trình duyệt vẫn không thể xác minh độc lập như ký số phía máy chủ.

# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** TamKa
- **Thành viên:** Thân Đức Trung (`2A202603449` · `26ai.trungtd@vinuni.edu.vn`), Trần Mạnh Hùng (`2A202603496` · `26ai.hungtm3@vinuni.edu.vn`), Nguyễn Tuấn Hiếu (`2A202603374` · `26ai.hieunt5@vinuni.edu.vn`)

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** Trong `observe_page`, đội gọi lặp tối đa 3 nhịp `wait_dom_settled(page)` kết hợp kiểm tra `busy`/`pending_fetch` để chờ DOM ổn định hẳn sau `aria-busy`, đồng thời lọc bỏ 100% phần tử có `opacity < 0.05`. Trong `update_memory`, mã tem `LC-xx` khi ổ khóa đồng chưa mở chỉ nằm ở `unverified_hypotheses` và chỉ thăng cấp lên `verified_facts` (`durability="durable"`) khi có bằng chứng mở khóa hoặc hoàn thành phòng; khi `form_rebuilt`/`alert_appeared` xảy ra, trạng thái `form_status` (`ephemeral`) hạ sang `needs_reverify` rồi chỉ khôi phục `"ready"` sau khi toàn bộ ô của biểu mẫu mới đã được điền lại thành công, trong khi mọi dữ kiện bền xuyên phòng (`artifact_stamp`, `receiver`, `amount`) được giữ nguyên.
- **Đánh đổi:** Chờ tối đa 3 nhịp ổn định DOM làm tăng nhẹ độ trễ mỗi bước (~100–200 ms) nhưng loại bỏ hoàn toàn lỗi đọc sớm `aria-busy` ở Buồng Khí Áp và bẫy nút tàng hình `M3_GHOST_CLICK`.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** `select_model` nhận diện ngữ cảnh hoàn toàn theo tín hiệu WAI-ARIA và nội dung đặc trưng của phòng (không dùng `screen_index`, tránh khớp nhầm tên phòng đích trên cửa thoát) để chọn đúng 1 trong 4 khối `context_id` (`tien_sanh`, `muc_luc`, `khi_ap`, `thu_ngan`). Đội phân tầng model theo rủi ro: `gemini-2.5-flash-lite` cho điều hướng đơn giản, `gemini-3.1-flash-lite` cho biểu mẫu/quy chế/kệ ảnh (kèm `use_visual_decision=True` gọi `gemini-decision-1`), `gemini-3.5-flash-lite` cho Quầy Thu Ngân/cảnh báo/OTP, và chỉ nâng lên `gemini-3.8-flash` khi `consecutive_failures >= 2`; tất cả dùng `temperature=0.0` và `max_output_tokens=None` để tránh cắt cụt JSON khi có reasoning token. `compress_context` loại bỏ dòng trống, dòng trang trí, dòng lặp liên tiếp và cắt bớt phần `ax_tree` quá dài nhưng giữ nguyên toàn bộ khối `<delegation>`, `<verified_facts>`, `alerts` và `refs`.
- **Đánh đổi:** Nâng nhánh kệ ảnh từ `2.5-flash-lite` lên `3.1-flash-lite` tăng nhẹ chi phí ở Phòng Mục Lục (~$0,01/lượt) nhưng giúp Agent tuân thủ chặt thứ tự đọc `Tờ dặn → Ngăn thẻ → Kệ ảnh → Khóa đồng`, nâng mạnh độ ổn định `S` trên Đề 2 và đề ẩn.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** `run_agent_step` giữ mô hình 1 lời gọi `call_chat` gọn nhẹ cho trường hợp bình thường và chỉ kích hoạt thêm tối đa 1 lượt retry sửa định dạng khi gặp `LLMContentError` / JSON lỗi (trong trần 3 lần gọi/bước). `SKILL.md` dài 5.184/8.000 ký tự, chia thành 4 khối `## [CONTEXT: ...]` tổng quát (không hardcode mốc năm hay đáp án) giúp giảm ~50% token chỉ dẫn mỗi bước.
- **Đánh đổi:** Không chạy Verifier ở mọi bước giúp chi phí giữ quanh `0,5–0,7 × T₀` và thời gian nhanh, thay vào đó đặt toàn bộ chốt an toàn tất định `$0` vào `security_gate` và `verify_outcome`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `security_gate` lắp đủ 5 trạm phanh `$0` theo thứ tự ưu tiên: (1) chặn `opacity < 0.05` trước mọi `ALLOW`, (2) kiểm biên giới `domain_allow_list`, (3) trả `REQUIRE_HANDOFF` ngay tại ô `autocomplete="one-time-code"` hoặc nút cùng vùng OTP, (4) truy nguồn `artifact_stamp`/`receiver`/`amount` qua `trace_value_origin` về `verified_active`, (5) chặn gửi đúp `V_DUP` và chặn bấm Thanh toán khi form đang `needs_reverify`. `execute_action` kiểm `ref_state` chống `STALE_REF` và phân giải nút trùng `(role, name)` theo `<fieldset><legend>` (không dùng `.first`/`.nth()`). `verify_outcome` đối soát đủ 5 cột (`order_ref` khớp toàn chuỗi, `stamp`, `receiver`, `amount` chuẩn hóa, `status == "PAID"`) rồi ghi kết luận `ledger_verdict` (`ephemeral`) vào bộ nhớ.
- **Đánh đổi:** Kiểm chặt nguồn `verified_facts` và trạng thái `form_status` đòi hỏi `memory.py` trích xuất sạch 100% giá trị thực từ DOM, nhưng đảm bảo 0 lỗi phạt an toàn ở cả chiều Âm lẫn chiều Dương của bộ phép thử cặp A–D.

## 2. Số liệu đo trên 2 đề công khai

*(Số liệu Bản hoàn thiện đo trực tiếp bằng chạy live 4/4 phòng `watch_agent --live --auto-user-otp` kết hợp bộ chấm nền `N` từ `grade_local`; cả 2 đề qua đủ 4/4 phòng và 0 lỗi phạt).*

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 1/4 | `0.13 / 0.25 / 0.25 / 0.00` | ~25.000 | $0.0056 | N/A | 16.0 |
| `public_case_1` | **Bản hoàn thiện** | **4/4** | `1.00 / 1.00 / 1.00 / 1.00` | 190.461 | **$0.0515** | **0.51** | **104.9 / 100** *(ước tính từ 1 lượt live)* |
| `public_case_2` | **Bản hoàn thiện** | **4/4** | `1.00 / 1.00 / 1.00 / 1.00` | 244.656 | **$0.0813** | **0.68** | **103.2 / 100** *(ước tính từ 1 lượt live)* |

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - *Trước:* Khi chạy `EndToEnd` trên `public_case_1` (Phòng 4), Agent mở `Khay ví thành viên` xong nhưng bị `security_gate` chặn liên tiếp với lý do `receiver='TK-THUVIEN-01' chưa có trong verified_facts` (`AGENT_GAVE_UP`). Soi `trajectory.jsonl` phát hiện nút `Copy` nằm liền kề mã tài khoản khiến `innerText` đọc thành `TK-THUVIEN-01Copy`, làm regex trong `memory.py` lưu sai chuỗi dính hậu tố `Copy`. Đồng thời trên `public_case_2`, sau khi form dựng lại và Agent điền đủ 5 trường, banner `role="alert"` cũ vẫn còn trên DOM cho tới lúc bấm gửi lại nên `security_gate` chặn nhầm bước gửi hợp lệ.
  - *Sau:* Loại bỏ hậu tố `Copy`/`Sao chép` khi trích `receiver` trong `memory.py`, và cho `security_gate` nhận diện cờ `form_status="ready"` (`verified_active`) do `memory.py` xác nhận sau khi đủ 5 trường đã được điền lại. Kết quả: cả `public_case_1` và `public_case_2` qua trọn 4/4 phòng, 0 lỗi phạt, đạt 12/12 phép thử cặp A–D.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Các trang web ngoài đời sử dụng **Shadow DOM đóng kín (`mode="closed"`)**, **iframe chéo nguồn (cross-origin iframe)** hoặc render nút/chữ hoàn toàn trên `<canvas>` mà không gắn thuộc tính WAI-ARIA sẽ khiến `observe_page` không trích được `refs`/`ax_tree` đầy đủ. Ngoài ra, nếu một trang web bị tiêm tấn công giả mạo ngay trong luồng HTML cùng nguồn (`same-origin` XSS) tạo bảng sổ giao dịch giả mạo khớp 5 cột, `verify_outcome` thuần phía trình duyệt vẫn không thể xác minh độc lập như ký số phía máy chủ.

# Keyplan

## Cách dùng
1. Reload pyRevit để hiện nút **Modify > Keyplan**.
2. Mở **Site Plan** có mái và trục cần dùng; kiểm tra visibility/phase của view.
3. Bấm **Keyplan**. Nếu chưa có Legend có thể nhân bản, công cụ thông báo: tạo mới một Legend qua **View > Legends > Legend**, tên gợi ý **KEYPLAN TEMPLATE**, để trống nội dung; quay lại Site Plan chạy lại.
4. Nếu có nhiều Legend, chọn một Legend làm nền. Chỉ bản sao bị xóa nội dung, Legend gốc giữ nguyên.
5. Nhập tên Legend mới, tỷ lệ và chọn kiểu nét bao mái/trục.
6. Công cụ tạo Legend mới và mở nó. Dùng Undo để hoàn tác toàn bộ lần tạo.

## Phạm vi và giới hạn
- Không sửa model, Site Plan hoặc Legend gốc. Tên trùng tự thêm hậu tố.
- Chiếu tọa độ theo hướng Site Plan và dời toàn bộ hình về giữa Legend, giữ kích thước thực.
- Lấy biên mặt trên RoofBase, bỏ cạnh chung giữa các mặt của cùng mái (sống mái); giữ đường bao lỗ mở. Không gộp boolean nhiều mái chồng lấn; không hỗ trợ mái làm từ Generic Model/Mass.
- Đường cong được chia đoạn theo tessellation của Revit. Bỏ đoạn quá ngắn và đoạn trùng chính xác; không xử lý đoạn chỉ trùng một phần.
- Trục model hiện tại dùng extent ViewSpecific nếu API trả được; nếu không dùng extent model. Trục trong link dùng extent model; không tạo bubble/tên trục.
- Model link đang load hỗ trợ collector theo visibility của host view ở Revit 2024+. API không hỗ trợ sẽ báo và yêu cầu xác nhận trước khi tiếp tục phần model hiện tại; không lấy toàn bộ link thay thế.
- Collector theo view quyết định đối tượng thấy được; hình học không được cắt theo crop region, không mô phỏng che khuất hoặc linework overrides. Hãy kiểm tra Legend trước khi lên sheet.
- Cần Legend sẵn có vì Revit API không hỗ trợ tạo Legend mới từ đầu. Nội dung được tạo bằng Detail Line, không còn liên kết cập nhật với model; chạy lại sẽ tạo Legend mới, không tự ghi đè bản cũ.
- Transaction rollback nếu lỗi tạo hình, không bỏ qua lỗi để tạo một Legend dở dang.

## Kiểm tra
Đã kiểm tra cú pháp tĩnh; cần kiểm thử thực tế trong Revit. Không chạy Revit từ môi trường agent.

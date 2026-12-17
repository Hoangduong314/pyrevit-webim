# Hướng dẫn sử dụng: Batch Upgrade Revit Files

Vị trí trên thanh Ribbon: **WeBIM → Manage → Batch Upgrade**

---

## 1. Mục đích
Tự động nâng cấp (upgrade) hàng loạt file Revit (`.rvt`, `.rfa`, `.rte`) từ phiên bản cũ (ví dụ: Revit 2024, 2025, 2026) lên phiên bản Revit mà bạn đang mở (ví dụ: Revit 2027), hoàn toàn tự động trong chế độ nền (background) mà không cần mở từng file thủ công.

---

## 2. Tính năng nổi bật
- **Zero-doc**: Khởi chạy được ngay cả khi không mở bất kỳ dự án nào trong Revit (giúp tiết kiệm RAM, xử lý nhanh hơn và hạn chế tối đa xung đột tài nguyên).
- **Hỗ trợ đa định dạng**: Project (`.rvt`), Family thư viện (`.rfa`), Project Template (`.rte`).
- **Tự động nhận diện phiên bản**: Đọc siêu dữ liệu (`BasicFileInfo`) để biết phiên bản gốc và kiểm tra:
  - Nếu file cũ hơn: Sẵn sàng nâng cấp.
  - Nếu file đã ở phiên bản hiện tại: Tự động bỏ qua (tiết kiệm thời gian) hoặc cho phép re-save.
  - Nếu file mới hơn phiên bản đang chạy: Báo lỗi và bỏ qua an toàn (Revit không thể mở file tương lai).
- **Xử lý Worksharing an toàn**: Với model Workshared, tool tự động mở chế độ `Detach and Preserve Worksets` và lưu lại thành `Central Model` mới ở phiên bản Revit đích.
- **Audit & Compact**:
  - `Audit`: Kiểm tra tính toàn vẹn và sửa các phần tử bị lỗi cấu trúc khi chuyển đổi phiên bản lớn (khuyến nghị chính thức từ Autodesk).
  - `Compact`: Tối ưu và nén cơ sở dữ liệu file sau khi lưu.
- **Tự động xóa file backup (.000x)**: Tự động dọn dẹp các file `.0001.rvt`, `.0001.rfa` phát sinh sau khi lưu, giữ thư mục luôn sạch sẽ.
- **Tự động trả lời Dialog / Bỏ qua Warning**: Tự động vượt qua các hộp thoại thông báo nâng cấp, thiếu font, thiếu link... mà không bị treo giữa chừng khi chạy qua đêm.

---

## 3. Các bước thực hiện
1. **Mở phiên bản Revit đích** (ví dụ mở Revit 2027 nếu muốn nâng cấp lên bản 2027). Khuyến nghị để ở màn hình khởi động (không cần mở file model nào).
2. Trên Ribbon, vào tab **WeBIM** → panel **Manage** → click nút **Batch Upgrade**.
3. **Thêm file**:
   - Bấm **Thêm file...**: Chọn một hoặc nhiều file `.rvt`, `.rfa`, `.rte`.
   - Bấm **Thêm cả thư mục...**: Chọn thư mục chứa file, tích chọn *Gồm thư mục con* nếu muốn quét đệ quy.
4. **Chọn nơi lưu**:
   - *Ghi đè trực tiếp lên file gốc*: Thay thế trực tiếp file cũ bằng file đã nâng cấp.
   - *Lưu sang thư mục mới*: Chọn thư mục xuất, có thể chọn *Giữ nguyên cấu trúc cây thư mục con*.
5. **Kiểm tra thiết lập**:
   - Audit khi mở file.
   - Compact file khi lưu.
   - Tự động xóa file backup .000x.
   - Bỏ qua file đã ở phiên bản hiện tại.
6. Bấm **Bắt đầu nâng cấp**. Tiến trình sẽ hiển thị thanh ProgressBar và bảng kết quả chi tiết trong cửa sổ pyRevit Output.

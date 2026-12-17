# Sync Phase Filters & Graphic Overrides

Vị trí: WeBIM → Manage → Phase → Sync Phase. Reload pyRevit sau khi cài.

1. Mở và kích hoạt project mẫu, kiểm tra Manage → Phases → Phase Filters & Graphic Overrides.
2. Chạy tool, chọn các Phase Filters muốn đồng bộ (có thể chọn tất cả).
3. Chọn loại file đích:
   - **File đang mở**: các project RVT khác đang mở trực tiếp trong Revit.
   - **File link của file đang mở**: chọn trực tiếp từ danh sách các file Revit Link (`.rvt`) của project hiện hành.
   - **Chọn nhiều file RVT trên ổ đĩa**: duyệt chọn nhiều file `.rvt` độc lập trên ổ đĩa.
4. Đọc cảnh báo, xác nhận và xem bảng kết quả từng file.
5. Với file đang mở, tự Save hoặc Sync with Central sau khi kiểm tra.

## Phạm vi
- Đối chiếu Phase Filter bằng tên chính xác. Filter trùng tên được cập nhật tại chỗ, giữ ElementId và các view đang tham chiếu.
- Filter thiếu được tạo mới. Filter dư không bị xóa.
- Đồng bộ bốn trạng thái New / Existing / Demolished / Temporary với các giá trị By Category / Overridden / Not Displayed từ nguồn.
- Đồng bộ toàn bộ bảng **Graphic Overrides** của Phase (Existing, Demolished, New, Temporary): Projection/Surface (Lines, Patterns), Cut (Lines, Patterns), Halftone và Material (tự động ánh xạ hoặc tạo Line Pattern, Fill Pattern, Material còn thiếu ở file đích).
- Không đồng bộ danh sách Phase, thứ tự filter hoặc gán Phase/Phase Filter cho view/template.
- Mỗi project là một transaction riêng; lỗi sẽ rollback project đó và tiếp tục project kế tiếp. Không ép commit bằng cách xóa warnings.
- Hủy chỉ dừng trước project kế tiếp; không hoàn tác các project đã xử lý.

## An toàn file
- **File đang mở**: không tự lưu; không tự Sync Central hoặc relinquish. Workshared có thể lỗi nếu không đủ quyền sở hữu phần tử.
- **File link của file đang mở / File trên ổ đĩa**:
  - Chỉ hỗ trợ RVT độc lập cùng phiên bản Revit; bỏ qua workshared để không sửa thẳng central.
  - Nếu file đích đang được load làm Revit Link trong project đang mở, tool sẽ tự động tạm `Unload` link trước khi mở file, tạo bản sao lưu `<file>.rvt.phasefilters-<timestamp>.bak`, cập nhật, lưu, đóng file và tự động `Reload` lại link vào project đang mở (tránh lỗi `Cannot close a linked file`).
- Không chọn file nguồn hoặc file đang mở trực tiếp ở tab Revit trong chế độ ổ đĩa/link. Không hỗ trợ cloud model qua file picker.
- Khôi phục: đóng model, giữ lại file hiện tại nếu cần, sao chép bản `.bak` thành một tên `.rvt` rồi mở để kiểm tra.
- File nguồn không bị sửa. Với ổ dùng chung, tránh để người khác mở/sửa file đích trong lúc chạy.

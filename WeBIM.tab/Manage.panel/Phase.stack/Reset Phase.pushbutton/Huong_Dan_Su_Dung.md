# Reset Phase Filters

Vị trí: **WeBIM → Manager → Reset Phase Filters**. Reload pyRevit sau khi cài đặt.

## Cách sử dụng
1. Nhấn **Reset Phase Filters** trên thanh công cụ WeBIM → Manager.
2. Chọn cách xử lý các Phase Filter thừa (ngoài 6 filter mặc định):
   - **Xóa hết Phase Filter thừa**: Xóa toàn bộ các Phase Filter tùy chỉnh không nằm trong 6 filter mặc định. Các View / View Template đang gắn với filter bị xóa sẽ tự động được chuyển về `Show All`.
   - **Giữ Phase Filter thừa không trùng tên các Phase Filter mặc định**: Giữ nguyên các Phase Filter tùy chỉnh, chỉ tạo lại hoặc đặt lại 4 trạng thái hiển thị của 6 filter mặc định.
3. Chọn chế độ file đích:
   - **File đang mở**: Chọn một hoặc nhiều project RVT đang mở trong Revit (bao gồm cả file đang active).
   - **Chọn nhiều file RVT trên ổ đĩa**: Chọn hàng loạt file `.rvt` độc lập trên ổ đĩa.
4. Xác nhận thông báo và theo dõi bảng kết quả chi tiết trong cửa sổ **pyRevit Output**.
5. Với file đang mở, tự **Save** hoặc **Sync with Central** sau khi kiểm tra kết quả.

## Bộ 6 Phase Filters mặc định của Revit
| Tên Phase Filter | New | Existing | Demolished | Temporary |
| :--- | :--- | :--- | :--- | :--- |
| **Show All** | By Category | Overridden | Overridden | Overridden |
| **Show Complete** | By Category | By Category | Not Displayed | Not Displayed |
| **Show Demo + New** | By Category | Not Displayed | Overridden | Not Displayed |
| **Show New** | By Category | Not Displayed | Not Displayed | Not Displayed |
| **Show Previous + Demo** | Not Displayed | Overridden | Overridden | Not Displayed |
| **Show Previous + New** | By Category | Overridden | Not Displayed | Not Displayed |

## An toàn file
- Mỗi project được xử lý trong một `Transaction` riêng biệt; nếu có lỗi hoặc cảnh báo không hợp lệ sẽ tự động `RollBack` project đó và tiếp tục xử lý file tiếp theo.
- **File đang mở**: Chỉ cập nhật trực tiếp trong phiên làm việc Revit, không tự động Save hoặc Sync Central.
- **File trên ổ đĩa**: Chỉ áp dụng cho file RVT độc lập cùng phiên bản Revit (bỏ qua file workshared hoặc khác phiên bản). Trước khi mở và lưu, công cụ tự động tạo bản sao lưu nguyên gốc `<file>.rvt.resetphasefilters-<timestamp>.bak` ngay cạnh file gốc.

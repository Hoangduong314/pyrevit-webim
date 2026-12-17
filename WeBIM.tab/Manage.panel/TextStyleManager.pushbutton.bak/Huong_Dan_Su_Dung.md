# Text Style Manager

Quản lý toàn bộ **Text Style** (`TextNoteType`) của dự án trong một bảng duy nhất.

## Bảng danh sách

Mỗi dòng là một Text Style. Cột **Số text** cho biết có bao nhiêu Text Note trong
toàn dự án đang dùng kiểu đó (0 = có thể purge).

Các cột có thể sửa trực tiếp:

| Cột | Tham số Revit | Ghi chú |
|---|---|---|
| Tên Text Style | Type Name | Không được trùng, không để trống |
| Font | Text Font | Danh sách font cài trên máy |
| Cỡ chữ (mm) | Text Size | Nhập theo mm, tool tự đổi sang đơn vị nội bộ |
| Hệ số rộng | Width Factor | > 0 |
| B / I / U | Bold / Italic / Underline | |
| Màu | Color | Dạng `#RRGGBB` |
| Nền | Background | Đục (Opaque) hoặc Trong suốt |
| Viền | Show Border | Khung viền quanh text |
| Tab (mm) | Tab Size | |
| Mũi tên Leader | Leader Arrowhead | Lấy từ các Arrowhead có trong dự án |

Sửa xong bấm **ÁP DỤNG** — mọi thay đổi được ghi trong một transaction duy nhất
(`Edit Text Styles`), có thể Undo một lần trong Revit. Dữ liệu được kiểm tra
trước khi ghi; nếu sai (trùng tên, cỡ chữ âm, mã màu sai...) tool sẽ báo và
không đụng vào mô hình.

## Các lệnh

- **Tìm**: lọc theo tên style hoặc tên font.
- **Chọn tất cả / Bỏ chọn**: tick nhanh cột `✓` (các lệnh bên dưới đều làm việc
  trên những dòng đã tick).
- **Tick hàng loạt**: `Shift` + click vào ô `✓` để tick cả dải từ ô vừa tick trước đó
  đến ô hiện tại. Hoặc chọn nhiều dòng bằng `Shift`/`Ctrl` + click trên dòng rồi
  nhấn `Space` (hoặc click một ô `✓` bất kỳ trong nhóm) để tick/bỏ tick toàn bộ.
- **Thêm mới**: tạo style mới bằng cách nhân bản dòng đang tick (hoặc dòng đầu
  tiên), tự đặt tên không trùng.
- **Nhân bản**: duplicate mỗi dòng đã tick thành `<Tên> Copy`.
- **Xoá**: xoá các style đã tick. ⚠️ Text Note đang dùng style đó sẽ bị xoá
  theo — tool cảnh báo kèm số lượng trước khi thực hiện. Muốn giữ text thì dùng
  **Gộp**.
- **Purge (0 text)**: xoá mọi style không có text nào dùng (luôn chừa lại ít
  nhất một kiểu).
- **Gộp (Merge)**: tick các style *nguồn*, bấm Gộp, chọn style *đích* trong hộp
  thoại. Toàn bộ Text Note của các style nguồn được `ChangeTypeId` sang style
  đích, sau đó style nguồn bị xoá. Đây là cách chuẩn để dọn style trùng lặp mà
  không mất chữ.
- **Chọn text**: chọn các Text Note dùng style đã tick trong view hiện hành
  (Revit chỉ chọn được đối tượng thuộc view đang mở).
- **Tải lại**: đọc lại dữ liệu từ mô hình, bỏ mọi chỉnh sửa chưa áp dụng.

## Gán nhanh

Thanh vàng phía trên bảng cho phép gán Font / Cỡ chữ / Hệ số rộng / Màu cho tất
cả các dòng đã tick cùng lúc (ô nào bỏ trống thì giữ nguyên). Nút `Màu...` mở
bảng chọn màu Windows. Gán xong vẫn phải bấm **ÁP DỤNG** để ghi vào dự án.

## Lưu ý

- Tool chỉ làm việc với Text Note của dự án hiện hành, không đụng tới text trong
  file link hay trong family.
- Không thể xoá hết toàn bộ Text Style — Revit yêu cầu còn ít nhất một kiểu.

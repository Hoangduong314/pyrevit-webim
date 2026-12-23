# Style Manager

Gộp hai công cụ cũ *Dim Style Manager* và *Text Style Manager* vào một cửa sổ
duy nhất gồm hai tab. Mỗi tab giữ nguyên toàn bộ chức năng trước đây; nút
**ÁP DỤNG** nằm trong từng tab (chỉ ghi thay đổi của tab đó), nút **Đóng**
dùng chung cho cả cửa sổ.

---

## Tab "Dim Style"

Quản lý toàn bộ **Dim Style** (`DimensionType`) của dự án trong một bảng duy nhất.
Cách dùng giống hệt tab Text Style, nhưng làm việc với Dimension.

### Bảng danh sách

Mỗi dòng là một Dim Style. Cột **Loại dim** cho biết style thuộc nhóm nào
(Linear, Linear Fixed, Angular, Radial, Diameter, Arc Length, Spot Elevation,
Spot Coordinate, Spot Slope, Ordinate) — Revit không cho đổi loại của một style,
và cũng chỉ gộp được các style **cùng loại**.

Cột **Số dim** đếm số Dimension (kể cả Spot Dimension) trong toàn dự án đang
dùng kiểu đó (0 = có thể purge).

Các cột có thể sửa trực tiếp:

| Cột | Tham số Revit | Ghi chú |
|---|---|---|
| Tên Dim Style | Type Name | Không được trùng trong cùng loại dim, không để trống |
| Ký hiệu đầu | Tick Mark | Lấy từ các Arrowhead có trong dự án |
| Nét dim | Dimension Line Weight | Số nguyên 1–16 |
| Nét tick | Tick Mark Line Weight | Số nguyên 1–16 |
| Màu | Color | Dạng `#RRGGBB` |
| Font | Text Font | Danh sách font cài trên máy |
| Cỡ chữ (mm) | Text Size | Nhập theo mm, tool tự đổi sang đơn vị nội bộ |
| Hệ số rộng | Width Factor | > 0 |
| B / I / U | Bold / Italic / Underline | |
| Nền | Text Background | Đục (Opaque) hoặc Trong suốt |
| Offset text (mm) | Text Offset from Dimension Line | |
| Witness ext (mm) | Witness Line Extension | |
| Witness gap (mm) | Witness Line Gap to Element | |
| Làm tròn | Units Format → Accuracy | Ví dụ `1`, `0.1`, `0.01` |
| Đơn vị | Units Format | Chỉ đọc |

Ô hiển thị `—` nghĩa là loại dim đó **không có** tham số này (ví dụ Spot
Elevation không có witness line). Bỏ qua các ô đó.

Sửa xong bấm **ÁP DỤNG** — mọi thay đổi được ghi trong một transaction duy nhất
(`Edit Dim Styles`), có thể Undo một lần trong Revit. Dữ liệu được kiểm tra
trước khi ghi; nếu sai (trùng tên, cỡ chữ âm, nét ngoài 1–16, mã màu sai...)
tool sẽ báo và không đụng vào mô hình.

### Các lệnh

- **Tìm**: lọc theo tên style, tên font hoặc loại dim.
- **Loại dim**: chỉ hiện các style thuộc một loại (rất tiện khi dọn dẹp).
- **Chọn tất cả / Bỏ chọn**: `Chọn tất cả` chỉ tick những dòng **đang hiện**
  sau khi lọc; `Bỏ chọn` xoá tick toàn bộ. Các lệnh bên dưới đều làm việc trên
  những dòng đã tick.
- **Thêm mới**: tạo style mới bằng cách nhân bản dòng đang tick (hoặc dòng đầu
  tiên), tự đặt tên không trùng. Style mới cùng loại dim với style gốc.
- **Nhân bản**: duplicate mỗi dòng đã tick thành `<Tên> Copy`.
- **Xoá**: xoá các style đã tick. ⚠️ Dimension đang dùng style đó sẽ bị xoá
  theo — tool cảnh báo kèm số lượng trước khi thực hiện. Muốn giữ dim thì dùng
  **Gộp**. Tool chặn thao tác xoá sạch mọi style của một loại dim.
- **Purge (0 dim)**: xoá mọi style không có dim nào dùng, luôn chừa lại ít nhất
  một kiểu cho mỗi loại dim.
- **Gộp (Merge)**: tick các style *nguồn* (phải cùng một loại dim), bấm Gộp,
  chọn style *đích* trong hộp thoại. Toàn bộ Dimension của các style nguồn được
  `ChangeTypeId` sang style đích, sau đó style nguồn bị xoá. Đây là cách chuẩn
  để dọn style trùng lặp mà không mất dim.
- **Chọn dim**: chọn các Dimension dùng style đã tick trong view hiện hành
  (Revit chỉ chọn được đối tượng thuộc view đang mở).
- **Tải lại**: đọc lại dữ liệu từ mô hình, bỏ mọi chỉnh sửa chưa áp dụng.

### Gán nhanh

Thanh vàng phía trên bảng gán Ký hiệu đầu / Font / Cỡ chữ / Nét dim / Làm tròn /
Màu cho tất cả các dòng đã tick cùng lúc (ô nào bỏ trống thì giữ nguyên; dòng
nào không có tham số tương ứng thì bỏ qua). Nút `Màu...` mở bảng chọn màu
Windows. Gán xong vẫn phải bấm **ÁP DỤNG** để ghi vào dự án.

### Lưu ý

- Tool chỉ làm việc với Dimension của dự án hiện hành, không đụng tới dim trong
  file link hay trong family.
- Các DimensionType nội bộ của Revit (không có tên, không hiện trong UI) được
  bỏ qua.
- Sửa **Làm tròn** sẽ tự bỏ tick *Use project settings* của style đó (Revit ghi
  Format Options riêng cho style).

---

## Tab "Text Style"

Quản lý toàn bộ **Text Style** (`TextNoteType`) của dự án trong một bảng duy nhất.

### Bảng danh sách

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

### Các lệnh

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

### Gán nhanh

Thanh vàng phía trên bảng cho phép gán Font / Cỡ chữ / Hệ số rộng / Màu cho tất
cả các dòng đã tick cùng lúc (ô nào bỏ trống thì giữ nguyên). Nút `Màu...` mở
bảng chọn màu Windows. Gán xong vẫn phải bấm **ÁP DỤNG** để ghi vào dự án.

### Lưu ý

- Tool chỉ làm việc với Text Note của dự án hiện hành, không đụng tới text trong
  file link hay trong family.
- Không thể xoá hết toàn bộ Text Style — Revit yêu cầu còn ít nhất một kiểu.

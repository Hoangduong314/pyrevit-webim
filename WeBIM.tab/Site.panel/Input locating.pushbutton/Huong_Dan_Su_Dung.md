# 📘 HƯỚNG DẪN SỬ DỤNG CÔNG CỤ: NHẬP TỌA ĐỘ VN2000 & TẠO RANH GIỚI KHU ĐẤT (PROPERTY LINE) TRONG REVIT

**Tool:** `Input Locating` (pyRevit Extension - DTools -> Datum Panel)  
**Tác giả & Phát triển:** Bộ công cụ pyRevit DTools  
**Phiên bản tương thích:** Revit 2018 – Revit 2026 (Hỗ trợ cả IronPython & CPython)

---

## 🌟 1. GIỚI THIỆU CHUNG

Công cụ **Input Locating** được phát triển chuyên biệt cho kỹ sư, kiến trúc sư và BIM Manager tại Việt Nam nhằm giải quyết triệt để bài toán đưa dữ liệu tọa độ trắc địa quốc gia (**VN2000**) vào mô hình **Autodesk Revit** một cách chính xác, nhanh chóng và tự động.

### ✨ Các tính năng nổi bật:
- 🔄 **Tự động chuyển đổi trục tọa độ:** Chuyển đổi chuẩn xác từ hệ tọa độ trắc địa VN2000 ($X, Y$ tính bằng mét) sang hệ tọa độ không gian Revit ($X, Y$ tính bằng milimet) với quy tắc đổi trục chính xác.
- 📂 **Nhập trực tiếp từ Excel & CSV:** Hỗ trợ đọc trực tiếp các file `.xlsx`, `.xls`, `.csv` với công nghệ quét siêu tốc không cần cài đặt Microsoft Excel hay thư viện bên thứ ba.
- 📌 **Đồng bộ hệ tọa độ Shared Coordinates & Relocate Project:** Tự động di chuyển **Survey Point** (Điểm khảo sát) và **Project Base Point** (Gốc dự án) trùng khớp vào đỉnh đầu tiên ($P_1$) của ranh giới khu đất và thiết lập tọa độ Shared Coordinates chuẩn xác mà **không bị cảnh báo giới hạn 10 miles (16 km)** của Revit.
- 🛡️ **Tự động lọc lỗi hình học (`ShortCurve Protection`):** Nhận diện và tự động loại bỏ các điểm đo trùng lặp vị trí (`Khoảng cách = 0 mm`) giúp ngăn chặn hoàn toàn lỗi sập chương trình khi tạo đường ranh giới khép kín.
- 🔗 **Khả năng tương thích mọi phiên bản Revit:** Tự động vẽ `Property Line` nguyên bản hoặc tự động chuyển tiếp vẽ chuỗi `Model Line` theo nét chuẩn **Property Lines (Ranh giới khu đất)** kèm đóng gói `Group` trên các phiên bản Revit chưa mở API khởi tạo.

---

## 📐 2. QUY TẮC CHUYỂN ĐỔI TỌA ĐỘ VN2000 $\leftrightarrow$ REVIT

Trong trắc địa Việt Nam (Hệ VN2000), định nghĩa trục tọa độ ngược với toán học/CAD thông thường:
- **Trục $X_{VN2000}$ (Northing):** Là trục hướng Bắc (tương đương trục $Y$ trong Revit).
- **Trục $Y_{VN2000}$ (Easting):** Là trục hướng Đông (tương đương trục $X$ trong Revit).
- **Đơn vị VN2000:** Mét ($m$) $\rightarrow$ **Đơn vị Revit nội bộ:** Milimet ($mm$).

**Công thức chuyển đổi tự động của công cụ:**
$$\text{Revit } X_{mm} (\text{Easting}) = Y_{VN2000} \times 1000$$
$$\text{Revit } Y_{mm} (\text{Northing}) = X_{VN2000} \times 1000$$

---

## 🚀 3. QUY TRÌNH SỬ DỤNG 4 BƯỚC (STEP-BY-STEP)

### Bước 1: Khởi chạy công cụ
1. Mở dự án Revit của bạn (đảm bảo đang ở khung nhìn mặt bằng, khuyến nghị mở mặt bằng **Site / Mặt bằng tổng thể**).
2. Trên thanh Ribbon, chọn tab **DTools** $\rightarrow$ Panel **Datum** $\rightarrow$ Nhấp nút **`Input locating`**.

---

### Bước 2: Nhập dữ liệu tọa độ VN2000
Bạn có 2 cách cực kỳ linh hoạt để đưa danh sách tọa độ vào công cụ:

#### 🔹 Cách 1: Copy & Paste trực tiếp vào ô nhập liệu bên trái
- Copy danh sách tọa độ từ Excel, Word, Notepad hoặc bảng đo đạc trắc địa.
- Dán (`Ctrl + V`) vào khung văn bản bên trái.
- Bấm nút xanh dương **`⚡ Xử lý & Preview Bảng Toạ độ`**.

*Các định dạng văn bản được hỗ trợ tự động nhận diện:*
- Dạng có tiền tố/ngoặc đơn: `D1: (2326919.504, 569773.209)`
- Dạng cách nhau bởi dấu phẩy hoặc khoảng trắng: `2326919.504, 569773.209` hoặc `2326919.504 569773.209`
- Dạng có số thứ tự ở đầu: `1 2326919.504 569773.209`
- Hỗ trợ cả dấu phẩy (`,`) làm dấu thập phân (ví dụ: `2326919,504 569773,209`).

#### 🔹 Cách 2: Nhập tự động từ file Excel hoặc CSV (Tính năng mới)
- Bấm nút màu xanh lá Teal **`📂 Nhập từ file Excel / CSV (.xlsx, .xls, .csv)`**.
- Chọn file Excel (`.xlsx`, `.xls`) hoặc file text/CSV (`.csv`, `.txt`) chứa bảng tọa độ của bạn.
- Công cụ sẽ tự động quét, trích xuất tọa độ, điền vào khung nhập liệu và tự động làm mới bảng kiểm tra bên phải!

---

### Bước 3: Kiểm tra bảng xem trước (Preview DataGrid)
Tại nửa bên phải cửa sổ, bảng **DataGrid** sẽ lập tức hiển thị dữ liệu đã được xử lý:
- **Cột STT:** Thứ tự điểm ($1, 2, 3, \dots, n$).
- **Cột VN2000 X (m) & VN2000 Y (m):** Tọa độ gốc bạn vừa nhập.
- **Cột Revit X (mm) & Revit Y (mm):** Tọa độ thực tế sẽ được tạo trong không gian Revit.
- **Thanh trạng thái bên dưới:** Báo cáo chính xác tổng số điểm hợp lệ đã đọc được.

---

### Bước 4: Lựa chọn chế độ và Tạo Ranh giới
Tại mục **`3. Tuỳ chọn tạo trong mô hình Revit`**, bạn chọn 1 trong 2 chế độ sau:

#### ⭐ LỰA CHỌN 1 (KHUYÊN DÙNG): Tạo tại Gốc nội bộ (0,0,0) & Relocate Project
- **Cơ chế hoạt động:**
  1. Điểm đầu tiên ($P_1$) của ranh giới khu đất được đặt ngay tại trung tâm gốc nội bộ `(0,0,0)` của mô hình Revit.
  2. Toàn bộ các đỉnh ranh giới tiếp theo ($P_2 \dots P_n$) được vẽ khép kín quanh trung tâm `(0,0,0)` giúp mô hình gọn gàng, không bị lỗi đồ họa do ở quá xa gốc.
  3. Cả **Survey Point** (hình tam giác) và **Project Base Point** (hình tròn) đều được di chuyển về trùng khít đỉnh $P_1$.
  4. Lệnh chuẩn **`Relocate Project` (`ActiveProjectLocation.SetProjectPosition`)** được thực thi: Cập nhật hệ thống **Shared Coordinates** của toàn bộ dự án về đúng tọa độ VN2000 thực tế mà **hoàn toàn không xê dịch vật lý ra khỏi giới hạn 10 miles / 16 km**.
  5. Khóa cố định (`Pinned = True`) cho cả Survey Point và Project Base Point để ngăn xê dịch vô ý.
- **Kết quả:** Khi bấm chọn vào Project Base Point hay Survey Point, hoặc khi dùng công cụ Spot Coordinate chỉ vào đỉnh $P_1$, thông số đều hiển thị chuẩn xác tọa độ VN2000 tuyệt đối!

#### 🔸 LỰA CHỌN 2: Tạo tại tọa độ tuyệt đối cách xa gốc
- **Cơ chế hoạt động:**
  - Di chuyển Survey Point và đường Property Line ra ngoài không gian thực tế cách xa hàng ngàn km (ví dụ 2,300 km theo trục X/Y).
  - **Lưu ý quan trọng:** Do giới hạn cứng bảo vệ kiến trúc của Revit (`The Project Base Point cannot be placed more than 10 miles from startup location`), **Project Base Point sẽ bắt buộc phải nằm lại tại gốc (0,0,0)** và không thể đi theo Survey Point ra xa 2,300 km. Chế độ này chỉ dành cho các trường hợp đặc thù theo yêu cầu riêng của dự án.

Sau khi chọn chế độ, bấm nút màu xanh lá **`✔ XÁC NHẬN & TẠO PROPERTY LINE`**.
Cửa sổ sẽ đóng lại, tiến trình xử lý hoàn tất trong tích tắc và hiển thị bảng báo cáo thành công chi tiết!

---

## 🛡️ 4. CƠ CHẾ BẢO VỆ HÌNH HỌC & XỬ LÝ LỖI TỰ ĐỘNG

Khi tạo ranh giới khu đất, công cụ tự động kích hoạt 3 màng lọc bảo vệ:
1. **Lọc điểm trùng lặp (`ShortCurve Protection`):**
   - Nếu trong danh sách tọa độ của bạn có các điểm đo lặp lại liên tiếp tại cùng 1 vị trí (Khoảng cách $= 0\text{ mm}$), Revit sẽ từ chối vẽ đoạn thẳng có chiều dài bằng $0$ và báo lỗi `Curve length is too small!`.
   - Công cụ tự động phát hiện và loại bỏ các điểm trùng lặp này, giữ lại duy nhất các đỉnh hình học có giá trị. Bảng thông báo thành công sẽ ghi nhận rõ ràng: `Tổng số điểm nhập vào` vs `Số điểm lặp đã lọc` vs `Số đoạn ranh giới thực tế được vẽ`.
2. **Tự động khép kín ranh giới (`Loop Closure`):**
   - Nếu điểm cuối cùng bạn nhập ($P_n$) trùng với điểm đầu tiên ($P_1$), công cụ tự động nối liền khép kín đa giác ranh giới khu đất một cách mượt mà.
3. **Cơ chế tương thích kép (`Dynamic Reflection Fallback`):**
   - Trên các phiên bản Revit có hỗ trợ constructor `PropertyLine`, công cụ tạo đối tượng `Property Line` nguyên bản của Revit.
   - Trên các phiên bản Revit chưa mở constructor API trực tiếp, công cụ tự động chuyển sang vẽ chuỗi **Model Curve trên mặt phẳng Site ($Z = 0$)**, gán đúng nét đứt hai chấm chuẩn **`Property Lines` (Ranh giới khu đất)** và **đóng gói thành 1 Group duy nhất (`VN2000 - Property Line`)** giúp bạn dễ dàng chọn toàn bộ ranh giới chỉ với 1 nhấp chuột!

---

## ❓ 5. CÂU HỎI THƯỜNG GẶP (FAQ)

### ❓ Q1: Tại sao tôi paste 96 điểm nhưng khi tạo xong thông báo chỉ hiển thị 69 đoạn ranh giới?
**Trả lời:** Vì trong danh sách 96 dòng dữ liệu gốc của bạn có **27 dòng bị trùng lặp vị trí hoàn toàn (`Khoảng cách = 0 mm`)** (ví dụ dòng 24, 25, 26 có cùng tọa độ `2327240.951, 569674.596`). Bộ lọc tự động của công cụ đã loại bỏ 27 điểm 0 mm này để ngăn lỗi sập chương trình của Revit, giữ lại trọn vẹn **69 góc ranh giới thực tế duy nhất** của khu đất.

---

### ❓ Q2: Tại sao tạo xong tôi không nhìn thấy đường ranh giới trên mặt bằng?
**Trả lời:** Đường ranh giới đã được tạo chính xác tại vị trí gốc/toạ độ. Để hiển thị, bạn thực hiện 2 bước kiểm tra nhanh trong Revit:
1. Mở bảng **Visibility/Graphics Override (`Phím tắt: VG hoặc VV`)**.
2. Tìm đến danh mục **Site** $\rightarrow$ Đảm bảo mục **`Property Lines`** (hoặc `Model Lines`) đang được đánh dấu tích chọn (`✔`).
3. Nhấp đúp chuột giữa (hoặc bấm lệnh `Zoom All to Fit - ZA`) để đưa toàn bộ khu đất về giữa màn hình.

---

### ❓ Q3: Làm thế nào để kiểm tra tọa độ sau khi đã tạo theo chế độ Relocate Project?
**Trả lời:**
- Nhấp chọn vào biểu tượng **Project Base Point** (hình tròn) hoặc **Survey Point** (hình tam giác) trên mặt bằng Site, bảng thuộc tính Properties sẽ hiển thị đúng tọa độ `N/S (Northing)` và `E/W (Easting)` theo thông số VN2000 bạn vừa nhập.
- Sử dụng lệnh **`Spot Coordinate` (Tab Annotate $\rightarrow$ Spot Coordinate)** chỉ vào đỉnh đầu tiên ($P_1$) của ranh giới khu đất, nhãn tọa độ sẽ hiển thị chuẩn xác con số trắc địa quốc gia!

---
*Chúc bạn có những trải nghiệm tuyệt vời và tiết kiệm tối đa thời gian làm việc với bộ công cụ Input Locating!* 🚀

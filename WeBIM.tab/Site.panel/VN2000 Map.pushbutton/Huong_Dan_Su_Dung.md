# 📘 HƯỚNG DẪN SỬ DỤNG CÔNG CỤ: VN2000 MAP (Ảnh vệ tinh, Địa hình & Nhà 3D hiện trạng theo tọa độ VN2000)

**Tool:** `VN2000 Map` (pyRevit Extension - WeBIM → Site Panel)
**Yêu cầu:** Revit 2021+ (ImageInstance API), Revit 2024+ nếu muốn dùng tính năng tạo Toposolid từ DEM.
**Yêu cầu bắt buộc:** Dự án đã thiết lập **Shared Coordinates VN2000 chính xác** (đã dùng tool `Input locating` hoặc đã `Acquire Coordinates` từ file CAD khảo sát VN2000).

---

## 🌟 1. GIỚI THIỆU CHUNG

Công cụ **VN2000 Map** cho phép bạn chọn nhanh một vùng chữ nhật trên mặt bằng Revit, tự động:

1. Đọc đúng tọa độ VN2000 thật (Easting/Northing) của vùng đã chọn, thông qua Shared Coordinates hiện tại của dự án — **không cần bạn tự đo/tự nhập tọa độ**.
2. Chuyển đổi sang kinh độ/vĩ độ (WGS84) để gọi API bản đồ.
3. Tải ảnh vệ tinh khu vực đó (ESRI World Imagery miễn phí, hoặc Google Static Maps nếu bạn có API Key) và đặt đúng vị trí/tỷ lệ vào Revit.
4. (Tùy chọn) Tải thêm dữ liệu độ cao toàn cầu (DEM ~30m, qua OpenTopoData) và dựng thành khối **Toposolid** (Revit 2024+) cho đúng vùng đó.
5. (Tùy chọn) Tạo **nhà 3D hiện trạng (bao cảnh)** dạng khối hộp cho các công trình xung quanh — lấy tự động từ OpenStreetMap hoặc từ file GeoJSON bạn đã chuẩn bị — rồi gom toàn bộ vào **một Group** duy nhất.

---

## ⚠️ 2. ĐIỀU KIỆN TIÊN QUYẾT — RẤT QUAN TRỌNG

Công cụ này **chỉ hoạt động đúng nếu dự án Revit của bạn đã có Shared Coordinates khớp với hệ VN2000 thật**. Nếu Survey Point vẫn ở vị trí mặc định (0,0,0) chưa từng Acquire/Relocate, ảnh và địa hình tải về sẽ SAI vị trí hoàn toàn (có thể ở một nơi khác trên thế giới).

Cách thiết lập trước khi dùng công cụ này:
- Dùng tool **`Input locating`** (cùng Panel Datum) để nhập tọa độ ranh giới khu đất VN2000 và Relocate Project, **hoặc**
- Link file CAD khảo sát đã có tọa độ VN2000 rồi dùng lệnh **Acquire Coordinates** chuẩn của Revit.

---

## 📐 3. TÌM ĐÚNG "KINH TUYẾN TRỤC" (CENTRAL MERIDIAN)

VN2000 không phải một hệ số chung cho cả nước — mỗi tỉnh/khu vực có kinh tuyến trục riêng (theo Thông tư của Bộ TN&MT). Khi mở công cụ, ô **"Kinh tuyến trục VN2000 (độ)"** cần đúng giá trị đã dùng khi khảo sát dự án của bạn:

- **Cách chính xác nhất:** mở lại file CAD khảo sát gốc — thường ghi rõ trong title block, ví dụ `"Hệ VN-2000, kinh tuyến trục 105°45', múi chiếu 3°"`. Nhập `105 45` hoặc `105.75` vào ô này (cả hai định dạng đều được công cụ tự nhận diện).
- Nếu không có sẵn, hỏi lại đơn vị khảo sát/trắc địa đã lập hồ sơ.
- Chỉ khi không còn cách nào khác mới tra theo bảng kinh tuyến trục chuẩn theo tỉnh (một vài ví dụ: Hà Nội 105°00′, TP.HCM 105°45′, Đà Nẵng 107°45′) — lưu ý bảng đã cập nhật lại sau đợt sáp nhập tỉnh thành 2024–2025.

Hệ số **k0** mặc định là `0.9999` (chuẩn VN2000 múi chiếu 3°) — chỉ đổi nếu bạn chắc chắn dự án dùng thông số khác.

---

## 🚀 4. QUY TRÌNH SỬ DỤNG

### Bước 1: Mở mặt bằng phù hợp
Mở view mặt bằng (khuyến nghị: mặt bằng Site / Tổng mặt bằng), nơi bạn có thể nhìn thấy toàn bộ khu đất cần lấy ảnh.

### Bước 2: Chạy công cụ và chọn vùng
Trên Ribbon: **WeBIM → Site Panel → VN2000 Map**. Con trỏ chuyển sang chế độ chọn vùng — kéo một hình chữ nhật bao quanh khu vực bạn muốn lấy ảnh vệ tinh (nên chọn rộng hơn ranh khu đất một chút để có bối cảnh xung quanh).

### Bước 3: Kiểm tra & cấu hình trong hộp thoại
Hộp thoại hiện lên với:
- **Vùng đã chọn (VN2000):** tọa độ Easting/Northing thật và kích thước vùng (m) — dùng để kiểm tra nhanh xem có đúng khu vực không (nếu con số quá vô lý, có thể dự án chưa Acquire Coordinates đúng).
- **Kinh tuyến trục / k0:** nhập đúng theo Bước 3 ở mục 3.
- **Độ phân giải ảnh (m/pixel):** mặc định 0.3m/pixel — giảm số này để ảnh nét hơn (nhưng ảnh nặng hơn, ESRI/Google có thể không có độ chi tiết thực tế đến mức đó ở vùng nông thôn).
- **Nguồn ảnh:** ESRI World Imagery (mặc định, miễn phí không cần đăng ký) hoặc Google Static Maps (cần tự tạo API Key trên Google Cloud Console và bật billing).
- **Tạo địa hình (Toposolid) từ DEM:** tick nếu muốn có luôn khối địa hình 3D cho vùng này (chỉ dùng cho bối cảnh/render — xem lưu ý ở mục 5).
- **Tạo nhà 3D hiện trạng (bao cảnh):** xem mục 5 bên dưới.

Bấm **"Tải & Tạo trong Revit"**.

### Bước 4: Chờ xử lý
Công cụ tải ảnh (và DEM nếu chọn) qua Internet — cần máy tính đang chạy Revit có kết nối mạng bình thường. Nếu tick DEM, quá trình có thể mất thêm vài chục giây do giới hạn tốc độ của server miễn phí OpenTopoData. Xong sẽ hiện thông báo kết quả.

---

## 🏙️ 5. TẠO NHÀ 3D HIỆN TRẠNG (BAO CẢNH)

Phần này dựng các công trình xung quanh thành **khối hộp đặc** (DirectShape, category *Generic Model*) đặt đúng vị trí thật, cùng hệ tọa độ với ảnh vệ tinh và địa hình vừa tạo — nên nhà, ảnh và địa hình luôn khớp nhau tuyệt đối.

### 5.1 Hai nguồn dữ liệu

**a) Tải tự động từ OpenStreetMap (khuyến nghị dùng trước)**
Không cần chuẩn bị gì — công cụ tự gọi Overpass API lấy toàn bộ công trình nằm trong đúng vùng bạn vừa khoanh. Chiều cao lấy theo thứ tự ưu tiên:

1. Tag `height` (mét) nếu người vẽ bản đồ đã nhập.
2. Tag `building:levels` (số tầng) × **"Chiều cao 1 tầng"** trong hộp thoại (mặc định 3.3 m).
3. Nếu không có gì: dùng **"Chiều cao mặc định"** (mặc định 9 m).

Chất lượng phụ thuộc mức độ chi tiết của OSM tại khu vực đó: khu trung tâm đô thị lớn thường đã có đủ footprint, vùng ven/nông thôn có thể còn trống.

**b) Từ file GeoJSON có sẵn**
Dùng khi bạn đã có dữ liệu tốt hơn OSM (Overture Maps, Google Open Buildings 2.5D, dữ liệu khảo sát...). Công cụ tự nhận diện hệ tọa độ trong file:

- Giá trị nhỏ (|x| ≤ 180, |y| ≤ 90) → hiểu là **WGS84 lon/lat**, sẽ tự đổi datum về VN2000 theo đúng cấu hình phía trên.
- Giá trị lớn → hiểu là **VN2000 Easting/Northing (mét)**, dùng thẳng. Nếu tọa độ trong file thực ra thuộc hệ khác (Web Mercator, UTM, VN2000 múi khác), công cụ sẽ phát hiện dữ liệu nằm quá xa vùng đã chọn và **hỏi lại trước khi tạo** — khi đó hãy chuyển file về đúng hệ trong QGIS.

Chiều cao đọc từ `properties`, ưu tiên các field `height` / `height_m` / `chieu_cao` / `mean_height`, sau đó tới `building:levels` / `so_tang`, cuối cùng mới dùng giá trị mặc định. Có thể thêm field `base_elevation` (mét) để nâng/hạ riêng từng nhà.

> 💡 **Cách tạo file GeoJSON có chiều cao:** lấy footprint từ OSM/Microsoft Building Footprints, chồng raster **Google Open Buildings 2.5D Temporal** (có phủ Việt Nam, kênh height ~4 m/pixel) rồi chạy **Raster → Zonal Statistics** trong QGIS, lưu giá trị *mean* vào field `height` trước khi xuất GeoJSON.

### 5.2 Các tùy chọn còn lại

| Tùy chọn | Ý nghĩa |
|---|---|
| **Cao độ chân nhà (m)** | Độ dịch cao độ đáy khối nhà **so với mặt bằng đang mở** (cùng mặt phẳng với ảnh vệ tinh vừa đặt). Để 0 là nhà nằm đúng mặt phẳng đó. Chỉ dùng khi không bám theo địa hình. |
| **Đặt chân nhà theo cao độ địa hình** | Dùng lại chính lưới điểm địa hình đã tạo (lấy điểm gần nhất với tâm mỗi nhà) — **không tốn thêm truy vấn mạng**. Chỉ có tác dụng khi bạn đồng thời tạo địa hình (DEM hoặc phẳng); nếu không tạo địa hình thì công cụ tự dùng mặt phẳng của mặt bằng đang mở. |
| **Giới hạn số nhà** | Chặn tình huống lỡ khoanh cả phường/quận làm nặng file. Vượt giới hạn thì công cụ cắt bớt và báo rõ còn bao nhiêu nhà chưa tạo. |
| **Group các nhà hiện trạng** | Gom toàn bộ khối nhà vào **một Group** để ẩn/hiện, di chuyển hay xóa cùng lúc. |

### 5.3 Về bước Group

Việc Group chạy trong **một giao dịch riêng, sau khi các khối nhà đã được tạo xong**: nếu phiên bản Revit của bạn từ chối group loại đối tượng này, các khối nhà **vẫn được giữ nguyên**, chỉ là không nằm trong Group — thông báo cuối sẽ nói rõ.

Dù Group thành công hay không, mọi khối nhà đều được ghi sẵn tham số **Comments = `VN2000 Map - Nha hien trang`**, nên bạn luôn có thể chọn lại cả nhóm bằng Filter/Selection theo tham số này.

---

## 🛡️ 6. LƯU Ý QUAN TRỌNG

- **Ảnh vệ tinh & DEM chỉ để làm bối cảnh/render**, không thay thế dữ liệu khảo sát thực tế cho chính khu đất công trình — Toposolid tạo từ DEM miễn phí có độ phân giải ~30m/pixel, không đủ chính xác cho thiết kế san nền kỹ thuật.
- **Chênh lệch cao độ (datum):** DEM toàn cầu tham chiếu theo geoid EGM96/EGM2008, trong khi cao độ chính thức VN dùng mốc Hòn Dấu — có thể lệch một khoảng nhất định. Nếu cần khớp chính xác, hiệu chỉnh lại dựa trên một điểm mốc cao độ thực tế đã biết.
- **ESRI/Google có thể giới hạn tần suất gọi hoặc thay đổi endpoint theo thời gian** — nếu công cụ báo lỗi tải ảnh, kiểm tra lại kết nối mạng, hoặc thử đổi sang nguồn còn lại trong hộp thoại.
- Ảnh sau khi tạo là một `ImageInstance` bình thường trong Revit — bạn vẫn có thể kéo grip để chỉnh tay nếu cần khớp tinh hơn với ranh khu đất.
- Nếu vùng chọn nằm ngoài phạm vi có ảnh chất lượng cao (vùng biển, khu vực hẻo lánh), ảnh trả về có thể mờ hoặc không có dữ liệu.
- **Nhà hiện trạng chỉ là khối hộp khái quát**: mỗi công trình là một khối đặc theo footprint, không chia tầng, không có mái dốc. Chiều cao từ OSM là số người dùng bản đồ tự nhập nên có thể sai lệch; dùng cho bao cảnh/che khuất/đổ bóng thì phù hợp, không dùng để đo đạc hay lập hồ sơ.
- Công cụ chỉ lấy **vành ngoài** của mỗi footprint (bỏ qua lỗ/sân trong). Một số công trình dạng relation multipolygon có vành ngoài bị cắt thành nhiều đoạn sẽ bị bỏ qua — số lượng này được báo trong thông báo kết quả.
- **Overpass API là dịch vụ cộng đồng miễn phí** và có giới hạn tần suất: nếu báo lỗi tải, chờ một lát rồi chạy lại (công cụ đã tự thử lần lượt 3 máy chủ khác nhau).

---

## ❓ 7. CÂU HỎI THƯỜNG GẶP

**Q1: Ảnh tải về bị lệch vị trí hoàn toàn so với công trình?**
Kiểm tra lại dự án đã Acquire Coordinates / chạy `Input locating` đúng cách chưa, và kinh tuyến trục nhập trong hộp thoại có đúng với dữ liệu khảo sát gốc không.

**Q2: Báo lỗi "Loi khi tai anh ve tinh"?**
Máy tính chạy Revit cần có kết nối Internet bình thường (không qua proxy đặc biệt). Thử mở lại công cụ và giảm độ phân giải ảnh (m/pixel) nếu vùng chọn quá lớn.

**Q3: Không thấy tùy chọn tạo Toposolid / báo lỗi khi tạo?**
Tính năng Toposolid yêu cầu Revit 2024 trở lên. Với Revit cũ hơn, chỉ dùng được phần tải ảnh vệ tinh.

**Q4: Muốn cắt bớt ảnh vệ tinh tránh trùng vị trí công trình chính?**
Sau khi ảnh đã được tạo, dùng công cụ **Sub-Divide** hoặc **Excavate/Cut Geometry** chuẩn của Revit trên Toposolid (nếu có tạo), hoặc đơn giản là xóa/che bằng khối công trình đã mô hình — công cụ này chỉ phụ trách khâu lấy dữ liệu về đúng vị trí, không tự động xử lý phần cắt riêng theo công trình.

**Q5: Chạy xong nhưng không thấy khối nhà nào?**
Thông báo kết quả sẽ ghi rõ số khối đã tạo. Nếu là 0: khu vực đó chưa có ai vẽ nhà trên OpenStreetMap — hãy thử chuyển sang nguồn file GeoJSON. Nếu có tạo nhưng không nhìn thấy trong view: kiểm tra Visibility/Graphics của view có đang tắt category **Generic Model** không, và view range/crop có bao phủ vùng đó không.

**Q6: Có nhà hiện trạng đè lên đúng vị trí khu đất của mình?**
Bình thường — OSM/GeoJSON có cả công trình cũ trên chính lô đất. Chọn khối đó rồi xóa; nếu đã Group thì vào chế độ Edit Group để xóa riêng, hoặc Ungroup trước.

**Q7: Chiều cao nhà trông sai/quá đều nhau?**
Nghĩa là dữ liệu nguồn thiếu chiều cao nên công cụ đang dùng giá trị mặc định cho phần lớn công trình. Cách khắc phục: chỉnh lại "Chiều cao mặc định"/"Chiều cao 1 tầng" cho sát thực tế khu vực, hoặc chuẩn bị file GeoJSON có field `height` như hướng dẫn ở mục 5.1b.

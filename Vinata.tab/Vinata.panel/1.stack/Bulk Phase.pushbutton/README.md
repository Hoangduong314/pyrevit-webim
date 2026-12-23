# Bulk Phase

Reload pyRevit → chọn nhiều đối tượng → Vinata > Bulk Phase → chọn Phase Created / Phase Demolished → xác nhận.

Tự duyệt thành viên group và nested group, không ungroup/regroup. Đối tượng không sửa được được bỏ qua; Output hiển thị ID, Category, tên, lý do và link chọn đối tượng. Sau khi chạy có thể chọn lại toàn bộ đối tượng bị bỏ qua/lỗi. Mỗi đối tượng có transaction riêng để lỗi không chặn đối tượng khác; thành công gộp một lần Undo. Hủy progress sẽ hoàn tác toàn bộ lượt chạy.

Giữ nguyên = không đổi; Không phá dỡ (None) = xóa phase phá dỡ. Chưa thử trực tiếp trong Revit; người dùng tự kiểm thử và báo lỗi. Nên lưu model trước khi chạy.

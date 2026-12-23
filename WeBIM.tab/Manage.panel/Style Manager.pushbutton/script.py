# -*- coding: utf-8 -*-
"""Style Manager - gộp Dim Style Manager và Text Style Manager vào một cửa sổ.

Cửa sổ gồm hai tab:
    - Tab "Dim Style"  : quản lý DimensionType (xem `dim_page.py`).
    - Tab "Text Style" : quản lý TextNoteType  (xem `text_page.py`).

Mỗi tab giữ nguyên toàn bộ chức năng của công cụ cũ (liệt kê kèm số lượng đang
dùng, thêm mới, nhân bản, xoá, purge, gộp - merge, gán nhanh và sửa trực tiếp
thông số trên bảng rồi ÁP DỤNG).

Control trong ui.xaml được đặt tiền tố `dim_` / `txt_` để hai tab không trùng
tên; các phương thức `dim_*` / `txt_*` bên dưới chỉ chuyển tiếp sự kiện sang
lớp trang tương ứng.
"""

__title__ = "Style\nManager"
__author__ = "WeBIM"

import os
import sys

_HERE = os.path.dirname(__file__)
if _HERE not in sys.path:
    sys.path.append(_HERE)

from pyrevit import forms, revit, DB

import dim_page
import text_page

doc = revit.doc


class StyleManagerWindow(forms.WPFWindow):
    """Cửa sổ chung chứa hai tab quản lý style."""

    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.dim = dim_page.DimStylePage(self)
        self.txt = text_page.TextStylePage(self)

    # -------------------------------------------------- chuyển tiếp sự kiện --
    # Dim Style
    def dim_tbSearch_TextChanged(self, sender, args):
        if getattr(self, "dim", None):
            self.dim.tbSearch_TextChanged(sender, args)

    def dim_cbStyleType_SelectionChanged(self, sender, args):
        if getattr(self, "dim", None):
            self.dim.cbStyleType_SelectionChanged(sender, args)

    def dim_btnCheckAll_Click(self, sender, args):
        self.dim.btnCheckAll_Click(sender, args)

    def dim_btnUncheckAll_Click(self, sender, args):
        self.dim.btnUncheckAll_Click(sender, args)

    def dim_btnNew_Click(self, sender, args):
        self.dim.btnNew_Click(sender, args)

    def dim_btnDuplicate_Click(self, sender, args):
        self.dim.btnDuplicate_Click(sender, args)

    def dim_btnDelete_Click(self, sender, args):
        self.dim.btnDelete_Click(sender, args)

    def dim_btnPurge_Click(self, sender, args):
        self.dim.btnPurge_Click(sender, args)

    def dim_btnMerge_Click(self, sender, args):
        self.dim.btnMerge_Click(sender, args)

    def dim_btnSelect_Click(self, sender, args):
        self.dim.btnSelect_Click(sender, args)

    def dim_btnRefresh_Click(self, sender, args):
        self.dim.btnRefresh_Click(sender, args)

    def dim_btnBulkColor_Click(self, sender, args):
        self.dim.btnBulkColor_Click(sender, args)

    def dim_btnBulkApply_Click(self, sender, args):
        self.dim.btnBulkApply_Click(sender, args)

    def dim_btnApply_Click(self, sender, args):
        self.dim.btnApply_Click(sender, args)

    # Text Style
    def txt_tbSearch_TextChanged(self, sender, args):
        if getattr(self, "txt", None):
            self.txt.tbSearch_TextChanged(sender, args)

    def txt_chkRow_Click(self, sender, args):
        self.txt.chkRow_Click(sender, args)

    def txt_dgStyles_PreviewKeyDown(self, sender, args):
        if getattr(self, "txt", None):
            self.txt.dgStyles_PreviewKeyDown(sender, args)

    def txt_btnCheckAll_Click(self, sender, args):
        self.txt.btnCheckAll_Click(sender, args)

    def txt_btnUncheckAll_Click(self, sender, args):
        self.txt.btnUncheckAll_Click(sender, args)

    def txt_btnNew_Click(self, sender, args):
        self.txt.btnNew_Click(sender, args)

    def txt_btnDuplicate_Click(self, sender, args):
        self.txt.btnDuplicate_Click(sender, args)

    def txt_btnDelete_Click(self, sender, args):
        self.txt.btnDelete_Click(sender, args)

    def txt_btnPurge_Click(self, sender, args):
        self.txt.btnPurge_Click(sender, args)

    def txt_btnMerge_Click(self, sender, args):
        self.txt.btnMerge_Click(sender, args)

    def txt_btnSelect_Click(self, sender, args):
        self.txt.btnSelect_Click(sender, args)

    def txt_btnRefresh_Click(self, sender, args):
        self.txt.btnRefresh_Click(sender, args)

    def txt_btnBulkColor_Click(self, sender, args):
        self.txt.btnBulkColor_Click(sender, args)

    def txt_btnBulkApply_Click(self, sender, args):
        self.txt.btnBulkApply_Click(sender, args)

    def txt_btnApply_Click(self, sender, args):
        self.txt.btnApply_Click(sender, args)

    # ------------------------------------------------------------- chung ----
    def btnClose_Click(self, sender, args):
        self.Close()


def main():
    has_dim = DB.FilteredElementCollector(doc).OfClass(DB.DimensionType)\
                .FirstElement() is not None
    has_text = DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType)\
                 .FirstElement() is not None
    if not has_dim and not has_text:
        forms.alert(u"Không tìm thấy Dim Style hay Text Style nào trong dự án.",
                    exitscript=True)
    StyleManagerWindow('ui.xaml').ShowDialog()


if __name__ == '__main__':
    main()

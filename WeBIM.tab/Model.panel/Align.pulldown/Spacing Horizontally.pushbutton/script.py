# -*- coding: utf-8 -*-
__title__ = "Spacing Horizontally"
__doc__ = u"Đặt khoảng cách chính xác (mm) theo phương ngang giữa các vật thể (tính từ vật thể bên trái nhất)."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_spacing("horizontal")

# -*- coding: utf-8 -*-
__title__ = "Spacing Vertically"
__doc__ = u"Đặt khoảng cách chính xác (mm) theo phương dọc giữa các vật thể (tính từ vật thể dưới cùng)."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_spacing("vertical")

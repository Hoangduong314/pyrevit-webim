# -*- coding: utf-8 -*-
__title__ = "Distribute Horizontally"
__doc__ = u"Phân bổ đều khoảng cách theo phương ngang giữa các vật thể được chọn (cần ít nhất 3 vật thể)."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_distribute("horizontal")

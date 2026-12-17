# -*- coding: utf-8 -*-
__title__ = "Align Center"
__doc__ = u"Căn giữa theo phương ngang (Horizontal Center) các vật thể được chọn trong View hiện hành."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_align("center")

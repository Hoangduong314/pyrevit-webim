# -*- coding: utf-8 -*-
__title__ = "Align Left"
__doc__ = u"Căn lề trái các vật thể được chọn theo vật thể nằm ngoài cùng bên trái trong View hiện hành."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_align("left")

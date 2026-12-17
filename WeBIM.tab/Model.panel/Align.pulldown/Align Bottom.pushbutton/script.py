# -*- coding: utf-8 -*-
__title__ = "Align Bottom"
__doc__ = u"Căn lề dưới các vật thể được chọn theo vật thể nằm thấp nhất trong View hiện hành."

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import align_lib

if __name__ == "__main__":
    align_lib.run_align("bottom")

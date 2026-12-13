"""Print every text OCR finds on a saved screenshot, with its device-pixel centre.

usage: ocrprobe.py IMAGE [X Y W H]
"""
import sys
import cv2, numpy as np
sys.path.insert(0, "src")
from gamepilot.engine import Engine

img = cv2.imdecode(np.fromfile(sys.argv[1], np.uint8), cv2.IMREAD_COLOR)
roi = tuple(map(int, sys.argv[2:6])) if len(sys.argv) >= 6 else (0, 0, img.shape[1], img.shape[0])
e = Engine("cherry_tale")
for text, x, y in e.ocr_boxes(roi, frame=img):
    print(f"{x:5} {y:5}  {text}")
print("ocr_text:", e.ocr_text(roi, frame=img))

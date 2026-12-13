"""Print what the OCR reads on the tablet, with device-pixel centres.

usage: findtext.py [needle] [--tap] [--roi X Y W H] [--shot PATH]

Without --tap it only lists the text boxes it found. With --tap it taps the
centre of the first box containing `needle` (exact spelling not required), which
is a safer way to hit a button than guessing its coordinates.
"""
import sys

import cv2

from gamepilot.device.adb import Device
from gamepilot.engine import ROOT, Engine

args = sys.argv[1:]
shot = str(ROOT / "runs" / "_findtext.png")
roi = None
if "--shot" in args:
    i = args.index("--shot"); shot = args[i + 1]; del args[i:i + 2]
if "--roi" in args:
    i = args.index("--roi"); roi = tuple(int(v) for v in args[i + 1:i + 5]); del args[i:i + 5]
do_tap = "--tap" in args
if do_tap:
    args.remove("--tap")
needle = args[0] if args else None

d = Device.from_config(); d.connect()
frame = d.screenshot()
cv2.imwrite(shot, frame)

eng = Engine("rise_of_eros")
x, y, w, h = roi if roi else (0, 0, frame.shape[1], frame.shape[0])
boxes = eng.ocr_boxes((x, y, w, h), frame)
for text, cx, cy in boxes:
    print(f"{cx:5d} {cy:5d}  {text}")
print(f"({len(boxes)} boxes, screenshot {shot})")

if do_tap:
    hit = [(t, cx, cy) for t, cx, cy in boxes if needle and needle in t]
    if not hit:
        raise SystemExit(f"没有找到包含「{needle}」的文字")
    text, cx, cy = hit[0]
    print(f"tap {cx} {cy}  <- {text}")
    d.tap(cx, cy)

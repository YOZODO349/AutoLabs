"""Check the live picture: start the stream, wait for a still screen, compare with a plain screenshot.

usage: python tools/stream_check.py [seconds]
Prints frames received, how old the newest one is, and how much it differs from `screencap`
(mean absolute difference per pixel; a few units = video compression, large = stale or broken picture).
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from gamepilot.device.adb import Device
from gamepilot.device.stream import ScreenStream

secs = float(sys.argv[1]) if len(sys.argv) > 1 else 6
d = Device.from_config(Path(__file__).resolve().parents[1] / "config" / "device.yaml")
print("connect:", d.connect())
d.wake()
s = ScreenStream(d.serial, d.width, d.height, bit_rate=4_000_000, max_fps=d.stream_fps)
t = time.time()
s.start()
print(f"first picture after {time.time() - t:.1f}s")
time.sleep(secs)
img, age = s.latest()
shot = d.screenshot()
print(f"frames={s.frames} newest is {age:.1f}s old, size={img.shape[1]}x{img.shape[0]}")
if img.shape == shot.shape:
    print(f"difference from screenshot: {np.abs(img.astype(int) - shot.astype(int)).mean():.2f}")
out = Path(__file__).resolve().parents[1] / "runs" / "stream_check.jpg"
cv2.imwrite(str(out), img)
print("saved", out)
s.stop()

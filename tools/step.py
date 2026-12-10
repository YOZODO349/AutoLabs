"""Manual stepping tool: do one action on the tablet, then save what the screen shows.

usage: step.py [tap X Y | swipe X1 Y1 X2 Y2 [MS] | back | start PKG | none] [--wait S]
Coordinates are real device pixels (2560x1600). Saves full-size PNG + a 1280-wide preview.
"""
import sys, time, glob
import cv2
from gamepilot.device.adb import Device

args = sys.argv[1:]
wait = 2.0
if "--wait" in args:
    i = args.index("--wait"); wait = float(args[i + 1]); del args[i:i + 2]
d = Device.from_config(); d.connect()
act = args[0] if args else "none"
if act == "tap": print("tapped", d.tap(int(args[1]), int(args[2])))
elif act == "swipe": d.swipe(*map(int, args[1:5]), *(map(int, args[5:6])))
elif act == "back": d.back()
elif act == "start": d.start_app(args[1])
time.sleep(wait)
img = d.screenshot()
n = len(glob.glob("recon/live/*_full.png"))
cv2.imwrite(f"recon/live/{n:03d}_full.png", img)
cv2.imwrite(f"recon/live/pv_{n:03d}.jpg", cv2.resize(img, (1280, 800), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])
print(f"saved recon/live/pv_{n:03d}.jpg  fg={d.foreground_package()}")

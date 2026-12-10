"""Do one action on the tablet, then save what the screen shows (needs the panel server running).

usage: look.py [tap X Y | swipe X1 Y1 X2 Y2 | back | none] [--wait S]   (device pixels)
"""
import glob, sys, time, urllib.request
import cv2, numpy as np
from gamepilot.device.adb import Device

args = sys.argv[1:]; wait = 2.0
if "--wait" in args:
    i = args.index("--wait"); wait = float(args[i + 1]); del args[i:i + 2]
d = Device.from_config(); d.connect()
act = args[0] if args else "none"
if act == "tap": print("tapped", d.tap(int(args[1]), int(args[2]), jitter=False))
elif act == "swipe": d.swipe(*map(int, args[1:5]))
elif act == "back": d.back()
time.sleep(wait)
urllib.request.urlopen("http://127.0.0.1:47820/api/state").read()      # keeps the preview stream alive
png = urllib.request.urlopen("http://127.0.0.1:47820/api/frame.png").read()
img = cv2.imdecode(np.frombuffer(png, np.uint8), 1)
n = len(glob.glob("recon/live/st_*.png"))
cv2.imwrite(f"recon/live/st_{n:03d}.png", img)
cv2.imwrite(f"recon/live/sv_{n:03d}.jpg", cv2.resize(img, (1024, 640), interpolation=cv2.INTER_AREA))
print(f"recon/live/sv_{n:03d}.jpg")

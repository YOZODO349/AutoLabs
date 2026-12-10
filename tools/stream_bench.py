"""Compare the video stream against plain screenshots: speed, delay and picture quality."""
import time
import cv2, numpy as np
from gamepilot.device.adb import Device
from gamepilot.device.stream import ScreenStream

d = Device.from_config(); d.connect()
print("foreground:", d.foreground_package())
t = time.perf_counter(); png = d.screenshot(); t_png = time.perf_counter() - t
h, w = png.shape[:2]
print(f"screenshot: {t_png:.2f}s  {w}x{h}")

s = ScreenStream(d.serial, w, h)
t = time.perf_counter(); s.start(); print(f"stream start: {time.perf_counter()-t:.2f}s")
time.sleep(2)
n0 = s.frames; time.sleep(5); print(f"frames in 5s while idle: {s.frames-n0}")

# delay: pull the notification shade down / up and time until the picture changes
def wait_change(ref, limit=5):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit:
        f, _ = s.latest()
        if np.mean(cv2.absdiff(f, ref)) > 4: return time.perf_counter() - t0
        time.sleep(0.01)
    return None
delays = []
for cmd in ["cmd statusbar expand-notifications", "cmd statusbar collapse"] * 3:
    ref, _ = s.latest(); t0 = time.perf_counter(); d.shell(cmd); cmd_s = time.perf_counter() - t0
    c = wait_change(ref, 5); delays.append(c)
    time.sleep(1.5)
print("action -> visible in stream (s, includes sending the command):", [None if x is None else round(x + 0, 2) for x in delays])

# quality: same still screen, stream frame vs lossless screenshot
time.sleep(2)
png = d.screenshot(); f, age = s.latest()
cv2.imwrite("recon/live/bench_png.png", png); cv2.imwrite("recon/live/bench_stream.png", f)
print(f"frame age {age:.1f}s, PSNR vs screenshot: {cv2.PSNR(png, f):.1f} dB, mean abs diff {np.mean(cv2.absdiff(png, f)):.2f}")
rng = np.random.default_rng(0); scores = []
for _ in range(40):
    x = int(rng.integers(0, w - 200)); y = int(rng.integers(0, h - 80)); tpl = png[y:y+80, x:x+200]
    if tpl.std() < 12: continue
    r = cv2.matchTemplate(f[max(0,y-20):y+100, max(0,x-20):x+220], tpl, cv2.TM_CCOEFF_NORMED); scores.append(float(r.max()))
print(f"template match of {len(scores)} random patches: min {min(scores):.3f}  median {np.median(scores):.3f}")
print("stream alive:", s.alive()); s.stop()

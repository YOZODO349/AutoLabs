"""Run some segments of one game right here, without the panel, printing the log as it goes.

usage: python tools/run_once.py <pack> <segment> [<segment> ...] [--config config/xxx.yaml] [--label 文字]
e.g.   python tools/run_once.py rise_of_eros boot dispatch
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from gamepilot.engine import Engine

args = sys.argv[1:]
config, label = ROOT / "config" / "device.yaml", "手动"
for flag in ("--config", "--label"):
    if flag in args:
        i = args.index(flag)
        value = args[i + 1]
        del args[i:i + 2]
        if flag == "--config":
            config = Path(value)
        else:
            label = value
if len(args) < 2:
    sys.exit(__doc__)
e = Engine(args[0], config)
e.start(args[1:], label=label)
seen = 0
while True:
    alive = e.running()
    snap = e.snapshot()
    lines = snap["log"]
    for line in lines[seen:]:
        print(line["t"], f'[{line["level"]}]', line["text"], flush=True)
    seen = len(lines)
    if not alive:
        break
    time.sleep(1)
print("结果：", snap["message"], "|", "，".join(f'{s["name"]}={s["status"]}' for s in snap["segments"] if s["status"] != "off"))
print("目录：", e.run_dir)
sys.exit(0 if snap["status"] == "done" else 1)

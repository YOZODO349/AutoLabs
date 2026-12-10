"""Run inside Termux (on the tablet): pack the Python runtime the engine needs into one tar.

The phone app runs that runtime as the shell user (started through Shizuku) from
/data/local/tmp/gamepilot/usr, so Termux itself is not needed there. Termux binaries
look for their libraries in /data/data/com.termux/files/usr/lib; the app points
LD_LIBRARY_PATH at the unpacked lib/ instead.

Output: ~/gp-runtime.tar.gz with usr/bin/python3, usr/lib/<closure of needed .so>,
usr/lib/python3.X (stdlib + the engine's site-packages, no dev tools, no tests).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

PREFIX = Path(os.environ["PREFIX"])
LIB = PREFIX / "lib"
PY = f"python{sys.version_info.major}.{sys.version_info.minor}"
STDLIB = LIB / PY
SITE = STDLIB / "site-packages"
DROP_SITE = re.compile(r"^(pip|setuptools|Cython|_pytest|pytest|pygments|wheel|pyximport|_distutils_hack"
                       r"|distutils-precedence\.pth|py\.py|pluggy|iniconfig)([-_.].*)?$", re.I)
DROP_STD = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "pydoc_data", "config-3.14-aarch64-linux-android"}
SYSTEM = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libandroid.so", "libEGL.so", "libGLESv2.so",
          "libGLESv3.so", "libvulkan.so", "libmediandk.so", "libOpenSLES.so", "libjnigraphics.so",
          "libnativewindow.so", "libcamera2ndk.so", "libbinder_ndk.so", "libsync.so"}


def needed(path: Path) -> list[str]:
    out = subprocess.run(["readelf", "-d", str(path)], capture_output=True, text=True).stdout
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", out)


def is_elf(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def main() -> None:
    files: list[tuple[Path, str]] = []          # (source, name inside the tar)
    py_bin = (PREFIX / "bin" / PY).resolve()
    files.append((py_bin, "usr/bin/python3"))

    def keep_std(p: Path) -> bool:
        rel = p.relative_to(STDLIB).parts
        if rel[0] in DROP_STD or "__pycache__" in rel:
            return False
        if rel[0] == "site-packages":
            if len(rel) > 1 and DROP_SITE.match(rel[1]):
                return False
            if any(part in ("tests", "test", "testing") for part in rel[2:-1]):
                return False
        return True

    elves = [py_bin]
    for p in STDLIB.rglob("*"):
        if p.is_file() and keep_std(p):
            files.append((p, f"usr/lib/{PY}/{p.relative_to(STDLIB).as_posix()}"))
            if p.suffix == ".so" or ".so." in p.name:
                elves.append(p)

    # every library the interpreter and the extension modules load, from Termux's lib/
    seen: set[str] = set()
    queue = list(elves)
    while queue:
        for name in needed(queue.pop()):
            if name in seen or name in SYSTEM:
                continue
            seen.add(name)
            src = LIB / name
            if not src.exists():
                hits = list(SITE.rglob(name))     # wheels that ship their own libs next to the module
                if hits:
                    queue.append(hits[0])
                    continue
                print("not found (assumed system):", name)
                continue
            real = src.resolve()
            files.append((real, f"usr/lib/{name}"))
            queue.append(real)

    out = Path.home() / "gp-runtime.tar.gz"
    with tarfile.open(out, "w:gz", compresslevel=6) as tar:
        for src, arc in files:
            info = tar.gettarinfo(str(src), arc)
            if is_elf(src):
                info.mode |= 0o755
            with open(src, "rb") as f:
                tar.addfile(info, f)
    print(f"{out}: {len(files)} files, {len(seen)} libs, {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()

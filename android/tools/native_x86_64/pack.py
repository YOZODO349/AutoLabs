import io
import os
import re
import sys
import tarfile

from elftools.elf.elffile import ELFFile

from unpack import D

SYSTEM = set(
    "libc.so libm.so libdl.so liblog.so libandroid.so libEGL.so libGLESv2.so libGLESv3.so libvulkan.so libmediandk.so libOpenSLES.so libjnigraphics.so libnativewindow.so libcamera2ndk.so libbinder_ndk.so libsync.so".split()
)
py = "lib/python3.14/"
sp = py + "site-packages/"


def name(p):
    return re.sub(r"\.(cpython.+|abi3)\.so$", ".so", p)


def keep(n):
    parts = n.split("/")
    return not (
        "__pycache__" in parts
        or n.endswith((".pyc", ".pyo"))
        or any(p in ("tests", "testing", "test") for p in parts[2:-1])
        or parts[2] in ("turtledemo", "idlelib", "tkinter", "ensurepip", "lib2to3", "pydoc_data")
        or parts[2].startswith("config-3.14-")
    )


def needed(p):
    with p.open("rb") as f:
        elf = ELFFile(f)
        if elf["e_machine"] != "EM_X86_64":
            raise RuntimeError("Wrong ABI " + str(p))
        return [tag.needed for tag in elf.get_section_by_name(".dynamic").iter_tags("DT_NEEDED")]


def build(orig, out):
    files = {"bin/python3": D / "bin/python3.14"}
    for p in (D / py).rglob("*"):
        n = p.relative_to(D).as_posix()
        if p.is_file() and keep(n):
            files[n] = p
    arm_ext = set()
    with tarfile.open(orig) as t:
        for m in t:
            n = m.name.removeprefix("usr/")
            if not n.startswith(sp) or not m.isfile():
                continue
            if n.endswith(".so"):
                arm_ext.add(name(n))
                continue
            if n.split("/")[3] in ("cv2", "PIL", "numpy", "onnxruntime", "pydantic_core") or n in files:
                continue
            b = t.extractfile(m).read()
            if b[:4] == b"\x7fELF" or n.endswith((".pyc", ".pyo")):
                raise ValueError(n)
            files[n] = b
    exts = {name(n) for n in files if n.startswith(sp) and n.endswith(".so")}
    if arm_ext - exts:
        raise RuntimeError("Missing modules " + str(arm_ext - exts))
    queue = [k for k in files if k.endswith(".so") or k == "bin/python3"]
    missing = set()
    checked = []
    while queue:
        k = queue.pop()
        checked.append(k)
        for dep in needed(files[k]):
            rel = "lib/" + dep
            if dep in SYSTEM or rel in files:
                continue
            if not (D / rel).is_file():
                missing.add((dep, k))
                continue
            files[rel] = D / rel
            queue.append(rel)
    print("ELFs", len(checked), "site modules", len(exts), "missing", sorted(missing)[:20], flush=True)
    if missing:
        raise ValueError(len(missing))
    if "--check" in sys.argv:
        return
    with tarfile.open(out, "w:gz", format=tarfile.GNU_FORMAT, compresslevel=3) as target:
        for n, data in sorted(files.items()):
            b = data if isinstance(data, bytes) else data.read_bytes()
            if b[:4] == b"\x7fELF" and n not in checked:
                raise RuntimeError("unverified ELF " + n)
            ti = tarfile.TarInfo("usr/" + n)
            ti.mode = 0o755 if n in checked else 0o644
            ti.size = len(b)
            target.addfile(ti, io.BytesIO(b))
    print("runtime", len(files), os.path.getsize(out))


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2])

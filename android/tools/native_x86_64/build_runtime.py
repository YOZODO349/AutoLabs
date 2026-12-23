"""Rebuild the x86_64 Android runtime in an isolated work directory on Windows."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def digest(file):
    with file.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
        return h.hexdigest()


def download(item):
    url, sha = item["url"], item["sha256"]
    if not url.startswith("https://"):
        raise ValueError(url)
    name = url.rsplit("/", 1)[-1].replace(":", "_")
    if "\\" in name or name in ("", ".", ".."):
        raise ValueError(name)
    dest = Path("deb") / name if name.endswith(".deb") else Path(name)
    if not dest.exists() or digest(dest) != sha:
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url, timeout=90) as response, tmp.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        if digest(tmp) != sha:
            raise ValueError(f"checksum mismatch: {name}")
        tmp.replace(dest)
    return dest


def extract_source(archive):
    with tarfile.open(archive) as t:
        for member in t:
            if not member.isfile():
                continue
            path = Path(member.name)
            if (
                not path.parts
                or path.parts[0] != archive.name[:-7]
                or path.drive
                or ".." in path.parts
                or ":" in member.name
            ):
                raise ValueError(member.name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as dest:
                shutil.copyfileobj(t.extractfile(member), dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="Fresh directory (not the source tree)")
    parser.add_argument("--base", type=Path, default=HERE.parents[1] / "app/src/main/assets/runtime.tar.gz")
    parser.add_argument("--out", type=Path, default=HERE.parents[1] / "runtime/gp-runtime-x86_64.tar.gz")
    args = parser.parse_args()
    base, out = args.base.resolve(), args.out.resolve()
    if base == out:
        parser.error("Use a separate output for x86_64")
    lock = json.loads((HERE / "dependencies.json").read_text(encoding="utf-8"))
    if digest(base) != lock["base_sha256"]:
        parser.error("Expected the ARM64 0.1.13 runtime for matching pure Python files and OCR models")
    if not os.environ.get("ANDROID_NDK_HOME"):
        parser.error("Set ANDROID_NDK_HOME to the Android NDK r28c directory")
    args.work.mkdir(parents=True, exist_ok=True)
    os.chdir(args.work)
    if Path("prefix").exists():
        parser.error("Use a fresh build directory")
    Path("deb").mkdir(exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        inputs = list(pool.map(download, lock["files"]))
    # Only unpack the locked packages, even when reusing a partial download cache.
    if (
        set(Path("deb").glob("*.deb")) - {p for p in inputs if p.suffix == ".deb"}
        or len(list(Path().glob("*.whl"))) != 1
    ):
        parser.error("Unexpected archives in the work directory")
    for p in inputs:
        if p.name.endswith(".tar.gz"):
            extract_source(p)
    for tool in ["unpack.py", "cross.py", "pack.py"]:
        params = [str(base), "runtime.tar.gz"] if tool == "pack.py" else []
        subprocess.run([sys.executable, str(HERE / tool), *params], check=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    shutil.copyfile("runtime.tar.gz", tmp)
    tmp.replace(out)
    print(out, digest(out))


if __name__ == "__main__":
    main()

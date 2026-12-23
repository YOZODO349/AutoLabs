import concurrent.futures as cf
import io
import os
import posixpath
import shutil
import tarfile
import zipfile
from pathlib import Path

D = Path("prefix")
site = D / "lib/python3.14/site-packages"


def untar_data(deb):
    with deb.open("rb") as f:
        assert f.read(8) == b"!<arch>\n"
        while h := f.read(60):
            size = int(h[48:58])
            name = h[:16].strip().rstrip(b"/")
            if name.startswith(b"data.tar."):
                return tarfile.open(fileobj=io.BytesIO(f.read(size)), mode="r|*")
            f.seek(size + size % 2, 1)
    raise ValueError(deb)


def wanted(n):
    if n.startswith(
        (
            "lib/python3.14/",
            "bin/python3.14",
            "include/python3.14/",
            "include/geos_c.h",
            "include/geos/export.h",
            "include/libav",
            "include/libsw",
            "include/libpostproc",
            "include/x86_64-linux-android/",
        )
    ):
        return True
    return n.startswith("lib/") and n.count("/") == 1 and ".so" in n


def extract(deb):
    links = {}
    with untar_data(deb) as tf:
        for m in tf:
            n = m.name.removeprefix("./").removeprefix("data/data/com.termux/files/usr/")
            if chr(92) in n or not wanted(n) or ".." in n.split("/") or ":" in n or m.isdir():
                continue
            path = D / n
            if m.issym() or m.islnk():
                link = m.linkname
                if "data/data/com.termux/files/usr/" in link:
                    link = link.split("data/data/com.termux/files/usr/")[-1]
                else:
                    link = posixpath.normpath(posixpath.join(posixpath.dirname(n), link))
                if not wanted(link) or ".." in link.split("/"):
                    continue
                links[n] = link
                continue
            if m.isfile():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("wb") as f:
                    shutil.copyfileobj(tf.extractfile(m), f)
    return links


if __name__ == "__main__":
    with cf.ThreadPoolExecutor(4) as ex:
        links = {k: v for l in ex.map(extract, Path("deb").glob("*.deb")) for k, v in l.items()}
    for n, link in links.items():
        for _ in range(8):
            if link not in links:
                break
            link = links[link]
        dest, src = D / n, D / link
        if src.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                os.link(src, dest)
        else:
            print("missing", n, link)
    with zipfile.ZipFile(next(Path().glob("pydantic_core-*.whl"))) as wh:
        wh.extractall(site)
    print("files", sum(1 for f in D.rglob("*") if f.is_file()), "links", len(links))

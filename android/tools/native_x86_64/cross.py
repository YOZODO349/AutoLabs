import concurrent.futures as cf
import os
import subprocess
import sys
from pathlib import Path

from unpack import D, site

ndk = Path(os.environ["ANDROID_NDK_HOME"]) / "toolchains/llvm/prebuilt/windows-x86_64/bin"
lib = D / "lib"
clip = Path("pyclipper-1.4.0/src")
shape = Path("shapely-2.1.2")
av = Path("av-19.0.2/src")
flags = [
    "--target=x86_64-linux-android30",
    "-shared",
    "-fPIC",
    "-O2",
    "-Wl,-z,max-page-size=16384",
    "-Wl,-z,defs",
    "-Wl,--as-needed",
    "-Wl,--strip-all",
    "-Wno-deprecated-declarations",
    "-Iprefix/include/python3.14",
    "-Iprefix/include",
    "-Lprefix/lib",
    "-I" + str(site / "numpy/_core/include"),
    "-I" + str(shape / "src"),
    "-I" + str(clip),
]


def cython(p, cpp=False):
    out = p.with_suffix(".cpp" if cpp else ".c")
    if not out.exists():
        from Cython.Compiler.Main import compile

        result = compile(str(p), cplus=cpp, language_level=3, include_path=[str(shape), str(clip)])
        if result.num_errors:
            raise RuntimeError(p)
    return out


def build(job):
    out, src, extra = job
    dest = site / (out + ".cpython-314-x86_64-linux-android.so")
    if dest.is_file():
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ndk / ("clang++.exe" if src[0].suffix == ".cpp" else "clang.exe"),
        *flags,
        *src,
        "-lpython3.14",
        *extra,
        "-lm",
        "-ldl",
        "-o",
        dest,
    ]
    t = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if t.returncode:
        print("FAIL", out, t.stderr[:1200], flush=True)
        return False
    print("ok", out, flush=True)
    return True


if __name__ == "__main__":
    jobs = []
    for src in sorted((av / "av").rglob("*.c")):
        if src.name == "loudnorm_impl.c":
            continue
        files = [src]
        if src.name == "loudnorm.c":
            files.append(src.with_name("loudnorm_impl.c"))
        jobs.append(
            (
                src.relative_to(av).with_suffix("").as_posix(),
                files,
                [
                    "-lavdevice",
                    "-lavformat",
                    "-lavcodec",
                    "-lavfilter",
                    "-lavutil",
                    "-lswscale",
                    "-lswresample",
                ],
            )
        )
    jobs.append(
        (
            "pyclipper/_pyclipper",
            [cython(clip / "pyclipper/_pyclipper.pyx", True), clip / "clipper.cpp"],
            ["-std=c++17", "-lc++_shared"],
        )
    )
    jobs.append(("shapely/lib", sorted((shape / "src").glob("*.c")), ["-lgeos_c"]))
    for f in ["_geometry_helpers", "_geos"]:
        jobs.append(("shapely/" + f, [cython(shape / "shapely" / (f + ".pyx"))], ["-lgeos_c"]))
    with cf.ThreadPoolExecutor(3) as ex:
        ok = list(ex.map(build, jobs))
    print(sum(ok), "of", len(jobs))
    if not all(ok):
        sys.exit(1)

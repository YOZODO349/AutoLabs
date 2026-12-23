"""Generate a static `version.json` manifest from a built Release APK.

Usage:
    uv run python tools/make_version_json.py path/to/AutoLabs-0.1.1-arm64.apk \
        --code 2 --version 0.1.1 \
        --url https://example.com/releases/AutoLabs-0.1.1-arm64.apk \
        --page https://github.com/owner/repo/releases/tag/v0.1.1 \
        --notes "更新内容..." \
        -o version.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(apk: Path, code: int, version: str, url: str, page: str = "", notes: str = "",
                   released_at: str = "") -> dict:
    return {
        "version_code": code,
        "version_name": version.strip().lstrip("vV"),
        "released_at": released_at or dt.date.today().isoformat(),
        "notes": notes.strip(),
        "download_url": url.strip(),
        "page_url": (page or url).strip(),
        "sha256": sha256_file(apk),
        "size": apk.stat().st_size,
    }


def add_x86_64(data: dict, apk: Path, url: str) -> None:
    """Preserve top-level ARM fields for older clients."""
    if not url.startswith("https://") or not apk.is_file():
        raise ValueError("x86_64 requires an APK and an HTTPS URL")
    data["apks"] = {
        "arm64-v8a": {k: data[k] for k in ("download_url", "sha256", "size")},
        "x86_64": {"download_url": url, "sha256": sha256_file(apk), "size": apk.stat().st_size},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate static version.json for AutoLabs APK updates.")
    ap.add_argument("apk", type=Path, help="Path to the signed release APK")
    ap.add_argument("--code", type=int, required=True, help="Android versionCode (strictly increasing integer)")
    ap.add_argument("--version", required=True, help="Display versionName (e.g. 0.1.1)")
    ap.add_argument("--url", required=True, help="HTTPS direct download URL for the APK")
    ap.add_argument("--x86-apk", type=Path)
    ap.add_argument("--x86-url")
    ap.add_argument("--page", default="", help="Optional HTTPS release page URL")
    ap.add_argument("--notes", default="", help="Release notes text")
    ap.add_argument("--notes-file", type=Path, help="Read release notes from a UTF-8 text file")
    ap.add_argument("--date", default="", help="Release date YYYY-MM-DD (default: today)")
    ap.add_argument("-o", "--out", type=Path, default=Path("version.json"), help="Output JSON path")
    args = ap.parse_args()

    notes = args.notes
    if args.notes_file:
        notes = args.notes_file.read_text(encoding="utf-8")
    data = build_manifest(args.apk, args.code, args.version, args.url, args.page, notes, args.date)
    if bool(args.x86_apk) != bool(args.x86_url):
        ap.error("--x86-apk and --x86-url must be supplied together")
    if args.x86_apk:
        add_x86_64(data, args.x86_apk, args.x86_url)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} (v{data['version_name']} code={data['version_code']} size={data['size']} sha256={data['sha256'][:12]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

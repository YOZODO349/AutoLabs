"""把一个游戏包目录打成应用内下载用的发布件：zip + 发布说明（面板「安装游戏」查的就是它，见 src/gamepilot/packs.py）。

用法：uv run python tools/make_pack_release.py <游戏包目录> <包 id> <owner/repo> [输出目录] [--min-app N]
  <包 id>     公开的目录名，如 cherry_tale
  --min-app   这一版游戏包至少要哪个应用 versionCode（不能低于 flow.yaml 的 min_app）
产出 <输出目录>/AutoLabs-pack-<id>-<版本>.zip、pack.json（应用先读它）和 release-notes-<id>-<版本>.md；每个游戏包用自己的输出目录
（pack.json 的名字是固定的）。然后在游戏包仓库发布（tag＝v<版本>，别标 prerelease，zip 和 pack.json 都要传）：
  gh release create v<版本> <zip> pack.json --title "<名字> <版本>" --notes-file <md>
版本号＝changelog.yaml 最上面一条；zip 里只放引擎要用的：flow.yaml、tasks.py、templates.yaml、changelog.yaml、templates/、art/。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from gamepilot import daily, packs      # noqa: E402

FILES = ("flow.yaml", "tasks.py", "templates.yaml", "changelog.yaml")
DIRS = ("templates", "art")
PARTS = {"added": "新增", "improved": "优化", "fixed": "修复"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("pack_id")
    ap.add_argument("repo", help="游戏包的 GitHub 仓库 owner/repo")
    ap.add_argument("out", type=Path, nargs="?", default=Path("."))
    ap.add_argument("--min-app", type=int, default=0)
    a = ap.parse_args()
    if not packs.ID_RE.fullmatch(a.pack_id):
        raise SystemExit("包 id 只能是小写字母、数字、下划线")
    flow = yaml.safe_load((a.folder / "flow.yaml").read_text(encoding="utf-8"))
    a.min_app = max(a.min_app, int(flow.get("min_app", 0)))
    log = daily.read_changelog(a.folder / "changelog.yaml")
    if not log:
        raise SystemExit("changelog.yaml 里没有版本")
    ver, name = log[0]["version"], flow.get("title") or flow["game"]
    members = [a.folder / n for n in FILES] + sorted(f for d in DIRS for f in (a.folder / d).rglob("*") if f.is_file() and "__pycache__" not in f.parts)
    a.out.mkdir(parents=True, exist_ok=True)
    zip_path = a.out / f"AutoLabs-pack-{a.pack_id}-{ver}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in members:
            info = zipfile.ZipInfo(f.relative_to(a.folder).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))    # 同样的内容打出同样的 zip
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            zf.writestr(info, f.read_bytes())
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    packs._check_zip(zip_path, {"package": flow["package"], "version": ver})
    notes = "\n".join(
        [f"## {name} {ver}", ""]
        + [line for k, title in PARTS.items() if log[0][k] for line in [f"**{title}**", *[f"- {x}" for x in log[0][k]], ""]]
        + ["---", f"pack_id: {a.pack_id}", f"name: {name}", f"package: {flow['package']}", f"color: {(flow.get('cart') or {}).get('color', '')}",
           f"min_app: {a.min_app}", "", f"`{zip_path.name}` SHA-256: `{sha}`", ""])
    md = a.out / f"release-notes-{a.pack_id}-{ver}.md"
    md.write_text(notes, encoding="utf-8", newline="\n")
    entry = {"id": a.pack_id, "name": name, "package": flow["package"], "color": (flow.get("cart") or {}).get("color", ""), "version": ver,
             "min_app": a.min_app, "url": f"https://github.com/{a.repo}/releases/download/v{ver}/{zip_path.name}", "sha256": sha,
             "size": zip_path.stat().st_size}
    packs.parse_asset(entry, a.repo)
    (a.out / "pack.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{zip_path}  {zip_path.stat().st_size} bytes\nsha256 {sha}\n{md}\n{a.out / 'pack.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

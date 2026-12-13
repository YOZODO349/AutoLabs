"""Fetch a player's fault report from GitHub Issues and unpack it for fixing (user 2026-12-13: reports are GitHub
issues with the fault zip attached).

    uv run python tools/fault_issue.py              # list open 故障 issues
    uv run python tools/fault_issue.py 12           # download issue #12's zip(s) into runs/issues/12/ and summarise

Needs `gh` logged in. Nothing is posted back; replying / closing is done by hand (see AGENTS.md「故障报告」).
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "YOZODO349/AutoLabs"
ZIP_RE = re.compile(r"https://github\.com/(?:user-attachments/files|[\w.-]+/[\w.-]+/files)/[^\s)\"'>]+?\.zip")


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def download(url: str) -> bytes:
    token = gh("auth", "token").strip()
    req = urllib.request.Request(url, headers={"Authorization": f"token {token}", "User-Agent": "AutoLabs-triage"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def summary(folder: Path) -> None:
    rep = folder / "report.json"
    if rep.is_file():
        d = json.loads(rep.read_text(encoding="utf-8"))
        print(f"  版本 {d.get('app_version')} · 游戏 {d.get('game')} ({d.get('pack')}, 指纹 {d.get('pack_hash') or '-'})"
              f" · {d.get('device') or '-'} Android {d.get('android') or '-'} · {d.get('label')} {d.get('status')}")
    for f in sorted(folder.glob("fault_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        print(f"  故障 {d.get('time')} {d.get('segment')} · {d.get('step')}：{d.get('reason')}")
        print(f"    截图 {f.with_suffix('.png')}")
    print(f"  日志 {folder / 'run.log'}")


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(gh("issue", "list", "-R", REPO, "--label", "故障", "--state", "open", "-L", "50") or "没有打开的故障 issue")
        return 0
    n = re.sub(r"\D", "", args[0].rsplit("/", 1)[-1])
    issue = json.loads(gh("issue", "view", n, "-R", REPO, "--json", "title,body,comments,author,url"))
    texts = [issue["body"], *(c["body"] for c in issue["comments"])]
    urls = list(dict.fromkeys(u for t in texts for u in ZIP_RE.findall(t or "")))
    print(f"#{n} {issue['title']}  ({issue['author']['login']})\n{issue['url']}")
    if not urls:
        print("这个 issue 里没有找到 zip 附件；回复让玩家把「下载/AutoLabs/」里的 AutoLabs-fault-*.zip 拖进来")
        return 1
    for url in urls:
        data = download(url)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if any(p.startswith("/") or ".." in Path(p).parts for p in names):
                print(f"跳过可疑的压缩包 {url}")
                continue
            run = re.search(r"\d{8}_\d{6}", url.rsplit("/", 1)[-1])
            out = ROOT / "runs" / "issues" / n / (run.group(0) if run else str(len(urls)))
            out.mkdir(parents=True, exist_ok=True)
            z.extractall(out)
        print(f"\n解到 {out}（{len(names)} 个文件）")
        summary(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

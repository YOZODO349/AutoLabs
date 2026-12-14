"""游戏包放在哪、应用内下载 / 更新（用户 2026-12-13 提出，12-14 做）。

两处目录：
  packs/<包>/      APK 自带的（覆盖安装时整个换掉）
  packs_dl/<包>/   应用内下载的（覆盖安装不动它）
同一个游戏两处都有时用版本号大的；版本号＝包里 changelog.yaml 最上面一条的 version。别处一律经 pack_dir() / flow_files() 找包，
不直接拼 packs/。

官方游戏包从哪查（config/update.yaml）：
  pack_manifest_url   可选，一份 JSON：{"packs": [{id, name, package, color, version, min_app, url, sha256, size}]}
  pack_repos          GitHub 仓库列表，每个查最新一次发布：先取附件 pack.json（清单里的一条，releases/latest/download/pack.json），
                      取不到再问接口 releases/latest：tag＝版本号，附件里的 zip＝游戏包，
                      正文里写 pack_id / name / package / color / min_app 和带文件名的 SHA-256（都由 tools/make_pack_release.py 生成）
游戏包是以引擎身份运行的代码：只认配置里写的仓库、只走 HTTPS、SHA-256 对不上不装，包里的安装包名、版本号要和发布的一致。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

import yaml

from . import daily
from . import updater

ROOT = Path(__file__).resolve().parents[2]
NEED = ("flow.yaml", "tasks.py", "templates.yaml")
ID_RE = re.compile(r"[a-z][a-z0-9_]{1,39}")
FIELD_RE = re.compile(r"^\W*(pack_id|name|package|color|min_app)\s*[:：]\s*`?([^`\r\n]+?)`?\s*$", re.M)
MAX_ZIP = 40 * 1024 * 1024
MAX_UNPACKED = 120 * 1024 * 1024
MAX_FILES = 2000


class PackError(Exception):
    """装不了，原因是写给玩家看的。"""


def version(folder: Path) -> str:
    log = daily.read_changelog(folder / "changelog.yaml")
    return log[0]["version"] if log else ""


def newer(a: str, b: str) -> bool:
    """a 比 b 新。"""
    return updater.is_newer(0, b or "0", 0, a or "0")


def _whole(folder: Path) -> bool:
    return all((folder / n).is_file() for n in NEED)


def pack_dir(pack: str, root: Path = ROOT) -> Path:
    own, dl = root / "packs" / pack, root / "packs_dl" / pack
    if _whole(dl) and (not (own / "flow.yaml").is_file() or newer(version(dl), version(own))):
        return dl
    return own


def pack_ids(root: Path = ROOT) -> list[str]:
    ids = {f.parent.name for f in (root / "packs").glob("*/flow.yaml")}
    ids |= {f.parent.name for f in (root / "packs_dl").glob("*/flow.yaml") if _whole(f.parent)}
    return sorted(i for i in ids if not i.startswith("."))


def flow_files(root: Path = ROOT) -> list[Path]:
    """每个游戏现在用的那份 flow.yaml（目录名＝包 id）。"""
    return [pack_dir(p, root) / "flow.yaml" for p in pack_ids(root)]


def installed(root: Path = ROOT) -> list[dict]:
    out = []
    for f in flow_files(root):
        try:
            cfg = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        out.append({"id": f.parent.name, "name": cfg.get("title") or cfg.get("game") or f.parent.name,
                    "package": str(cfg.get("package") or ""), "cart": cfg.get("cart") or {},
                    "version": version(f.parent), "downloaded": f.parent.parent.name == "packs_dl"})
    return out


# ---- 查官方游戏包 ----
def _entry(d: dict) -> dict:
    pid = str(d.get("id") or d.get("pack_id") or "").strip()
    ver = str(d.get("version") or "").strip().lstrip("vV")
    url = str(d.get("url") or d.get("download_url") or "").strip()
    sha = updater._clean_sha256(str(d.get("sha256") or ""))
    if not ID_RE.fullmatch(pid) or not updater.parse_semver(ver):
        raise ValueError("游戏包清单缺少 id 或版本号")
    if not updater.allowed_url(url) or not sha:
        raise ValueError(f"{pid}：缺少 HTTPS 下载地址或 SHA-256")
    color = str(d.get("color") or "").strip()
    try:
        min_app = max(0, int(d.get("min_app") or 0))
    except (TypeError, ValueError):
        min_app = 0
    return {"id": pid, "name": str(d.get("name") or pid).strip()[:60], "package": str(d.get("package") or "").strip(),
            "color": color if re.fullmatch(r"#[0-9a-fA-F]{3,8}", color) else "", "version": ver, "min_app": min_app,
            "url": url, "sha256": sha, "size": max(0, int(d.get("size") or 0))}


def parse_manifest(data: dict) -> list[dict]:
    rows = data.get("packs") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("游戏包清单格式不对")
    return [_entry(r) for r in rows if isinstance(r, dict)]


def parse_release(data: dict, repo: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError("GitHub Release 数据格式不对")
    body = str(data.get("body") or "")
    fields = {k: v.strip() for k, v in FIELD_RE.findall(body)}
    asset = next((a for a in data.get("assets") or [] if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".zip")), None)
    if not asset:
        raise ValueError("这次发布里没有游戏包 zip")
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(f"https://github.com/{repo}/releases/download/"):
        raise ValueError("下载地址不在这个仓库的发布里")
    sha = updater._clean_sha256(str(asset.get("digest") or "")) or updater._sha_from_body(body, str(asset.get("name") or ""))
    return _entry({"id": fields.get("pack_id"), "name": fields.get("name"), "package": fields.get("package"), "color": fields.get("color"),
                   "min_app": fields.get("min_app"), "version": str(data.get("tag_name") or ""), "url": url, "sha256": sha,
                   "size": asset.get("size")})


def parse_asset(data: dict, repo: str) -> dict:
    """发布附件里的 pack.json：和清单里的一条一样，下载地址必须在这个仓库的发布里。"""
    e = _entry(data if isinstance(data, dict) else {})
    if not e["url"].startswith(f"https://github.com/{repo}/releases/download/"):
        raise ValueError("下载地址不在这个仓库的发布里")
    return e


def download(url: str, dst: Path, timeout_s: float = 30.0) -> None:
    if not updater.allowed_url(url):
        raise PackError("只允许 HTTPS 下载地址")
    req = urllib.request.Request(url, headers={"User-Agent": "AutoLabs-Updater", "Accept": "application/octet-stream"})
    got = 0
    with urllib.request.urlopen(req, timeout=timeout_s, context=updater._ssl_context()) as resp, open(dst, "wb") as f:
        while chunk := resp.read(256 * 1024):
            got += len(chunk)
            if got > MAX_ZIP:
                raise PackError("游戏包太大，不像是正常的包")
            f.write(chunk)


def _unpack(zip_path: Path, dst: Path) -> None:
    """解到 dst；zip 里所有文件在同一个顶层目录下时去掉那一层。不认绝对路径、..、链接。"""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise PackError("下载的文件不是 zip") from None
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos or len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise PackError("游戏包的内容不对（空的、文件太多或太大）")
        names = [i.filename.replace("\\", "/") for i in infos]
        tops = {n.split("/", 1)[0] for n in names}
        strip = len(tops.pop()) + 1 if len(tops) == 1 and all("/" in n for n in names) and "flow.yaml" not in names else 0
        for info, name in zip(infos, names):
            rel = name[strip:]
            parts = rel.split("/")
            if not rel or name.startswith("/") or ":" in rel or any(p in ("", ".", "..") for p in parts) or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise PackError("游戏包里有不该有的路径")
            out = dst.joinpath(*parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)


def _check(folder: Path, want: dict) -> None:
    if not _whole(folder):
        raise PackError("游戏包不完整（缺 flow.yaml / tasks.py / templates.yaml）")
    try:
        flow = yaml.safe_load((folder / "flow.yaml").read_text(encoding="utf-8"))
        yaml.safe_load((folder / "templates.yaml").read_text(encoding="utf-8"))
        compile((folder / "tasks.py").read_text(encoding="utf-8"), "tasks.py", "exec")
    except (OSError, ValueError, SyntaxError, yaml.YAMLError):
        raise PackError("游戏包里的文件读不了") from None
    if not isinstance(flow, dict) or not flow.get("game") or not flow.get("package"):
        raise PackError("游戏包的 flow.yaml 不对")
    if want.get("package") and flow["package"] != want["package"]:
        raise PackError("游戏包和发布信息里写的不是同一个游戏")
    if version(folder) != want["version"]:
        raise PackError("游戏包里的版本号和发布的不一致")


class PackManager:
    def __init__(self, root: Path = ROOT, fetcher: Callable = updater.fetch_json, downloader: Callable = download):
        self.root, self.fetcher, self.downloader = root, fetcher, downloader
        self._lock = threading.Lock()
        self._busy = threading.Lock()          # 一次只装一个
        self._checking = False
        self._updates: int | None = None
        self._state = {"status": "idle", "error": "", "remote": [], "checked_at": 0.0}
        try:
            d = json.loads(self._state_file.read_text(encoding="utf-8"))
            self._state.update({k: d[k] for k in self._state if k in d})
        except (OSError, ValueError, TypeError):
            pass

    @property
    def _state_file(self) -> Path:
        return self.root / "config" / "packs_state.json"

    def _save(self) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
            tmp.replace(self._state_file)
        except OSError:
            pass

    def _config(self) -> dict:
        cfg = updater.load_config(self.root)
        repos = cfg.get("pack_repos")
        cfg["pack_repos"] = [str(r).strip().strip("/") for r in repos if str(r).strip()] if isinstance(repos, list) else []
        cfg["pack_manifest_url"] = str(cfg.get("pack_manifest_url") or "").strip()
        return cfg

    def configured(self) -> bool:
        cfg = self._config()
        return bool(cfg["pack_manifest_url"] or cfg["pack_repos"])

    # ---- 列表 ----
    def listing(self, app_code: int = 0) -> dict:
        """已装的和官方有的并成一张表。同一个游戏按安装包名认（私有树和公开包的目录名不一样），再按 id。"""
        with self._lock:
            st = dict(self._state)
            checking = self._checking
        local = installed(self.root)
        rows, used = [], set()
        for r in st["remote"] if isinstance(st["remote"], list) else []:
            mine = next((g for g in local if r.get("package") and g["package"] == r["package"]), None) \
                or next((g for g in local if g["id"] == r["id"]), None)
            row = {"id": mine["id"] if mine else r["id"], "remote_id": r["id"], "name": mine["name"] if mine else r["name"],
                   "cart": mine["cart"] if mine else {"color": r.get("color") or ""}, "has_art": bool(mine),
                   "installed": mine["version"] if mine else "", "downloaded": bool(mine and mine["downloaded"]),
                   "latest": r["version"], "size": r.get("size") or 0, "action": "", "needs_app": False}
            if not mine or newer(r["version"], mine["version"]):
                row["needs_app"] = bool(app_code and int(r.get("min_app") or 0) > app_code)
                row["action"] = "install" if not mine else "update"
            if mine:
                used.add(mine["id"])
            rows.append(row)
        rows += [{"id": g["id"], "remote_id": "", "name": g["name"], "cart": g["cart"], "has_art": True, "installed": g["version"],
                  "downloaded": g["downloaded"], "latest": "", "size": 0, "action": "", "needs_app": False}
                 for g in local if g["id"] not in used]
        rows.sort(key=lambda x: (not x["installed"], x["name"].lower()))
        self._updates = sum(1 for x in rows if x["action"] == "update" and not x["needs_app"])
        configured = self.configured()
        return {"packs": rows, "configured": configured, "checking": checking, "status": st["status"] if configured else "unconfigured",
                "error": st["error"] if configured else "", "checked_at": st["checked_at"] if configured else 0.0}

    def updates(self) -> int:
        """已装的游戏包里有几个能更新（面板每秒都问：只在查过、装过之后重算）。"""
        if self._updates is None:
            self.listing(updater.current_version(self.root)["version_code"])
        return self._updates or 0

    # ---- 查 ----
    def is_stale(self) -> bool:
        cfg = self._config()
        if not (cfg["pack_manifest_url"] or cfg["pack_repos"]):
            return False
        with self._lock:
            at, status = float(self._state.get("checked_at") or 0.0), self._state.get("status")
        return time.time() - at >= (cfg["check_interval_hours"] * 3600 if status == "ok" and at else 300)

    def check_async_if_stale(self) -> None:
        if not self.is_stale():
            return
        with self._lock:
            if self._checking:
                return
            self._checking = True
        threading.Thread(target=self._run_check, daemon=True).start()

    def check(self, force: bool = False) -> None:
        if not self.configured() or not (force or self.is_stale()):
            return
        with self._lock:
            if self._checking:
                return
            self._checking = True
        self._run_check()

    def _run_check(self) -> None:
        cfg = self._config()
        found: list[dict] | None = None
        errors: list[str] = []
        try:
            if cfg["pack_manifest_url"]:
                try:
                    found = parse_manifest(self.fetcher(cfg["pack_manifest_url"], cfg["timeout_s"], None))
                except Exception as e:
                    errors.append(f"清单源：{updater.UpdateManager._short_err(e)}")
            if found is None and cfg["pack_repos"]:
                got = []
                for repo in cfg["pack_repos"]:
                    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                        errors.append(f"{repo}：仓库名格式不对")
                        continue
                    try:        # 先取发布附件里的 pack.json（不占 GitHub 接口每小时 60 次的额度，共用出口的网络常被限），不行再问接口
                        try:
                            got.append(parse_asset(self.fetcher(f"https://github.com/{repo}/releases/latest/download/pack.json", cfg["timeout_s"], None), repo))
                        except Exception:
                            raw = self.fetcher(f"https://api.github.com/repos/{repo}/releases/latest", cfg["timeout_s"],
                                               {"Accept": "application/vnd.github+json"})
                            got.append(parse_release(raw, repo))
                    except Exception as e:
                        errors.append(f"{repo.split('/')[-1]}：{updater.UpdateManager._short_err(e)}")
                if got or not errors:
                    found = got
            with self._lock:
                self._state["checked_at"] = time.time()
                if found is not None:
                    self._state.update(status="ok", error="；".join(errors), remote=found)
                else:
                    self._state.update(status="error", error="；".join(errors) or "无法连接更新源")
                self._save()
            self._updates = None
        finally:
            with self._lock:
                self._checking = False

    # ---- 装 ----
    def install(self, remote_id: str, app_code: int = 0, verify: Callable[[str], None] | None = None) -> dict:
        """下载、校验、换上。verify(包 id)：换上之后试着用一次，抛异常就退回原来的。返回 {id, name, version, fresh}。"""
        with self._lock:
            want = next((dict(r) for r in self._state["remote"] if r.get("id") == remote_id), None)
        if not want:
            raise PackError("没有这个游戏包，先检查更新")
        if app_code and want["min_app"] > app_code:
            raise PackError("这个游戏包要新版应用才能用，先更新应用")
        if not self._busy.acquire(blocking=False):
            raise PackError("正在安装别的游戏包")
        try:
            local = installed(self.root)
            mine = next((g for g in local if want["package"] and g["package"] == want["package"]), None) \
                or next((g for g in local if g["id"] == want["id"]), None)
            if mine and not newer(want["version"], mine["version"]):
                raise PackError("已经是最新的")
            pid = mine["id"] if mine else want["id"]
            home = self.root / "packs_dl"
            new, old, target, zip_path = home / f".new-{pid}", home / f".old-{pid}", home / pid, home / f".{pid}.zip"
            for p in (new, old):
                shutil.rmtree(p, ignore_errors=True)
            new.mkdir(parents=True)
            try:
                try:
                    self.downloader(want["url"], zip_path)
                except PackError:
                    raise
                except Exception as e:
                    raise PackError(f"下载失败：{updater.UpdateManager._short_err(e)}") from None
                h = hashlib.sha256()
                with open(zip_path, "rb") as f:
                    while chunk := f.read(1 << 20):
                        h.update(chunk)
                if h.hexdigest() != want["sha256"]:
                    raise PackError("下载的文件校验不过（SHA-256 对不上），没有安装")
                _unpack(zip_path, new)
                _check(new, want)
                had = target.exists()
                try:
                    if had:
                        target.rename(old)
                    new.rename(target)
                except OSError:
                    if had and old.exists() and not target.exists():
                        old.rename(target)
                    raise PackError("换不上新的游戏包（文件被占用），稍后再试") from None
                try:
                    if pack_dir(pid, self.root) != target:
                        raise PackError("装上了但没生效")
                    if verify:
                        verify(pid)
                except Exception as e:
                    shutil.rmtree(target, ignore_errors=True)
                    if had:
                        old.rename(target)
                    raise e if isinstance(e, PackError) else PackError(f"新的游戏包用不了，已退回原来的（{e.__class__.__name__}）") from None
            finally:
                for p in (new, old):
                    shutil.rmtree(p, ignore_errors=True)
                zip_path.unlink(missing_ok=True)
            self._updates = None
            return {"id": pid, "name": mine["name"] if mine else want["name"], "version": want["version"], "fresh": not mine}
        finally:
            self._busy.release()


def _check_zip(zip_path: Path, want: dict) -> None:
    """发布前自查（tools/make_pack_release.py）：这个 zip 应用装不装得上。"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        _unpack(zip_path, Path(tmp))
        _check(Path(tmp), want)

"""Version check for Route A (APK updates): auto-check on a cooldown, let the user decide.

Supports two feed sources configured in `config/update.yaml` (or env vars):
  1. Primary: a static HTTPS `version.json` (fast in mainland China: R2 / OSS / own server / Mirror).
  2. Fallback: GitHub Releases API (`owner/repo` -> `/releases/latest`).
When neither is configured, checks are skipped cleanly without network traffic or errors.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

import yaml

SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
VC_BODY_RE = re.compile(r"(?:version_?code|版本号代码)\s*[:=：]\s*(\d+)", re.I)
SEMVER_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$")


def allowed_url(url: str) -> bool:
    s = (url or "").strip()
    if s.startswith("https://"):
        return len(s) > 8
    return s.startswith(("http://127.0.0.1:", "http://localhost:"))


def _clean_sha256(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s.startswith("sha256:"):
        s = s[7:].strip()
    return s if re.fullmatch(r"[0-9a-f]{64}", s) else ""


def parse_semver(ver: str) -> tuple[tuple[int, ...], int, tuple[tuple[int, int | str], ...]] | None:
    m = SEMVER_RE.match((ver or "").strip())
    if not m:
        return None
    nums = tuple(int(x) for x in m.group(1).split("."))
    pre_raw = m.group(2)
    if not pre_raw:
        return (nums, 1, ())
    pre = tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in pre_raw.split("."))
    return (nums, 0, pre)


def _pad_nums(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)), b + (0,) * (n - len(b))


def is_newer(cur_code: int, cur_name: str, rem_code: int, rem_name: str) -> bool:
    if cur_code > 0 and rem_code > 0:
        return rem_code > cur_code
    pa, pb = parse_semver(cur_name), parse_semver(rem_name)
    if pa and pb:
        na, nb = _pad_nums(pa[0], pb[0])
        return (nb, pb[1], pb[2]) > (na, pa[1], pa[2])
    return bool(rem_name and cur_name and rem_name.strip() != cur_name.strip())


def current_version(root: Path, override: dict | None = None) -> dict:
    code, name, abi = 0, "", "arm64-v8a"
    meta = root / ".apk_meta.json"
    if meta.is_file():
        try:
            d = json.loads(meta.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                d = {}
            code = int(d.get("version_code") or 0)
            name = str(d.get("version_name") or "").strip()
            abi = str(d.get("abi") or abi).strip() or abi
        except (OSError, ValueError, TypeError):
            pass
    if not name:
        pyproj = root / "pyproject.toml"
        if pyproj.is_file():
            try:
                m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pyproj.read_text(encoding="utf-8"))
                if m:
                    name = m.group(1).strip()
            except OSError:
                pass
    if not name:
        name = "0.1.0"
    if override:
        if int(override.get("version_code") or 0) > 0:
            code = int(override["version_code"])
        if str(override.get("version_name") or "").strip():
            name = str(override["version_name"]).strip()
        if str(override.get("abi") or "").strip():
            abi = str(override["abi"]).strip()
    return {"version_code": code, "version_name": name, "abi": abi}


def load_config(root: Path) -> dict:
    cfg = {"manifest_url": "", "github_repo": "", "check_interval_hours": 6.0, "timeout_s": 4.0}
    for rel, loader in (("config/update.yaml", yaml.safe_load), ("config/update.json", json.loads)):
        p = root / rel
        if p.is_file():
            try:
                d = loader(p.read_text(encoding="utf-8")) or {}
                if isinstance(d, dict):
                    cfg.update({k: v for k, v in d.items() if v is not None})
            except (OSError, ValueError, yaml.YAMLError):
                pass
    for key, names in (("manifest_url", "UPDATE_URL"), ("github_repo", "GITHUB_REPO")):
        for prefix in ("AUTOLAB", "YOAUTO", "EROAUTO"):      # 旧名也认
            if os.environ.get(f"{prefix}_{names}") is not None:
                cfg[key] = os.environ[f"{prefix}_{names}"]
                break
    cfg["manifest_url"] = str(cfg.get("manifest_url") or "").strip()
    cfg["github_repo"] = str(cfg.get("github_repo") or "").strip().strip("/")
    try:
        cfg["check_interval_hours"] = max(0.1, float(cfg.get("check_interval_hours", 6.0)))
    except (ValueError, TypeError):
        cfg["check_interval_hours"] = 6.0
    try:
        cfg["timeout_s"] = min(15.0, max(1.0, float(cfg.get("timeout_s", 4.0))))
    except (ValueError, TypeError):
        cfg["timeout_s"] = 4.0
    return cfg


class MissingAbi(ValueError):
    """A valid release exists, but does not ship an engine for this device."""


def _apk_abi(name: str) -> str:
    name = urllib.parse.unquote(name).lower().split("?", 1)[0].rsplit("/", 1)[-1]
    for token, abi in ((r"x86[_-]64", "x86_64"), (r"arm64(?:-v8a)?|aarch64", "arm64-v8a"),
                       (r"x86|armeabi|armv7", "unsupported"), ("universal", "universal")):
        if re.search(rf"(?<![a-z0-9])(?:{token})(?![a-z0-9])", name):
            return abi
    return ""


def parse_manifest(data: dict, abi: str = "arm64-v8a") -> dict:
    if not isinstance(data, dict):
        raise ValueError("版本清单格式不对")
    code = int(data.get("version_code") or data.get("versionCode") or 0)
    name = str(data.get("version_name") or data.get("versionName") or data.get("version") or "").strip().lstrip("vV")
    if not name and code <= 0:
        raise ValueError("版本清单缺少版本号")

    dl_url = str(data.get("download_url") or data.get("downloadUrl") or data.get("url") or "").strip()
    sha = _clean_sha256(str(data.get("sha256") or ""))
    size = int(data.get("size") or 0)
    apks = data.get("apks")
    if isinstance(apks, dict) and apks:
        pick = apks.get(abi) or apks.get("universal")
        if not isinstance(pick, dict):
            raise MissingAbi(f"该版本暂未提供 {abi} 安装包")
        dl_url = str(pick.get("download_url") or pick.get("url") or "").strip()
        sha = _clean_sha256(str(pick.get("sha256") or ""))
        size = int(pick.get("size") or 0)
        if not allowed_url(dl_url):
            raise ValueError(f"{abi} 安装包缺少有效地址")
    elif abi != "arm64-v8a" and _apk_abi(dl_url) not in (abi, "universal"):
        raise MissingAbi(f"该版本暂未提供 {abi} 安装包")
    if _apk_abi(dl_url) not in ("", abi, "universal"):
        raise ValueError(f"安装包与 {abi} 不匹配")

    page_url = str(data.get("page_url") or data.get("pageUrl") or "").strip()
    if dl_url and not allowed_url(dl_url):
        dl_url = ""
    if page_url and not allowed_url(page_url):
        page_url = ""
    if not dl_url and not page_url:
        raise ValueError("版本清单缺少有效的 HTTPS 下载地址")

    return {
        "version_code": code,
        "version_name": name or str(code),
        "notes": str(data.get("notes") or data.get("changelog") or "").strip(),
        "released_at": str(data.get("released_at") or data.get("releasedAt") or "").strip(),
        "download_url": dl_url,
        "page_url": page_url or dl_url,
        "sha256": sha,
        "size": max(0, size),
    }


def _pick_github_apk(assets: list, abi: str) -> dict | None:
    apks = [a for a in assets if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".apk")]
    if not apks:
        return None
    for key in (abi.lower(), "universal", ""):
        if not key and abi != "arm64-v8a":
            continue  # Only legacy ARM builds shipped without an ABI label.
        for a in apks:
            if _apk_abi(str(a["name"])) == key:
                return a
    raise MissingAbi(f"该版本暂未提供 {abi} 安装包")


def _sha_from_body(body: str, asset_name: str) -> str:
    if not body:
        return ""
    if asset_name:
        for line in body.splitlines():
            if asset_name in line:
                m = SHA256_RE.search(line)
                if m:
                    return m.group(1).lower()
    m = re.search(r"sha-?256\s*[:=：]?\s*`?([0-9a-fA-F]{64})`?", body, re.I)
    return m.group(1).lower() if m else ""


def parse_github_release(data: dict, abi: str = "arm64-v8a") -> dict:
    if not isinstance(data, dict):
        raise ValueError("GitHub Release 数据格式不对")
    tag = str(data.get("tag_name") or "").strip()
    name = tag.lstrip("vV")
    if not name:
        raise ValueError("GitHub Release 缺少版本号")
    body = str(data.get("body") or "").strip()
    m_vc = VC_BODY_RE.search(body)
    code = int(m_vc.group(1)) if m_vc else 0
    asset = _pick_github_apk(data.get("assets") or [], abi)
    dl_url = str(asset.get("browser_download_url") or "").strip() if asset else ""
    size = int(asset.get("size") or 0) if asset else 0
    sha = _clean_sha256(str(asset.get("digest") or "")) if asset else ""
    if not sha and asset:
        asset_name = str(asset.get("name") or "")
        multiple = sum(isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".apk")
                       for a in data.get("assets") or []) > 1
        # An unlabelled checksum in older release notes refers to the original ARM build.
        legacy = abi == "arm64-v8a" and not any(".apk" in s.lower() and SHA256_RE.search(s)
                                               for s in body.splitlines())
        lines = body if (not multiple and ".apk" not in body.lower()) or legacy else "\n".join(s for s in body.splitlines() if asset_name in s)
        sha = _sha_from_body(lines, asset_name)
    page_url = str(data.get("html_url") or "").strip()
    if dl_url and not allowed_url(dl_url):
        dl_url = ""
    if page_url and not allowed_url(page_url):
        page_url = ""
    if not dl_url and not page_url:
        raise ValueError("GitHub Release 没有可用的下载地址")
    pub = str(data.get("published_at") or "").strip()
    return {
        "version_code": code,
        "version_name": name,
        "notes": body,
        "released_at": pub[:10] if len(pub) >= 10 else pub,
        "download_url": dl_url,
        "page_url": page_url or dl_url,
        "sha256": sha,
        "size": max(0, size),
    }


# 手机上的 Python 是从 Termux 搬来的，不带根证书，HTTPS 一律 CERTIFICATE_VERIFY_FAILED（2026-12-13 平板全新安装实测）。
# 找不到默认证书时读系统的根证书目录；系统里的文件名是旧式哈希，OpenSSL 3 按目录查不到，所以整包读进来。
ANDROID_CA_DIRS = ("/apex/com.android.conscrypt/cacerts", "/system/etc/security/cacerts")
PEM_RE = re.compile(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)
_ctx: ssl.SSLContext | None = None


def _ssl_context() -> ssl.SSLContext:
    global _ctx
    if _ctx is None:
        ctx = ssl.create_default_context()
        paths = ssl.get_default_verify_paths()
        if not (paths.cafile and os.path.isfile(paths.cafile)) and not (paths.capath and os.path.isdir(paths.capath)):
            for d in ANDROID_CA_DIRS:
                if os.path.isdir(d):
                    pems = [m for f in sorted(Path(d).iterdir()) for m in PEM_RE.findall(f.read_text("ascii", "ignore"))]
                    if pems:
                        ctx.load_verify_locations(cadata="\n".join(pems))
                        break
        _ctx = ctx
    return _ctx


def fetch_json(url: str, timeout_s: float, headers: dict[str, str] | None = None) -> dict:
    if not allowed_url(url):
        raise ValueError("只允许 HTTPS 更新地址")
    hdrs = {"User-Agent": "AutoLabs-Updater", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout_s, context=_ssl_context()) as resp:
        return json.loads(resp.read(512 * 1024).decode("utf-8"))


class UpdateManager:
    def __init__(self, root: Path, fetcher: Callable[[str, float, dict[str, str] | None], dict] = fetch_json):
        self.root = root
        self.fetcher = fetcher
        self._lock = threading.RLock()  # check() can return snapshot() while another check is running
        self._checking = False
        self._state = self._load_state()

    @property
    def _state_file(self) -> Path:
        return self.root / "config" / "update_state.json"

    def _load_state(self) -> dict:
        base = {"status": "idle", "error": "", "source": "", "latest": None, "checked_at": 0.0,
                "ignored_version": "", "checked_abi": "arm64-v8a"}
        if self._state_file.is_file():
            try:
                d = json.loads(self._state_file.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    base.update({k: d[k] for k in base if k in d})
            except (OSError, ValueError):
                pass
        return base

    def _save_state(self) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._state_file)
        except OSError:
            pass

    def _configured(self, cfg: dict) -> bool:
        return bool(cfg["manifest_url"] or cfg["github_repo"])

    def snapshot(self, cur_override: dict | None = None) -> dict:
        cfg = load_config(self.root)
        cur = current_version(self.root, cur_override)
        configured = self._configured(cfg)
        with self._lock:
            st = dict(self._state)
            checking = self._checking
        latest = st.get("latest") if st["status"] == "ok" and isinstance(st.get("latest"), dict) else None
        if checking or (latest and latest.get("abi", "arm64-v8a") != cur["abi"]):
            latest = None
        repo = cfg["github_repo"]
        has_update = bool(latest) and is_newer(
            cur["version_code"], cur["version_name"],
            int(latest.get("version_code") or 0), str(latest.get("version_name") or ""),
        )
        ign_ver = str(st.get("ignored_version") or "").strip()
        latest_key = str(latest.get("version_name") or latest.get("version_code") or "") if latest else ""
        ignored = bool(has_update and ign_ver and ign_ver == latest_key)
        status = st["status"] if configured else "unconfigured"
        if configured and cur["abi"] != st["checked_abi"]:
            status = "idle"
        if checking and configured:
            status = "checking"
        return {
            "configured": configured,
            "release_page": f"https://github.com/{repo}/releases/latest" if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) else "",
            "checking": checking,
            "status": status,
            "error": st["error"] if status == "error" else "",
            "source": st["source"] if configured else "",
            "current": cur,
            "latest": latest if configured else None,
            "has_update": has_update if configured else False,
            "ignored": ignored if configured else False,
            "ignored_version": ign_ver,
            "checked_at": st["checked_at"] if configured else 0.0,
        }

    def is_stale(self, cur_override: dict | None = None) -> bool:
        cfg = load_config(self.root)
        if not self._configured(cfg):
            return False
        with self._lock:
            checked_at = float(self._state.get("checked_at") or 0.0)
            status = self._state.get("status")
            checked_abi = self._state["checked_abi"]
        if checked_abi != current_version(self.root, cur_override)["abi"]:
            return True
        if status not in ("ok", "no_compatible_apk") or not checked_at:
            return (time.time() - checked_at) >= 300        # retry errors after 5 min, not every poll
        return (time.time() - checked_at) >= cfg["check_interval_hours"] * 3600

    def check_async_if_stale(self, cur_override: dict | None = None) -> None:
        if not self.is_stale(cur_override):
            return
        with self._lock:
            if self._checking:
                return
            self._checking = True
        threading.Thread(target=self._run_check, args=(False, cur_override), daemon=True).start()

    def check(self, force: bool = False, cur_override: dict | None = None) -> dict:
        cfg = load_config(self.root)
        if not self._configured(cfg):
            return self.snapshot(cur_override)
        if not force and not self.is_stale(cur_override):
            return self.snapshot(cur_override)
        with self._lock:
            if self._checking:
                return self.snapshot(cur_override)
            self._checking = True
        self._run_check(force, cur_override)
        return self.snapshot(cur_override)

    def _run_check(self, _force: bool, cur_override: dict | None) -> None:
        cfg = load_config(self.root)
        cur = current_version(self.root, cur_override)
        abi = cur["abi"]
        errors: list[str] = []
        missing_abi = False
        found: dict | None = None
        source = ""

        try:
            repo = cfg["github_repo"]
            manifest = cfg["manifest_url"]
            if not manifest and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                manifest = f"https://github.com/{repo}/releases/latest/download/version.json"
            if manifest:
                try:
                    raw = self.fetcher(manifest, cfg["timeout_s"], None)
                    found = parse_manifest(raw, abi)
                    if not cfg["manifest_url"] and (not found["download_url"] or not found["sha256"]):
                        found = None
                        raise ValueError("发布清单缺少下载地址或校验值")
                    source = "manifest"
                except MissingAbi:
                    missing_abi = True
                except Exception as e:
                    errors.append(f"清单源：{self._short_err(e)}")

            if found is None and cfg["github_repo"]:
                repo = cfg["github_repo"]
                if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                    url = f"https://api.github.com/repos/{repo}/releases/latest"
                    try:
                        raw = self.fetcher(url, cfg["timeout_s"], {"Accept": "application/vnd.github+json"})
                        found = parse_github_release(raw, abi)
                        source = "github"
                    except MissingAbi:
                        missing_abi = True
                    except Exception as e:
                        errors.append(f"GitHub：{self._short_err(e)}")
                else:
                    errors.append("GitHub 仓库名格式不对（应为 owner/repo）")

            with self._lock:
                self._state["checked_at"] = time.time()
                self._state["checked_abi"] = abi
                if found is not None:
                    found["abi"] = abi
                    self._state.update(status="ok", error="", source=source, latest=found)
                elif missing_abi:
                    self._state.update(status="no_compatible_apk", error="", source="", latest=None)
                else:
                    self._state.update(status="error", error="；".join(errors) or "无法连接更新源")
                self._save_state()
        finally:
            with self._lock:
                self._checking = False

    def set_ignored(self, version: str, cur_override: dict | None = None) -> dict:
        with self._lock:
            self._state["ignored_version"] = (version or "").strip()
            self._save_state()
        return self.snapshot(cur_override)

    @staticmethod
    def _short_err(e: Exception) -> str:
        if isinstance(e, urllib.error.HTTPError):
            return f"HTTP {e.code}"
        if isinstance(e, urllib.error.URLError):
            return f"连不上（{e.reason}）"
        return str(e) or e.__class__.__name__

"""版本检测离线测试：静态 version.json 主源、GitHub Releases 备源、版本比较、缓存节流、忽略版本、面板元素与安全限制。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from gamepilot import updater


def test_semver_and_version_code_comparison():
    assert updater.is_newer(1, "0.1.0", 2, "0.1.0")
    assert not updater.is_newer(2, "0.1.0", 2, "0.2.0")          # versionCode 相等不算新版
    assert not updater.is_newer(3, "0.1.0", 2, "0.9.0")
    # 无 versionCode（例如 GitHub Release 或电脑端）走 SemVer
    assert updater.is_newer(0, "0.1.0", 0, "0.1.1")
    assert updater.is_newer(0, "0.1.9", 0, "0.1.10")
    assert updater.is_newer(0, "0.2.0-beta.2", 0, "0.2.0-beta.10")
    assert updater.is_newer(0, "0.2.0-beta.5", 0, "0.2.0")
    assert not updater.is_newer(0, "0.2.0", 0, "0.2.0-beta.5")
    assert not updater.is_newer(0, "0.2.0", 0, "v0.2.0")


def test_allowed_url_blocks_non_https():
    assert updater.allowed_url("https://example.com/app.apk")
    assert updater.allowed_url("http://127.0.0.1:47820/app.apk")
    assert not updater.allowed_url("http://example.com/app.apk")
    assert not updater.allowed_url("javascript:alert(1)")
    assert not updater.allowed_url("file:///sdcard/a.apk")


def test_unconfigured_makes_no_network_calls(tmp_path):
    called = []
    mgr = updater.UpdateManager(tmp_path, fetcher=lambda *a: called.append(a))
    st = mgr.check(force=True)
    assert not called
    assert st["configured"] is False
    assert st["status"] == "unconfigured"
    assert st["has_update"] is False


def test_manifest_primary_source_and_abi_selection(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "update.yaml").write_text(
        'manifest_url: "https://cdn.example.com/version.json"\ncheck_interval_hours: 6\n',
        encoding="utf-8",
    )
    (tmp_path / ".apk_meta.json").write_text(
        json.dumps({"version_code": 1, "version_name": "0.1.0", "abi": "arm64-v8a"}),
        encoding="utf-8",
    )
    sha = "a" * 64
    calls = []

    def fake_fetch(url, timeout, headers):
        calls.append(url)
        return {
            "versionCode": 2,
            "versionName": "0.1.1",
            "releasedAt": "2026-12-12",
            "notes": "修复活动换期",
            "pageUrl": "https://cdn.example.com/releases/0.1.1",
            "apks": {
                "arm64-v8a": {"url": "https://cdn.example.com/eroauto-arm64.apk", "sha256": sha, "size": 123456},
                "universal": {"url": "https://cdn.example.com/eroauto-univ.apk", "sha256": "b" * 64, "size": 223456},
            },
        }

    mgr = updater.UpdateManager(tmp_path, fetcher=fake_fetch)
    st = mgr.check(force=True)
    assert st["status"] == "ok" and st["source"] == "manifest"
    assert st["has_update"] is True and st["ignored"] is False
    assert st["latest"]["download_url"] == "https://cdn.example.com/eroauto-arm64.apk"
    assert st["latest"]["sha256"] == sha and st["latest"]["size"] == 123456

    # 缓存期内非强制检查不重复联网
    st2 = mgr.check(force=False)
    assert len(calls) == 1 and st2["has_update"] is True

    # 忽略此版本后 ignored=True，has_update 仍为 True（弹窗里仍可手动更新）
    st3 = mgr.set_ignored("0.1.1")
    assert st3["has_update"] is True and st3["ignored"] is True

    # 如果客户端已经升级到 version_code=2，即使缓存里还是 2 也立刻判定无更新
    st4 = mgr.snapshot({"version_code": 2, "version_name": "0.1.1", "abi": "arm64-v8a"})
    assert st4["has_update"] is False and st4["ignored"] is False


def test_release_asset_avoids_api_and_errors_hide_cached_update(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/update.yaml").write_text("github_repo: demo/app\n")
    page = "https://github.com/demo/app/releases/latest"
    calls = []

    def fetch(url, timeout, headers):
        calls.append(url)
        if len(calls) == 1:
            return {"version_code": 99, "version_name": "1.0.0", "sha256": "a"*64,
                    "download_url": page + "/download/app.apk"}
        raise OSError("offline")

    mgr = updater.UpdateManager(tmp_path, fetcher=fetch)
    assert mgr.check(force=True)["has_update"]
    assert calls == [page + "/download/version.json"]
    failed = mgr.check(force=True)
    assert calls[-1] == "https://api.github.com/repos/demo/app/releases/latest"
    assert failed["status"] == "error" and failed["release_page"] == page
    assert not failed["has_update"] and failed["latest"] is None


def test_fallback_to_github_releases_when_manifest_fails(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "update.yaml").write_text(
        'manifest_url: "https://down.example.com/version.json"\ngithub_repo: "demo-org/EroAuto"\n',
        encoding="utf-8",
    )
    sha = "c" * 64

    def fake_fetch(url, timeout, headers):
        if "down.example.com" in url:
            raise OSError("timeout")
        assert url == "https://api.github.com/repos/demo-org/EroAuto/releases/latest"
        return {
            "tag_name": "v0.2.0",
            "published_at": "2026-12-15T08:00:00Z",
            "html_url": "https://github.com/demo-org/EroAuto/releases/tag/v0.2.0",
            "body": f"versionCode: 3\nSHA-256: `{sha}`\n新增功能",
            "assets": [
                {"name": "EroAuto-0.2.0-x86_64.apk", "browser_download_url": "https://github.com/x86.apk", "size": 10},
                {"name": "EroAuto-0.2.0-arm64-v8a.apk", "browser_download_url": "https://github.com/arm64.apk", "size": 999},
            ],
        }

    mgr = updater.UpdateManager(tmp_path, fetcher=fake_fetch)
    st = mgr.check(force=True, cur_override={"version_code": 1, "version_name": "0.1.0", "abi": "arm64-v8a"})
    assert st["status"] == "ok" and st["source"] == "github"
    assert st["has_update"] is True
    assert st["latest"]["version_code"] == 3 and st["latest"]["version_name"] == "0.2.0"
    assert st["latest"]["download_url"] == "https://github.com/arm64.apk"
    assert st["latest"]["sha256"] == sha


def test_make_version_json_tool(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import make_version_json as mvj

    apk = tmp_path / "demo.apk"
    apk.write_bytes(b"fake-apk-bytes")
    data = mvj.build_manifest(apk, code=2, version="v0.1.1", url="https://example.com/demo.apk", notes="hi", released_at="2026-12-12")
    assert data["version_code"] == 2 and data["version_name"] == "0.1.1"
    assert data["sha256"] == hashlib.sha256(b"fake-apk-bytes").hexdigest()
    assert data["size"] == len(b"fake-apk-bytes")
    # 生成的清单能被 updater 直接解析
    parsed = updater.parse_manifest(data)
    assert parsed["download_url"] == "https://example.com/demo.apk" and parsed["sha256"] == data["sha256"]


def test_panel_has_update_controls_and_api_routes():
    from gamepilot import app as panel
    paths = {getattr(r, "path", "") for r in panel.app.routes}
    assert {"/api/update", "/api/update/check", "/api/update/ignore"} <= paths
    html = (Path(updater.__file__).parent / "panel.html").read_text(encoding="utf-8")
    for el in ('id="upd-open"', 'id="upd-bar"', 'id="upd-dialog"', 'id="upd-inapp"', 'id="upd-browser"', 'id="upd-ignore"'):
        assert el in html
    assert "AutoLabAndroid" in html

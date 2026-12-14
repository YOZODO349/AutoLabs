"""游戏包应用内下载 / 更新（用户 2026-12-13 提出）：APK 自带的在 packs/，下载的在 packs_dl/，同一个游戏用版本号大的；
只认配置里的仓库、SHA-256 对不上不装、包里不许有往外写的路径、装坏了退回原来的。"""
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from gamepilot import daily, packs, power

HTML = (Path(daily.__file__).parent / "panel.html").read_text(encoding="utf-8")
REPO = "someone/pack-g"


def make_pack(folder: Path, ver: str, package: str = "com.game.g", schedule: str = "05:05") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "flow.yaml").write_text(f"game: 游戏\ntitle: Game G\npackage: {package}\ncart: {{color: '#123456'}}\n"
                                      f"schedule:\n  - {{id: a, time: '{schedule}', segments: [boot]}}\n", encoding="utf-8")
    (folder / "tasks.py").write_text(f"VERSION = '{ver}'\nHANDLERS = {{}}\n", encoding="utf-8")
    (folder / "templates.yaml").write_text("{}\n", encoding="utf-8")
    (folder / "changelog.yaml").write_text(f"- {{version: {ver}, fixed: [某处]}}\n", encoding="utf-8")
    return folder


def zip_bytes(folder: Path, prefix: str = "", extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                zf.writestr(prefix + f.relative_to(folder).as_posix(), f.read_bytes())
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def release(ver: str, blob: bytes, pack_id: str = "g_public", package: str = "com.game.g", min_app: int = 0, sha: str | None = None) -> dict:
    name = f"AutoLabs-pack-{pack_id}-{ver}.zip"
    return {"tag_name": f"v{ver}", "body": f"## Game G {ver}\n---\npack_id: {pack_id}\nname: Game G\npackage: {package}\ncolor: #123456\n"
                                            f"min_app: {min_app}\n\n`{name}` SHA-256: `{sha or hashlib.sha256(blob).hexdigest()}`\n",
            "assets": [{"name": name, "size": len(blob), "browser_download_url": f"https://github.com/{REPO}/releases/download/v{ver}/{name}"}]}


def manager(root: Path, rel: dict, blob: bytes) -> packs.PackManager:
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "update.yaml").write_text(f"pack_repos: [{REPO}]\n", encoding="utf-8")
    asked = []

    def fetch(url, timeout_s, headers=None):
        asked.append(url)
        return rel

    m = packs.PackManager(root, fetcher=fetch, downloader=lambda url, dst: Path(dst).write_bytes(blob))
    m.asked = asked
    return m


def test_the_newer_of_bundled_and_downloaded_is_used(tmp_path):
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs" / "g"
    make_pack(tmp_path / "packs_dl" / "g", "1.0.2", schedule="06:06")
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs_dl" / "g"
    assert [s["time"] for s in power.all_schedules(tmp_path)] == ["06:06"]            # 定时也按下载的那份
    make_pack(tmp_path / "packs" / "g", "1.0.2")                                      # APK 更新后自带的追上来了：用自带的
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs" / "g"
    make_pack(tmp_path / "packs" / "g", "1.0.10")                                     # 按数字比，不按字符串
    make_pack(tmp_path / "packs_dl" / "g", "1.0.9")
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs" / "g"
    (tmp_path / "packs_dl" / "half").mkdir()                                          # 没装完的不算
    (tmp_path / "packs_dl" / "half" / "flow.yaml").write_text("game: x\n", encoding="utf-8")
    make_pack(tmp_path / "packs_dl" / "only_dl", "1.0.0", package="com.game.other")   # 只有下载的：也是一个游戏
    assert packs.pack_ids(tmp_path) == ["g", "only_dl"]
    assert [g["downloaded"] for g in packs.installed(tmp_path)] == [False, True]


def test_update_is_found_by_android_package_and_installed_under_the_local_id(tmp_path):
    """私有树的目录名和公开包的不一样（配置码也是这么认的）：按游戏的安装包名认，装在本机原来的 id 下，配置、记录才接得上。"""
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"), prefix="AutoLabs-pack-g/")       # 带一层顶层目录的 zip 也认
    m = manager(tmp_path, release("1.0.2", blob), blob)
    assert m.listing()["packs"][0]["action"] == "" and m.updates() == 0               # 没查过：不发请求、没有更新
    m.check(force=True)
    assert m.asked == [f"https://github.com/{REPO}/releases/latest/download/pack.json", f"https://api.github.com/repos/{REPO}/releases/latest"]
    row, = m.listing()["packs"]
    assert (row["id"], row["remote_id"], row["installed"], row["latest"], row["action"]) == ("g", "g_public", "1.0.1", "1.0.2", "update")
    assert m.updates() == 1
    seen = []
    got = m.install("g_public", verify=seen.append)
    assert got == {"id": "g", "name": "Game G", "version": "1.0.2", "fresh": False} and seen == ["g"]
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs_dl" / "g" and packs.version(tmp_path / "packs_dl" / "g") == "1.0.2"
    assert sorted(p.name for p in (tmp_path / "packs_dl").iterdir()) == ["g"]         # 临时目录、zip 都收拾了
    assert m.updates() == 0 and m.listing()["packs"][0]["action"] == ""
    with pytest.raises(packs.PackError, match="已经是最新"):
        m.install("g_public")
    assert json.loads((tmp_path / "config" / "packs_state.json").read_text(encoding="utf-8"))["status"] == "ok"


def test_a_game_that_is_not_installed_can_be_installed(tmp_path):
    make_pack(tmp_path / "packs" / "other", "1.0.0", package="com.game.other")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.0"))
    m = manager(tmp_path, release("1.0.0", blob), blob)
    m.check(force=True)
    rows = m.listing()["packs"]
    assert [(r["id"], r["action"], r["installed"]) for r in rows] == [("other", "", "1.0.0"), ("g_public", "install", "")]
    assert m.updates() == 0                                                           # 没装的不算「有更新」
    assert m.install("g_public")["fresh"] is True
    assert packs.pack_ids(tmp_path) == ["g_public", "other"]


@pytest.mark.parametrize("why, kw, match", [
    ("sha", {"sha": "0" * 64}, "校验不过"),
    ("另一个游戏", {"package": "com.game.other"}, "不是同一个游戏"),
    ("版本对不上", {"ver": "1.0.3"}, "版本号"),
    ("要新版应用", {"min_app": 9}, "先更新应用"),
])
def test_a_pack_that_does_not_match_its_release_is_not_installed(tmp_path, why, kw, match):
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"))
    rel = release(kw.get("ver", "1.0.2"), blob, package=kw.get("package", "com.game.g"), min_app=kw.get("min_app", 0), sha=kw.get("sha"))
    m = manager(tmp_path, rel, blob)
    m.check(force=True)
    if why == "要新版应用":
        assert m.listing(app_code=5)["packs"][0]["needs_app"] is True and m.updates() == 0
    with pytest.raises(packs.PackError, match=match):
        m.install("g_public", app_code=5)
    assert packs.pack_dir("g", tmp_path) == tmp_path / "packs" / "g" and not list((tmp_path / "packs_dl").glob("*"))


@pytest.mark.parametrize("name", ["../evil.py", "/abs.py", "a/../../evil.py", "C:/evil.py"])
def test_zip_paths_cannot_leave_the_pack_folder(tmp_path, name):
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"), extra={name: b"x"})
    m = manager(tmp_path, release("1.0.2", blob), blob)
    m.check(force=True)
    with pytest.raises(packs.PackError, match="路径"):
        m.install("g_public")
    assert not (tmp_path / "evil.py").exists() and not list((tmp_path / "packs_dl").glob("*"))


def test_a_pack_the_engine_cannot_load_is_rolled_back(tmp_path):
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    make_pack(tmp_path / "packs_dl" / "g", "1.0.2")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.3"))
    m = manager(tmp_path, release("1.0.3", blob), blob)
    m.check(force=True)

    def broken(pid):
        raise KeyError("HANDLERS")

    with pytest.raises(packs.PackError, match="已退回原来的"):
        m.install("g_public", verify=broken)
    assert packs.version(packs.pack_dir("g", tmp_path)) == "1.0.2" and sorted(p.name for p in (tmp_path / "packs_dl").iterdir()) == ["g"]


def test_only_release_assets_of_the_configured_repo_are_taken(tmp_path):
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"))
    rel = release("1.0.2", blob)
    assert packs.parse_release(rel, REPO)["sha256"] == hashlib.sha256(blob).hexdigest()
    rel["assets"][0]["digest"] = "sha256:" + "a" * 64                                 # GitHub 自己给的摘要优先
    assert packs.parse_release(rel, REPO)["sha256"] == "a" * 64
    with pytest.raises(ValueError):
        packs.parse_release(rel, "someone/else")
    rel["assets"][0]["browser_download_url"] = "http://github.com/x.zip"
    with pytest.raises(ValueError):
        packs.parse_release(rel, REPO)
    with pytest.raises(ValueError):                                                   # 没写 SHA-256 的不要
        packs.parse_release({**release("1.0.2", blob), "body": "pack_id: g_public\n"}, REPO)
    m = manager(tmp_path, {"tag_name": "v1", "assets": []}, blob)                      # 查不到：记成出错
    m.check(force=True)
    assert m.listing()["status"] == "error" and m.listing()["packs"] == []


def test_pack_json_asset_is_asked_before_the_rate_limited_api(tmp_path):
    """GitHub 接口不登录每小时只给 60 次、按出口地址算（2026-12-14 本机就撞上了 403）：先取发布附件里的 pack.json。"""
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"))
    entry = {"id": "g_public", "name": "Game G", "package": "com.game.g", "version": "1.0.2", "sha256": hashlib.sha256(blob).hexdigest(),
             "url": f"https://github.com/{REPO}/releases/download/v1.0.2/g.zip", "size": len(blob)}
    m = manager(tmp_path, entry, blob)
    m.check(force=True)
    assert m.asked == [f"https://github.com/{REPO}/releases/latest/download/pack.json"] and m.updates() == 1
    with pytest.raises(ValueError):                                                   # 附件里写的下载地址也只能在这个仓库的发布里
        packs.parse_asset({**entry, "url": "https://github.com/someone/else/releases/download/v1.0.2/g.zip"}, REPO)


def test_manifest_source_is_asked_first(tmp_path):
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.2"))
    entry = {"id": "g_public", "name": "Game G", "package": "com.game.g", "version": "1.0.2", "url": "http://127.0.0.1:8799/g.zip",
             "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}
    m = manager(tmp_path, {"packs": [entry]}, blob)
    (tmp_path / "config" / "update.yaml").write_text(f"pack_manifest_url: http://127.0.0.1:8799/packs.json\npack_repos: [{REPO}]\n", encoding="utf-8")
    m.check(force=True)
    assert m.asked == ["http://127.0.0.1:8799/packs.json"] and m.install("g_public")["version"] == "1.0.2"
    with pytest.raises(ValueError):
        packs.parse_manifest({"packs": [{**entry, "url": "http://example.com/g.zip"}]})


def test_panel_installs_a_pack_and_reloads_the_games(tmp_path, monkeypatch):
    from gamepilot import app as panel
    make_pack(tmp_path / "packs" / "g", "1.0.1")
    blob = zip_bytes(make_pack(tmp_path / "src_new", "1.0.0", package="com.game.new"))
    m = manager(tmp_path, release("1.0.0", blob, pack_id="newgame", package="com.game.new"), blob)
    made = []

    class FakeEngine:
        probing = False

        def __init__(self, pack):
            made.append(pack)

        def running(self):
            return False

    monkeypatch.setattr(panel, "ROOT", tmp_path)
    monkeypatch.setattr(panel, "pack_mgr", m)
    monkeypatch.setattr(panel, "Engine", FakeEngine)
    monkeypatch.setattr(panel, "engine", FakeEngine("g"))
    monkeypatch.setattr(panel, "game_id", "g")
    monkeypatch.setattr(panel, "GAMES", [])
    got = panel.packs_list(check=2)
    assert [(r["id"], r["action"]) for r in got["packs"]] == [("g", ""), ("newgame", "install")]
    got = panel.packs_install(panel.PackInstallRequest(id="newgame"))
    assert got["ok"] and got["fresh"] and made == ["g", "newgame"]                    # 装上后先让引擎读一遍
    assert [g["id"] for g in panel.GAMES] == ["g", "newgame"]                         # 切换器里马上有
    assert json.loads((tmp_path / "config" / "notes_seen.json").read_text(encoding="utf-8")) == {"pack:newgame": "1.0.0"}   # 新装的不弹「更新公告」
    panel.engine.running = lambda: True
    assert panel.packs_install(panel.PackInstallRequest(id="newgame")).status_code == 409      # 正在跑：不换游戏包


def test_nothing_else_builds_pack_paths_by_hand():
    """下载的游戏包在 packs_dl/：别处直接拼 packs/<包> 就会读到旧的那份。"""
    root = Path(daily.__file__).parents[2]
    for f in [*Path(daily.__file__).parent.glob("*.py"), root / "tools" / "run_slot.py"]:
        if f.name != "packs.py":
            assert not re.search(r"""/\s*["']packs["']""", f.read_text(encoding="utf-8")), f.name
    ignored = (root / ".gitignore").read_text(encoding="utf-8").split()
    assert "packs_dl/" in ignored and {"config/packs_state.json", "config/*.json"} & set(ignored)            # 不然会被打进 APK


def test_panel_has_the_pack_window():
    assert "即将开放" not in HTML and "data-packs" in HTML
    for el in ('id="packs-dialog"', 'id="packs-open"', 'id="packs-check"', 'id="packs-msg"'):
        assert el in HTML
    assert '"/api/packs/install"' in HTML and "/api/packs?check=" in HTML

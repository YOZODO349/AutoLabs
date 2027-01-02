"""Engine + panel basics against the bundled example pack. No device needed."""
import json
import re
import zipfile
from pathlib import Path

import pytest

from gamepilot import daily
from gamepilot.engine import ROOT, Engine


@pytest.fixture(scope="module")
def eng():
    return Engine("example")


def test_example_pack_loads_and_every_segment_is_implemented(eng):
    assert eng.tasks.PACKAGE == "com.android.settings"
    assert [s["id"] for s in eng.segments] == ["boot", "look"]
    assert all(s["implemented"] for s in eng.segments)
    assert eng.option("greeting") == "你好"


@pytest.mark.parametrize("case", ["default", "close", "boot", "cancel", "settings", "other_app"])
def test_game_closing_only_follows_real_completed_work(tmp_path, monkeypatch, case):
    from gamepilot import engine as core

    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core.packs, "pack_dir", lambda *_: ROOT / "packs" / "example")
    e = Engine("example")
    assert not daily.close_game_enabled(tmp_path)
    daily.set_close_game(tmp_path, case != "default")
    closed = []
    pkg = "com.android.settings" if case == "settings" else "org.example.game"
    e.flow["package"] = e.tasks.PACKAGE = pkg
    e.dev.direct, e.dev.virtual_display = True, {"enabled": True}
    e.dev.unlock_for_input = False
    e.dev.shell = lambda *_a, **_k: pytest.fail("unexpected device command")
    e.dev.mute_app = lambda *_: None
    e.dev.foreground_package = lambda: "org.example.other" if case == "other_app" else pkg
    e.dev.is_installed = lambda _: True
    e.dev.is_running = lambda _: False
    e.dev.stop_app = closed.append
    e.ensure_device = lambda: setattr(e.dev, "display", 3)
    e.tasks.HANDLERS = {"boot": lambda _: None, "look": lambda x: x.stop() if case == "cancel" else None}
    e._run(["boot"] if case == "boot" else ["boot", "look"], managed_power=True)
    assert e.status == "done"
    assert closed == ([pkg] if case == "close" else [])
    daily.set_close_game(tmp_path, False)
    assert not daily.close_game_enabled(tmp_path)


def test_a_fresh_install_does_not_run_anything_by_itself(eng):
    assert eng.schedule == []           # the example pack has no scheduled logins


def test_options_that_spend_in_game_currency_default_to_off():
    import yaml
    for flow in (ROOT / "packs").glob("*/flow.yaml"):
        for opt in yaml.safe_load(flow.read_text(encoding="utf-8")).get("options") or []:
            if opt.get("diamond"):
                assert not opt.get("default"), f"{flow.parent.name}: {opt['id']} spends currency but is on by default"


def test_history_is_pruned_by_default_but_a_stored_choice_wins(tmp_path):
    assert daily.load_keep_days(tmp_path) == daily.DEFAULT_KEEP_DAYS
    daily.save_keep_days(tmp_path, 0)
    assert daily.load_keep_days(tmp_path) == 0


def test_fault_pack_export(tmp_path):
    from gamepilot import app as panel
    run = tmp_path / "20260101_000000"
    (run / "frames").mkdir(parents=True)
    for n in ("fault_boot.png", "fault_boot.json", "run.log", "frames/001_boot_start.jpg"):
        (run / n).write_bytes(b"x")
    path, outside = panel.fault_pack(run, [tmp_path / "Download"])
    assert outside and sorted(zipfile.ZipFile(path).namelist()) == ["fault_boot.json", "fault_boot.png", "frames/001_boot_start.jpg", "run.log"]


def test_panel_has_fallbacks_for_old_webviews():
    html = (Path(daily.__file__).parent / "panel.html").read_text(encoding="utf-8")
    assert 'CSS.supports("color", "light-dark(#000, #fff)")' in html        # light-dark() polyfill
    assert "commandForElement" in html and "no-popover" in html              # game switcher without command / popover
    assert not re.search(r"发给\s*agent", html)


def test_panel_shows_no_game_pictures_unless_asked_and_has_a_skippable_guide():
    """The panel shows progress, numbers and logs; the live picture is opt-in (off by default, only while running, never saved).
    A fault leaves as a zip and its screenshots are never shown. Explanations live in the new-user guide."""
    from gamepilot import app as panel
    html = (Path(daily.__file__).parent / "panel.html").read_text(encoding="utf-8")
    assert "<canvas" not in html and "img-dialog" not in html and "f.image" not in html
    assert re.findall(r"/api/(?:frame|video)[^`\"]*", html) == ["/api/frame.jpg?w=${PV.w}"] and "const PV = { on: false" in html
    assert "/api/video" not in {getattr(r, "path", "") for r in panel.app.routes}
    assert "data-export" in html and "详情</button>" not in html
    assert all(f'id="{i}"' in html for i in ("guide", "g-skip", "g-prev", "guide-open"))
    assert daily.public_fault({"reason": "x", "image": "/runs/a/fault.png", "folder": "/x/runs/20260101_000000"}) == \
        {"reason": "x", "run": "20260101_000000"}


def test_repo_carries_no_private_addresses_or_paths():
    """The public tree must not leak the maintainer's LAN addresses, home directory or device serials."""
    bad = re.compile(r"192\.168\.\d+\.\d+|C:[\\/]+Users[\\/]+\w+|adb-[A-Z0-9]{8}-\w{6}")
    hits = []
    for f in ROOT.rglob("*"):
        if f.is_file() and f.suffix in {".py", ".md", ".yaml", ".yml", ".html", ".sh", ".ps1", ".kts", ".java", ".xml", ".toml", ".json"} \
                and not {".venv", ".git", "runs", "build", ".gradle"} & set(f.parts):
            text = f.read_text(encoding="utf-8", errors="ignore")
            hits += [f"{f.relative_to(ROOT)}: {m}" for m in bad.findall(text) if m != "adb-XXXXXXXX-xxxxxx"]
    assert not hits, json.dumps(hits, ensure_ascii=False)

"""The panel's daily overview: runs sorted into the scheduled logins (no tablet needed)."""
import hashlib
import json
from datetime import datetime

import pytest

from gamepilot import daily

BJ = daily.BJ
SCHEDULE = [
    {"id": "dawn", "time": "05:01", "name": "早", "segments": ["boot", "guild", "arena"]},
    {"id": "night", "time": "22:30", "name": "晚", "segments": ["boot", "mail", "tasks"]},
]
SEGMENTS = [{"id": i, "name": i, "implemented": i != "tasks"} for i in ("boot", "guild", "arena", "mail", "tasks")]


def ts(day: str, hm: str) -> float:
    return datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=BJ).timestamp()


def run(start: float, label: str, **segs) -> dict:
    return {"dir": "x", "label": label, "status": "done", "message": "", "started_at": start, "finished_at": start + 60,
            "segments": [{"id": k, "name": k, "status": v, "detail": "卡住了" if v == "failed" else "", "steps": []}
                         for k, v in segs.items()]}


def test_history_survives_pack_rename(tmp_path, monkeypatch):
    old, new = "previous", "current"
    monkeypatch.setitem(daily._OLD_PACKS, hashlib.sha256(old.encode()).hexdigest(), new)
    for i, (pack, game) in enumerate([(old, "A"), (new, "A"), ("other", "A"), (old, "B")]):
        folder = tmp_path / "runs" / f"20261215_05010{i}"
        (folder / "status").mkdir(parents=True)
        record = run(ts("2026-12-15", "05:01") + i, "05:01 定时" if not i else "续接",
                     boot="done", guild="failed", arena="off")
        record.update(pack=pack, game=game, slot="dawn", shots=[{"id": "home"}])
        (folder / "result.json").write_text(json.dumps(record), encoding="utf-8")
    store = daily.RunStore(tmp_path / "runs")
    runs = store.runs(new, "A", since_days=36500)
    assert [r["dir"] for r in runs] == ["20261215_050100", "20261215_050101"]
    assert [r["dir"] for r in store.shot_runs(new, "A")] == ["20261215_050101", "20261215_050100"]
    changed = [{**SCHEDULE[0], "segments": ["boot", "arena", "mail"]}, SCHEDULE[1]]
    history = daily.build_history(runs, changed, SEGMENTS, 5, ts("2026-12-16", "09:00"))
    assert history[1]["slots"][0] == {"id": "dawn", "time": "05:01", "state": "partial", "done": 1, "total": 2}
    assert history[0]["slots"][0]["total"] == 3
    night = run(ts("2026-12-15", "22:30"), "22:30 定时", boot="done", guild="done", mail="done", tasks="done")
    night["legacy_pack"] = True
    day = daily.build_day([*runs, night], changed, SEGMENTS, 5, "2026-12-15", ts("2026-12-16", "09:00"))
    assert [(s["state"], s["total"]) for s in day["slots"]] == [("fixed", 2), ("done", 3)]


def test_runs_go_to_their_login_and_best_result_counts():
    runs = [
        run(ts("2026-11-29", "05:02"), "05:01 定时", boot="done", guild="done", arena="failed"),
        run(ts("2026-11-29", "05:40"), "续接", boot="done", arena="done"),            # makes up dawn's arena
        run(ts("2026-11-29", "05:50"), "手动", arena="failed"),                        # a later failure does not undo it
        run(ts("2026-11-28", "05:02"), "05:01 定时", boot="done"),                     # yesterday: not counted
    ]
    now = ts("2026-11-29", "12:00")
    d = daily.build_day(runs, SCHEDULE, SEGMENTS, 5, "2026-11-29", now)
    dawn, night = d["slots"]
    assert (dawn["state"], dawn["done"], dawn["total"]) == ("fixed", 3, 3)   # all done, but arena failed first
    arena = next(x for x in dawn["segments"] if x["id"] == "arena")
    assert (arena["status"], arena["via"], arena["tries"], arena["fixed"], arena["fails"]) == ("done", "续接", 3, True, 2)
    assert not next(x for x in dawn["segments"] if x["id"] == "guild")["fixed"]
    assert night["state"] == "upcoming" and night["done"] == 0
    assert next(x for x in night["segments"] if x["id"] == "tasks")["status"] == "unimpl"
    assert len(d["runs"]) == 3 and (d["done"], d["total"]) == (3, 6)


def test_after_midnight_still_same_game_day_and_missed_logins():
    runs = [run(ts("2026-11-30", "01:00"), "22:30 定时", boot="done", mail="failed", tasks="done", guild="done")]
    d = daily.build_day(runs, SCHEDULE, SEGMENTS, 5, "2026-11-29", ts("2026-11-30", "02:00"))
    dawn, night = d["slots"]
    assert dawn["state"] == "partial"           # the leftover guild a scheduled night run picked up goes to dawn
    assert night["state"] == "partial" and night["done"] == 2
    assert next(x for x in night["segments"] if x["id"] == "mail")["detail"] == "卡住了"
    old = daily.build_day(runs, SCHEDULE, SEGMENTS, 5, "2026-11-27", ts("2026-11-30", "02:00"))
    assert [s["state"] for s in old["slots"]] == ["missed", "missed"]


def test_report_targets_survive_retries_and_success():
    day = "2026-11-29"
    def attempt(at, label, **kw):
        return {**run(ts(day, at), label, **kw), "dir": "20261129_" + at.replace(":", "") + "00"}

    first = attempt("05:01", "05:01 定时", boot="done", guild="failed", arena="failed")
    again = attempt("05:08", "05:01 补跑", boot="done", guild="failed")
    fixed = attempt("05:20", "续接", boot="done", guild="done", arena="done")
    other = attempt("22:30", "22:30 定时", boot="done", mail="failed", tasks="done")
    manual = attempt("23:10", "手动", extra="failed")
    runs = [other, again, first, manual]
    def view():
        return daily.build_day(runs, SCHEDULE, SEGMENTS, 5, day, ts(day, "23:59"))

    dawn, night = view()["slots"]
    assert [r["dir"] for r in dawn["runs"]] == [first["dir"], again["dir"]]
    assert [x["run"] for x in dawn["segments"]] == [first["dir"], again["dir"], first["dir"]]
    assert night["segments"][1]["run"] == other["dir"]
    assert view()["extra"][0]["run"] == manual["dir"]
    runs.append(fixed)
    dawn = view()["slots"][0]
    assert dawn["state"] == "fixed" and dawn["segments"][1]["run"] == fixed["dir"]
    assert [r["dir"] for r in dawn["runs"]] == [first["dir"], again["dir"], fixed["dir"]]


def test_history_newest_first():
    h = daily.build_history([], SCHEDULE, SEGMENTS, 5, ts("2026-11-29", "12:00"), days=3)
    assert [x["day"] for x in h] == ["2026-11-29", "2026-11-28", "2026-11-27"]


def test_done_first_time_is_done_and_failed_unfixed_is_partial():
    now = ts("2026-11-29", "23:59")
    runs = [run(ts("2026-11-29", "05:02"), "05:01 定时", boot="done", guild="done", arena="done"),
            run(ts("2026-11-29", "22:31"), "22:30 定时", boot="done", mail="failed", tasks="done")]
    dawn, night = daily.build_day(runs, SCHEDULE, SEGMENTS, 5, "2026-11-29", now)["slots"]
    assert (dawn["state"], dawn["fixed"]) == ("done", 0)
    assert night["state"] == "partial"
    h = daily.build_history(runs, SCHEDULE, SEGMENTS, 5, now, days=1)
    assert [s["state"] for s in h[0]["slots"]] == ["done", "partial"]


FLOW = {"categories": [
    {"id": "guild", "name": "公会", "items": [
        {"id": "signin", "name": "签到", "do": ["guild.signin"]},
        {"id": "donate", "name": "捐献", "do": ["guild.donate"]}]},
    {"id": "pvp", "name": "竞技", "items": [{"id": "arena", "name": "竞技场", "do": ["arena"]}]},
    {"id": "misc", "name": "其他", "items": [{"id": "mail", "name": "邮件", "do": ["mail"]},
                                            {"id": "tasks", "name": "任务", "do": ["tasks"]}]},
]}


def test_unticked_items_drop_segments_and_skip_steps(tmp_path):
    assert daily.load_items_off("p", tmp_path) == []
    off = daily.save_items_off("p", tmp_path, FLOW, ["pvp/arena", "guild/donate", "nope/x"])   # unknown ids dropped
    assert off == ["guild/donate", "pvp/arena"] and daily.load_items_off("p", tmp_path) == off
    dropped, skip = daily.switches(FLOW, off)
    assert dropped == {"arena"} and skip == {"guild": {"donate"}}
    plan = daily.planned("p", tmp_path, FLOW, SCHEDULE)
    assert (plan[0]["segments"], plan[0]["off"]) == (["boot", "guild"], ["arena"])
    assert plan[1]["segments"] == SCHEDULE[1]["segments"]
    d = daily.build_day([], plan, SEGMENTS, 5, "2026-11-29", ts("2026-11-29", "12:00"))
    assert d["slots"][0]["total"] == 2 and d["slots"][0]["off"] == ["arena"]
    daily.save_items_off("p", tmp_path, FLOW, ["misc/mail", "misc/tasks", "guild/signin", "guild/donate"])
    plan = daily.planned("p", tmp_path, FLOW, SCHEDULE)
    assert plan[0]["segments"] == ["boot", "arena"]                  # both guild items off: the segment goes
    d = daily.build_day([], plan, SEGMENTS, 5, "2026-11-29", ts("2026-11-29", "12:00"))
    assert d["slots"][1]["state"] == "off"


def test_a_whole_segment_item_keeps_every_step_of_it():
    flow = {"categories": [{"id": "c", "name": "c", "items": [
        {"id": "a", "name": "a", "do": ["glory.chest", "collect.glory_chest"]},
        {"id": "b", "name": "b", "do": ["collect"]},
        {"id": "g", "name": "g", "do": ["glory.free"]}]}]}
    assert daily.switches(flow, ["c/a"]) == (set(), {"glory": {"chest"}})
    assert daily.switches(flow, ["c/a", "c/g"]) == ({"glory"}, {})


def test_manual_run_with_a_slot_time_belongs_to_that_login():
    runs = [run(ts("2026-11-29", "06:00"), "22:30 手动", boot="done", mail="done")]
    d = daily.build_day(runs, SCHEDULE, SEGMENTS, 5, "2026-11-29", ts("2026-11-29", "12:00"))
    assert d["slots"][1]["done"] == 2


def test_panel_moves_a_login_time(tmp_path):
    assert daily.load_schedule("p", tmp_path, SCHEDULE)[0]["time"] == "05:01"
    daily.save_time("p", tmp_path, SCHEDULE, "dawn", "5:05")
    sched = daily.load_schedule("p", tmp_path, SCHEDULE)
    assert [(s["time"], s["default"]) for s in sched] == [("05:05", "05:01"), ("22:30", "22:30")]
    assert sched[0]["segments"] == SCHEDULE[0]["segments"]
    for bad_slot, bad_time in [("dawn", "25:00"), ("dawn", "5点"), ("dawn", "22:30"), ("nope", "06:00")]:
        try:
            daily.save_time("p", tmp_path, SCHEDULE, bad_slot, bad_time)   # not a time / clashes / no such login
            assert False, (bad_slot, bad_time)
        except ValueError:
            pass
    daily.save_time("p", tmp_path, SCHEDULE, "dawn", "05:01")              # back to flow.yaml = no override
    assert daily.load_times("p", tmp_path) == {}


def test_runs_keep_their_login_after_its_time_moved():
    moved = daily.apply_times(SCHEDULE, {"dawn": "05:05"})
    runs = [run(ts("2026-11-29", "05:02"), "05:01 定时", boot="done", guild="done"),    # before the change
            {**run(ts("2026-11-29", "05:06"), "05:05 定时", arena="done"), "slot": "dawn"}]
    d = daily.build_day(runs, moved, SEGMENTS, 5, "2026-11-29", ts("2026-11-29", "12:00"))
    assert d["slots"][0]["id"] == "dawn" and d["slots"][0]["state"] == "done"


def test_past_days_keep_the_time_they_had(tmp_path):
    sched = [{"id": "dawn", "time": "05:01", "segments": ["boot", "guild"]},
             {"id": "morning", "time": "06:10", "segments": ["boot", "mail"]}]
    daily.save_time("p", tmp_path, sched, "morning", "08:10", now=ts("2026-11-30", "05:33"))
    log = daily.load_times_log("p", tmp_path)
    assert log == [{"slot": "morning", "from": "06:10", "to": "08:10", "at": ts("2026-11-30", "05:33")}]
    now_sched = daily.load_schedule("p", tmp_path, sched)
    old = daily.build_day([], now_sched, SEGMENTS, 5, "2026-11-28", ts("2026-11-30", "12:00"), log)
    assert [s["time"] for s in old["slots"]] == ["05:01", "06:10"]                 # before the change: 06:10
    new = daily.build_day([], now_sched, SEGMENTS, 5, "2026-11-30", ts("2026-11-30", "12:00"), log)
    assert [s["time"] for s in new["slots"]] == ["05:01", "08:10"]
    h = daily.build_history([], now_sched, SEGMENTS, 5, ts("2026-11-30", "12:00"), days=3, time_log=log)
    assert [d["slots"][1]["time"] for d in h] == ["08:10", "06:10", "06:10"]


def test_a_scheduled_run_shows_the_time_it_fired():
    moved = daily.apply_times(SCHEDULE, {"dawn": "05:05"})                         # no log (changed in flow.yaml)
    runs = [run(ts("2026-11-29", "05:02"), "05:01 定时", boot="done", guild="done", arena="done")]
    d = daily.build_day(runs, moved, SEGMENTS, 5, "2026-11-29", ts("2026-11-30", "12:00"))
    assert d["slots"][0]["time"] == "05:01" and d["runs"][0]["label"] == "05:01 定时"


def test_manual_mode_has_no_timed_logins_and_one_oneshot(tmp_path):
    """手动模式（用户 2026-12-03）：定时器看不到任何一次登录；面板 / 历史只有一次「一键做完今天」，没点不算漏跑。"""
    flow = {"day_reset_hour": 5, "schedule": SCHEDULE, "oneshot": ["boot", "mail", "guild", "arena", "tasks"]}
    assert daily.load_mode("p", tmp_path) == "schedule"
    assert [s["id"] for s in daily.effective_schedule("p", tmp_path, flow)] == ["dawn", "night"]
    daily.save_mode("p", tmp_path, "manual")
    assert daily.load_schedule("p", tmp_path, SCHEDULE) == []
    (one,) = daily.effective_schedule("p", tmp_path, flow)
    assert (one["id"], one["time"], one["manual"], one["segments"][1]) == ("oneshot", "05:00", True, "mail")
    assert daily.manual_slot({"schedule": SCHEDULE})["segments"] == ["boot", "guild", "arena", "mail", "tasks"]
    now = ts("2026-11-29", "12:00")
    d = daily.build_day([], [one], SEGMENTS, 5, "2026-11-29", now)
    assert d["slots"][0]["state"] == "idle"
    runs = [run(ts("2026-11-29", "09:00"), "一键", boot="done", mail="done", guild="done", arena="failed")]
    runs[0]["slot"] = "oneshot"
    d = daily.build_day(runs, [one], SEGMENTS, 5, "2026-11-29", now)
    assert (d["slots"][0]["state"], d["slots"][0]["done"]) == ("partial", 3)


def test_a_make_up_run_counts_for_every_earlier_login_left_undone():
    """2026-12-03: dawn's boot/contract were made up at 12:17, but only morning got the credit (19/21 = 90%)."""
    sched = [{"id": "dawn", "time": "05:05", "name": "早", "segments": ["boot", "guild", "mail"]},
             {"id": "morning", "time": "08:10", "name": "中", "segments": ["boot", "mail", "arena"]},
             {"id": "night", "time": "22:30", "name": "晚", "segments": ["boot", "tasks"]}]
    runs = [run(ts("2026-12-03", "05:05"), "05:05 定时", boot="failed", guild="pending", mail="pending"),
            run(ts("2026-12-03", "08:10"), "08:10 定时", boot="failed", guild="pending", mail="pending", arena="pending"),
            run(ts("2026-12-03", "12:17"), "续接", boot="done", guild="done", mail="done", arena="done"),
            run(ts("2026-12-03", "22:30"), "22:30 定时", boot="done", tasks="done"),
            run(ts("2026-12-03", "23:00"), "手动", boot="done", mail="done")]   # nothing left to make up: latest login
    d = daily.build_day(runs, sched, SEGMENTS, 5, "2026-12-03", ts("2026-12-03", "23:59"))
    assert [(s["id"], s["done"], s["total"]) for s in d["slots"]] == [("dawn", 3, 3), ("morning", 3, 3), ("night", 2, 2)]
    assert (d["done"], d["total"]) == (8, 8)
    mail = {s["id"]: next(x for x in s["segments"] if x["id"] == "mail") for s in d["slots"] if s["id"] != "night"}
    assert mail["dawn"]["tries"] == 2 and mail["morning"]["tries"] == 3   # 23:00 手动 goes to morning only


def test_player_plans_how_many_logins_when_and_what(tmp_path):
    flow = {"day_reset_hour": 5, "schedule": SCHEDULE, "oneshot": ["boot", "mail", "guild", "arena", "tasks"],
            "segments": [{"id": x} for x in ("boot", "guild", "mail", "arena", "tasks")],
            "presets": {1: [{"time": "22:30", "segments": ["boot", "mail", "guild", "arena", "tasks"]}]}}
    ids = [s["id"] for s in SCHEDULE]
    assert sorted(daily.presets(flow)) == sorted({1, len(SCHEDULE)})
    daily.save_time("p", tmp_path, SCHEDULE, ids[0], "05:20")
    got = daily.save_plan("p", tmp_path, flow, [
        {"time": "23:00", "segments": ["tasks", "mail", "nope"]},
        {"id": ids[0], "time": "5:30", "segments": ["arena", "guild"]}])
    assert [(s["id"], s["time"], s["segments"]) for s in got] == [
        (ids[0], "05:30", ["boot", "guild", "arena"]), ("s1", "23:00", ["boot", "mail", "tasks"])]
    assert daily.load_schedule("p", tmp_path, SCHEDULE) == got and daily.load_times("p", tmp_path) == {}
    assert daily.load_times_log("p", tmp_path)[-1]["to"] == "05:30"
    for bad in ([], [{"time": "x", "segments": []}], [{"time": "05:00", "segments": []}] * 2,
                [{"time": f"0{n}:00", "segments": []} for n in range(7)]):
        with pytest.raises(ValueError):
            daily.save_plan("p", tmp_path, flow, bad)
    (one,) = daily.use_preset("p", tmp_path, flow, 1)
    assert one["time"] == "22:30" and one["segments"] == ["boot", "mail", "guild", "arena", "tasks"]
    back = daily.use_preset("p", tmp_path, flow, len(SCHEDULE))
    assert [s["id"] for s in back] == ids and not daily.plan_file("p", tmp_path).exists()
    daily.save_mode("p", tmp_path, "manual")
    assert daily.load_schedule("p", tmp_path, SCHEDULE) == [] and daily.timed_schedule("p", tmp_path, SCHEDULE) == back


def test_share_code_round_trip():
    data = {"v": 1, "pack": "p", "slots": [{"id": "a", "time": "05:05", "segments": ["boot", "邮件"]}], "options": {"n": 2}}
    code = daily.share_pack(data)
    assert code.startswith("AL1-") and daily.share_unpack(f" {code[:20]}\n{code[20:]} ") == data
    for bad in ("", "hello", code[:-6], "AL1-!!!"):
        with pytest.raises(ValueError):
            daily.share_unpack(bad)


def test_share_code_finds_its_game_when_the_pack_folder_is_named_differently():
    """用户 2026-12-14：手机上导出的配置码，平板上同一个游戏导不进去——两台设备上同一个游戏包的目录名不一样。
    配置码带游戏的安装包名，目录名对不上就按它认。"""
    games = [{"id": "a_public", "name": "Game A", "package": "com.example.a"},
             {"id": "b_public", "name": "Game B", "package": "com.example.b"}]
    assert daily.share_game({"pack": "a_private", "package": "com.example.a"}, games)["id"] == "a_public"
    assert daily.share_game({"pack": "b_public", "package": "com.example.b"}, games)["id"] == "b_public"
    assert daily.share_game({"pack": "b_public"}, games)["id"] == "b_public"            # 旧码没有安装包名，照旧按目录名
    assert daily.share_game({"pack": "a_private"}, games) is None
    assert daily.share_game({"pack": "c", "package": "com.example.c"}, games) is None
    assert daily.share_game({"pack": "c", "package": ""}, [{"id": "x", "name": "X", "package": ""}]) is None


def test_update_notes_show_what_changed_since_the_version_last_seen(tmp_path):
    """用户 2026-12-14：学 MaaEnd，更新后第一次打开弹公告，写这次更新做了什么；应用和游戏包各有各的 changelog.yaml、各记各的看到哪一版。"""
    f = tmp_path / "changelog.yaml"
    f.write_text("""
- version: "1.2.0"
  date: 2026-12-14
  added: [甲]
  fixed: [乙, ""]
- version: 1.1.0
  improved: [丙]
- version: 1.0.0
  added: [首个版本]
- {version: "", added: [没写版本的不算]}
- {version: 0.9.0}
""", encoding="utf-8")
    log = daily.read_changelog(f)
    assert [e["version"] for e in log] == ["1.2.0", "1.1.0", "1.0.0"]                       # 最新的在最上面；没内容的不算
    assert log[0] == {"version": "1.2.0", "date": "2026-12-14", "added": ["甲"], "improved": [], "fixed": ["乙"]}
    assert daily.read_changelog(tmp_path / "none.yaml") == []
    (tmp_path / "bad.yaml").write_text("{", encoding="utf-8")
    assert daily.read_changelog(tmp_path / "bad.yaml") == []
    assert daily.notes_since(log, "1.2.0") == [] and daily.notes_since([], None) == []
    assert [e["version"] for e in daily.notes_since(log, "1.0.0")] == ["1.2.0", "1.1.0"]   # 隔了两版：两版的都给
    assert [e["version"] for e in daily.notes_since(log, None)] == ["1.2.0"]               # 以前没记过看到哪一版：只说最新这一版
    assert [e["version"] for e in daily.notes_since(log, "0.1.0")] == ["1.2.0"]

    sources = [{"key": "app", "kind": "app", "name": "AutoLabs", "log": log},
               {"key": "pack:a", "kind": "pack", "id": "a", "name": "Game A", "log": log[1:]},
               {"key": "pack:b", "kind": "pack", "id": "b", "name": "Game B", "log": []}]
    assert daily.load_notes_seen(tmp_path) == {}
    got = daily.update_notes(sources, {})
    assert [(n["kind"], n["name"], n["version"], len(n["entries"])) for n in got] == [("app", "AutoLabs", "1.2.0", 1), ("pack", "Game A", "1.1.0", 1)]
    assert "log" not in got[0] and got[1]["id"] == "a"
    assert daily.save_notes_seen(tmp_path, sources) == {"app": "1.2.0", "pack:a": "1.1.0"}
    assert daily.update_notes(sources, daily.load_notes_seen(tmp_path)) == []                # 看过就不再弹
    sources[1]["log"] = log                                                                  # 只有游戏包更新了：只说游戏包
    got = daily.update_notes(sources, daily.load_notes_seen(tmp_path))
    assert [(n["kind"], n["version"]) for n in got] == [("pack", "1.2.0")]
    assert len(daily.update_notes(sources, daily.load_notes_seen(tmp_path), everything=True)) == 2   # 设置里重看：各自最新一版


def test_logins_before_the_first_install_are_not_missed(tmp_path):
    now = ts("2026-11-29", "23:00")
    installed = ts("2026-11-29", "12:00")
    hist = daily.build_history([], SCHEDULE, SEGMENTS, 5, now, days=3, since=installed)
    assert [[s["state"] for s in h["slots"]] for h in hist] == [["before", "missed"], ["before", "before"],
                                                                ["before", "before"]]
    assert daily.first_seen(tmp_path, [], installed) == installed                       # new install: now, kept
    assert daily.first_seen(tmp_path, [], now) == installed
    old = tmp_path / "old"
    assert daily.first_seen(old, [run(ts("2026-11-20", "05:02"), "定时")], now) == ts("2026-11-20", "05:02")

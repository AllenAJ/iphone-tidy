import asyncio
import copy
import datetime
import os
import plistlib
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import iphone_tidy as t


def app(name):
    return {"displayIdentifier": f"com.example.{name}", "bundleIdentifier": f"com.example.{name}",
            "displayName": name, "iconModDate": datetime.datetime(2026, 1, 1, 0, 0, 0, 123456)}


def folder(name, *apps):
    return {"displayName": name, "listType": "folder", "iconLists": [list(apps)]}


WIDGET = {"iconType": "custom", "elementType": "widget", "gridSize": "medium", "iconLists": [],
          "containerBundleIdentifier": "com.example.w", "widgetIdentifier": "W"}


@pytest.fixture
def state():
    return [[app("phone")], [copy.deepcopy(WIDGET), app("a"), folder("Old", app("b"), app("c"))], [app("d")]]


class FakePhone:
    def __init__(self, state, lose=None, add=None):
        self.state, self.lose, self.add, self.writes = state, lose, add, 0

    async def read(self):
        return copy.deepcopy(self.state)

    async def write(self, new):
        self.writes += 1
        new = copy.deepcopy(new)
        if self.writes == 1 and self.lose:
            new = [[i for i in p if t.is_folder(i) or t.item_id(i) != self.lose] for p in new]
        if self.add:
            new[-1].append(app(self.add))
        self.state = new


def test_round_trip(state):
    assert t.shape(t.from_plan(t.to_plan(state), state)) == t.shape(state)


def test_regroup_and_folder_paging(state):
    state[2] = [app(f"x{i}") for i in range(20)]
    plan = t.to_plan(state)
    plan["pages"][1] = [{"folder": "New", "apps": plan["pages"][1]}]
    new = t.from_plan(plan, state)
    assert [len(p) for p in new[2][0]["iconLists"]] == [9, 9, 2]
    assert t.counts(new) == t.counts(state)


@pytest.mark.parametrize("change, message", [
    (lambda p: p["pages"].pop(), "missing from your file"),
    (lambda p: p["pages"][1].append("d <com.example.d>"), "listed twice"),
    (lambda p: p["pages"][1].append("z <com.example.z>"), "not on the phone"),
    (lambda p: p["pages"].append([]), "is empty"),
    (lambda p: p["pages"].append([{"folder": "F", "apps": [p["pages"][0].pop(0)]}]), "widgets can't"),
])
def test_bad_plans_are_refused(state, change, message):
    plan = t.to_plan(state)
    change(plan)
    with pytest.raises(t.LayoutError, match=message):
        t.from_plan(plan, state)


def test_page_and_dock_limits(state):
    state[2] = [app(f"x{i}") for i in range(25)]
    with pytest.raises(t.LayoutError, match="page 2 needs 25"):
        t.from_plan(t.to_plan(state), state)
    state = [[app(f"x{i}") for i in range(5)], [app("a")]]
    with pytest.raises(t.LayoutError, match="Dock holds 4"):
        t.from_plan(t.to_plan(state), state)


def test_backup_is_exact(state, tmp_path):
    path = t.save_backup(state, str(tmp_path / "b"))
    assert plistlib.load(open(path, "rb")) == state
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_restore_after_install_and_uninstall(state):
    now = copy.deepcopy(state)
    now[2] = [app("new")]
    new, skipped, added = t.merge_backup(state, now)
    assert (skipped, added) == (["com.example.d"], ["com.example.new"])
    assert t.counts(new) == t.counts(now)


def test_write_reports_apps_ios_adds(state):
    new = copy.deepcopy(state)
    new[2].insert(0, new[1].pop(1))
    phone = FakePhone(state, add="safari")
    assert asyncio.run(t.write_safely(phone, state, new, wait=0)) == {"com.example.safari"}


def test_write_rolls_back_when_an_icon_goes_missing(state):
    new = copy.deepcopy(state)
    new[2].insert(0, new[1].pop(1))
    phone = FakePhone(copy.deepcopy(state), lose="com.example.d")
    with pytest.raises(t.LayoutError, match="Rolled back. All icons are there"):
        asyncio.run(t.write_safely(phone, state, new, tries=2, wait=0))
    assert t.shape(phone.state) == t.shape(state)


def test_restore_keeps_folder_pages(state):
    state[1][2]["iconLists"] = [[app("b")], [app("c")]]
    new, skipped, added = t.merge_backup(state, state)
    assert t.shape(new) == t.shape(state) and not skipped and not added


def test_no_keyboard_means_no_change(monkeypatch):
    def closed(_):
        raise EOFError
    monkeypatch.setattr("builtins.input", closed)
    assert t.confirmed() is False

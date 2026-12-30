#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["pymobiledevice3==11.84.0"]
# ///
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tidy an iPhone Home Screen from a computer over USB.

  backup   save an exact copy of the current layout
  export   write the layout as a text file you (or an AI agent) can edit
  check    compare an edited file with the phone, without changing anything
  apply    back up, write the edited layout, verify it, roll back on trouble
  restore  put a backup back
"""
import argparse
import asyncio
import copy
import json
import os
import plistlib
import re
import sys
import time
from collections import Counter

WIDGET_CELLS = {"small": 4, "medium": 8, "large": 16, "extraLarge": 24}
FOLDER_PAGE = 9


class LayoutError(Exception):
    pass


# ---------- layout logic (no phone needed) ----------

def is_folder(item):
    return item.get("listType") == "folder"


def item_id(item):
    if item.get("iconType") == "custom" or item.get("elementType") == "widget":
        owner = item.get("containerBundleIdentifier") or item.get("bundleIdentifier") or "stack"
        return f"widget:{owner}:{item.get('widgetIdentifier') or item.get('displayIdentifier') or ''}"
    found = item.get("displayIdentifier") or item.get("bundleIdentifier")
    if not found:
        raise LayoutError(f"Unknown kind of icon, stopping to be safe: {sorted(item)}")
    return found


def leaves(state):
    for page in state:
        for item in page:
            if is_folder(item):
                for folder_page in item["iconLists"]:
                    yield from folder_page
            else:
                yield item


def counts(state):
    return Counter(item_id(i) for i in leaves(state))


def shape(state, ignore=()):
    """Positions only, so dates and versions never count as a difference."""
    def one(item):
        if is_folder(item):
            pages = [[item_id(x) for x in p if item_id(x) not in ignore] for p in item["iconLists"]]
            return ("folder", item.get("displayName"), tuple(map(tuple, pages)))
        return item_id(item)
    pages = [[one(i) for i in page if is_folder(i) or item_id(i) not in ignore] for page in state]
    return pages[:1] + [p for p in pages[1:] if p]


def cells(item):
    if is_folder(item) or not item_id(item).startswith("widget:"):
        return 1
    return WIDGET_CELLS.get(item.get("gridSize"), 4)


def label(item, names):
    ident = item_id(item)
    name = item.get("displayName") or names.get(item.get("bundleIdentifier")) or ident
    if ident.startswith("widget:"):
        name = f"{item.get('gridSize', '')} widget".strip()
    return f"{name.strip(chr(0x200e) + ' ')} <{ident}>"


def to_plan(state, names=None):
    names = names or {}

    def one(item):
        if is_folder(item):
            return {"folder": item.get("displayName", ""),
                    "apps": [label(x, names) for p in item["iconLists"] for x in p]}
        return label(item, names)
    return {"dock": [one(i) for i in state[0]], "pages": [[one(i) for i in p] for p in state[1:]]}


def parse_id(text):
    match = re.search(r"<([^<>]+)>\s*$", text) if isinstance(text, str) else None
    if not match:
        raise LayoutError(f'Every app must look like "Name <id>". Got: {text!r}')
    return match.group(1)


def from_plan(plan, state, rows=6, columns=4, dock_max=4):
    """Build a new layout out of the icons already on the phone. Every icon must be used once."""
    pool = {}
    for item in leaves(state):
        pool.setdefault(item_id(item), []).append(item)
    problems = []

    def take(text):
        ident = parse_id(text)
        if not pool.get(ident):
            problems.append(f"not on the phone, or listed twice: {text}")
            return None
        return copy.deepcopy(pool[ident].pop(0))

    def one(entry):
        if not isinstance(entry, dict):
            return take(entry)
        apps = [a for a in map(take, entry["apps"]) if a]
        for app in apps:
            if item_id(app).startswith("widget:"):
                problems.append(f"widgets can't go in a folder: {entry['folder']}")
        if not apps:
            problems.append(f"empty folder: {entry['folder']}")
        return {"displayName": entry["folder"], "listType": "folder",
                "iconLists": [apps[i:i + FOLDER_PAGE] for i in range(0, len(apps), FOLDER_PAGE)]}

    new = [[i for i in map(one, page) if i] for page in [plan["dock"], *plan["pages"]]]
    left = [label(i, {}) for items in pool.values() for i in items]
    problems += [f"on the phone but missing from your file: {x}" for x in left]
    if len(new[0]) > dock_max:
        problems.append(f"the Dock holds {dock_max}, you have {len(new[0])}")
    for number, page in enumerate(new[1:], 1):
        used = sum(map(cells, page))
        if used > rows * columns:
            problems.append(f"page {number} needs {used} spaces and has {rows * columns}")
        if not page:
            problems.append(f"page {number} is empty")
    if problems:
        raise LayoutError("Nothing was changed. Fix these first:\n  - " + "\n  - ".join(problems))
    return new


def merge_backup(backup, state, page_size=24):
    """Fit a backup to the phone as it is now: skip icons that are gone, keep newer ones at the end."""
    have = counts(state)
    skipped = []

    def keep(item):
        ident = item_id(item)
        if have[ident] > 0:
            have[ident] -= 1
            return True
        skipped.append(ident)
        return False

    new = []
    for page in backup:
        out = []
        for item in page:
            if is_folder(item):
                lists = [kept for p in item["iconLists"] if (kept := [x for x in p if keep(x)])]
                if lists:
                    out.append({**item, "iconLists": lists})
            elif keep(item):
                out.append(item)
        new.append(out)
    new = new[:1] + [p for p in new[1:] if p]
    added = []
    for item in leaves(state):
        if have[item_id(item)] > 0:
            have[item_id(item)] -= 1
            added.append(item_id(item))
            if len(new) == 1 or sum(map(cells, new[-1])) + cells(item) > page_size:
                new.append([])
            new[-1].append(item)
    return new, skipped, added


# ---------- phone ----------

class Phone:
    def __init__(self, udid=None):
        self.udid = udid

    async def _lockdown(self):
        from pymobiledevice3.lockdown import create_using_usbmux
        return await asyncio.wait_for(create_using_usbmux(serial=self.udid), 20)

    async def _board(self):
        from pymobiledevice3.services.springboard import SpringBoardServicesService
        return SpringBoardServicesService(lockdown=await self._lockdown())

    async def read(self):
        return await asyncio.wait_for((await self._board()).get_icon_state(), 20)

    async def write(self, state):
        await asyncio.wait_for((await self._board()).set_icon_state(state), 30)

    async def grid(self):
        m = await asyncio.wait_for((await self._board()).get_homescreen_icon_metrics(), 20)
        return {"rows": int(m.get("homeScreenIconRows", 6)), "columns": int(m.get("homeScreenIconColumns", 4)),
                "dock_max": int(m.get("homeScreenIconDockMaxCount", 4))}

    async def names(self):
        from pymobiledevice3.services.installation_proxy import InstallationProxyService
        apps = await asyncio.wait_for(
            InstallationProxyService(lockdown=await self._lockdown()).get_apps(application_type="Any"), 40)
        return {k: v.get("CFBundleDisplayName") or v.get("CFBundleName") or k for k, v in apps.items()}


def save_backup(state, folder):
    os.makedirs(folder, mode=0o700, exist_ok=True)
    millis = time.time_ns() // 1_000_000 % 1000
    path = os.path.join(folder, f"layout-{time.strftime('%Y%m%d-%H%M%S')}-{millis:03d}.plist")
    data = plistlib.dumps(state, fmt=plistlib.FMT_BINARY)  # binary keeps dates exact, XML and JSON don't
    if plistlib.loads(data) != state:
        raise LayoutError("The backup didn't match the phone. Nothing was changed.")
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
    return path


async def write_safely(phone, before, new, tries=8, wait=1.5):
    """Write, read back, and put the old layout back if any icon is missing or out of place."""
    ok, extra = False, set()
    try:
        await phone.write(new)
        for _ in range(tries):
            await asyncio.sleep(wait)
            now = await phone.read()
            extra = set(counts(now) - counts(new))
            if not counts(new) - counts(now) and shape(now, extra) == shape(new, extra):
                ok = True
                break
    finally:
        if not ok:
            print("The result didn't match. Putting the old layout back.", file=sys.stderr)
            await phone.write(before)
    if not ok:
        await asyncio.sleep(wait)
        back = not counts(before) - counts(await phone.read())
        raise LayoutError("Rolled back. " + ("All icons are there." if back else "Check your phone, then run restore."))
    return extra


def confirmed():
    try:
        return input("Change the Home Screen now? [y/N] ").strip().lower() == "y"
    except EOFError:
        print()
        return False


async def run(args, phone):
    state = await phone.read()
    if args.command == "backup":
        print("Saved", save_backup(state, args.backups))
        return
    if args.command == "export":
        with open(os.open(args.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(to_plan(state, await phone.names()), f, indent=2, ensure_ascii=False)
        print(f"Wrote {args.file}: {len(state) - 1} pages, {sum(counts(state).values())} icons and widgets")
        return
    if args.command == "restore":
        with open(args.file, "rb") as f:
            grid = await phone.grid()
            new, skipped, added = merge_backup(plistlib.load(f), state, grid["rows"] * grid["columns"])
        for ident in skipped:
            print("No longer on the Home Screen, skipped:", ident)
        for ident in added:
            print("Not in the backup, kept at the end:", ident)
    else:
        with open(args.file, encoding="utf-8") as f:
            new = from_plan(json.load(f), state, **await phone.grid())
    print(f"{len(state) - 1} pages now, {len(new) - 1} after. All {sum(counts(new).values())} icons and widgets kept.")
    if args.command == "check":
        print("Looks good. Nothing was changed.")
        return
    if shape(new) == shape(state):
        print("The phone already looks like this. Nothing to do.")
        return
    if not args.yes and not confirmed():
        print("Cancelled. Nothing was changed.")
        return
    print("Backup:", save_backup(state, args.backups))
    extra = await write_safely(phone, state, new)
    print("Done. Read back from the phone and every icon is in place.")
    for ident in sorted(extra):
        print("iOS also added this from the App Library:", ident)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--udid", help="which phone, if more than one is plugged in")
    parser.add_argument("--backups", default="backups", help="backup folder (default: backups)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup")
    sub.add_parser("export").add_argument("file", nargs="?", default="layout.json")
    sub.add_parser("check").add_argument("file", nargs="?", default="layout.json")
    for name in ("apply", "restore"):
        command = sub.add_parser(name)
        command.add_argument("file", **({"nargs": "?", "default": "layout.json"} if name == "apply" else {}))
        command.add_argument("--yes", action="store_true", help="don't ask before writing")
    args = parser.parse_args()
    try:
        asyncio.run(run(args, Phone(args.udid)))
    except LayoutError as error:
        sys.exit(str(error))
    except FileExistsError:
        sys.exit(f"{args.file} already exists. Pick another name, or move it first.")
    except FileNotFoundError as error:
        sys.exit(f"File not found: {error.filename}")
    except (TimeoutError, asyncio.TimeoutError):
        sys.exit("The phone didn't answer. Unlock it, tap Trust if asked, and try again.")
    except Exception as error:  # connection problems from the USB library
        sys.exit(f"Couldn't finish: {type(error).__name__} {error}\nCheck the cable, unlock the phone, tap Trust.")


if __name__ == "__main__":
    main()

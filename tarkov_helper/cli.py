"""Command line entry point.

    python -m tarkov_helper sync [--force] [--wiki] [--wiki-fallback]
    python -m tarkov_helper route [--level N] [--roubles N] [--raids N]
    python -m tarkov_helper fir [--missing]
    python -m tarkov_helper shop [--level N] [--roubles N]
    python -m tarkov_helper import-logs      # backfill quest progress from game logs (read-only)
    python -m tarkov_helper gui
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import os

# Data lives next to the project (not the current folder), so the app finds it however it's started.
# Override with the TARKOV_HELPER_DATA environment variable.
DATA_DIR = Path(os.environ.get("TARKOV_HELPER_DATA") or Path(__file__).resolve().parents[1] / "data")
DEFAULT_DB = DATA_DIR / "tarkov.db"
DEFAULT_SETTINGS = DATA_DIR / "settings.json"


def _open(args):
    from tarkov_helper.data.db import Database
    db = Database(args.db)
    if not db.has_data():
        print("No game data yet. Run:  python -m tarkov_helper sync", file=sys.stderr)
        sys.exit(2)
    return db


def _profile(db, args):
    profile = db.load_profile()
    changed = False
    if getattr(args, "level", None) is not None:
        profile.level = args.level
        changed = True
    if getattr(args, "roubles", None) is not None:
        profile.roubles = args.roubles
        changed = True
    snap_flea = db.get_meta("flea_min_level")
    if snap_flea:
        profile.flea_min_level = int(snap_flea)
    if changed:
        db.save_profile(profile)
    return profile


def cmd_sync(args) -> int:
    from tarkov_helper.config import load_settings
    from tarkov_helper.data.db import Database
    from tarkov_helper.data.sync import sync
    settings = load_settings(args.settings)
    db = Database(args.db)
    res = sync(db, force=args.force, with_wiki=args.wiki, allow_wiki_fallback=args.wiki_fallback,
               quest_source=settings.quest_source,
               tasks_refresh_hours=settings.tasks_refresh_hours,
               prices_refresh_minutes=settings.prices_refresh_minutes)
    for m in res.messages:
        print(m)
    print(f"tasks={res.tasks} items={res.items} maps={res.maps} wiki={res.wiki} "
          f"{'(cached data)' if res.used_cache else ''}")
    return 0 if res.ok else 1


def _route(db, profile, n, active_only=True):
    from tarkov_helper.planner.router import plan_route
    snap = db.load_snapshot()
    return snap, plan_route(snap, profile, db.load_progress(), n, db.load_all_wiki(), active_only=active_only)


def cmd_route(args) -> int:
    from tarkov_helper.planner.router import format_route
    db = _open(args)
    profile = _profile(db, args)
    _, raids = _route(db, profile, args.raids, not getattr(args, "all_quests", False))
    print(format_route(raids))
    return 0


def cmd_fir(args) -> int:
    from tarkov_helper.planner.fir import build_fir_checklist
    db = _open(args)
    profile = _profile(db, args)
    snap, raids = _route(db, profile, args.raids)
    lines = build_fir_checklist(snap, profile, db.load_progress(), raids)
    print(f"{'Item':40} {'Need':>4} {'Have':>4}  FIR  Status     Quests")
    for ln in lines:
        if args.missing and (ln.missing == 0 or ln.status == "done"):
            continue
        print(f"{ln.item.name[:40]:40} {ln.need:>4} {ln.have:>4}  {'yes' if ln.found_in_raid else 'no ':3}  "
              f"{ln.status:10} {', '.join(ln.task_names)}")
    return 0


def cmd_shop(args) -> int:
    from tarkov_helper.market.shopping import build_shopping_list, format_shopping
    from tarkov_helper.planner.fir import build_fir_checklist
    db = _open(args)
    profile = _profile(db, args)
    snap, raids = _route(db, profile, args.raids)
    progress = db.load_progress()
    fir = build_fir_checklist(snap, profile, progress, raids)
    lines = build_shopping_list(snap, profile, progress, raids, fir, horizon=args.horizon)
    print(format_shopping(lines, profile.roubles))
    return 0


def cmd_import_logs(args) -> int:
    from tarkov_helper.config import detect_log_root, load_settings
    from tarkov_helper.data.db import Database
    from tarkov_helper.tracking.logwatch import import_history
    from tarkov_helper.tracking.progress_sync import apply_event
    settings = load_settings(args.settings)
    root = Path(settings.log_root) if settings.log_root else detect_log_root()
    if not root or not root.exists():
        print("Couldn't find the EFT Logs folder. Set it in the GUI Settings tab.", file=sys.stderr)
        return 1
    db = Database(args.db)
    progress = db.load_progress()
    events = import_history(root, since=settings.wipe_date)
    changed = sum(1 for e in events if apply_event(progress, e))
    db.save_progress(progress)
    print(f"Read {len(events)} quest events from logs since {settings.wipe_date}; "
          f"{changed} changes. Completed quests: {len(progress.completed)}")
    return 0


def cmd_gui(args) -> int:
    from tarkov_helper.ui.app import run_gui
    return run_gui(str(args.db), str(args.settings))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # ₽ and em dashes on Windows consoles
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="tarkov_helper", description="Escape from Tarkov quest router")
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("sync", help="download quests, items, prices (tarkov.dev) and wiki tips")
    s.add_argument("--force", action="store_true")
    s.add_argument("--wiki", action="store_true", help="also fetch wiki guide text for each quest")
    s.add_argument("--wiki-fallback", action="store_true", help="build quests from the wiki if tarkov.dev is down")
    s.set_defaults(func=cmd_sync)

    for name, func, helptext in [("route", cmd_route, "print the next raids"),
                                 ("fir", cmd_fir, "found-in-raid / hand-in checklist"),
                                 ("shop", cmd_shop, "what to buy with your roubles")]:
        c = sub.add_parser(name, help=helptext)
        c.add_argument("--level", type=int)
        c.add_argument("--roubles", type=int)
        c.add_argument("--raids", type=int, default=10)
        c.add_argument("--all-quests", action="store_true",
                       help="plan every quest you could take, not just the ones you've accepted")
        if name == "fir":
            c.add_argument("--missing", action="store_true")
        if name == "shop":
            c.add_argument("--horizon", type=int, default=5)
        c.set_defaults(func=func)

    sub.add_parser("import-logs", help="backfill quest progress from game logs").set_defaults(func=cmd_import_logs)
    sub.add_parser("gui", help="open the desktop app").set_defaults(func=cmd_gui)

    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        args = p.parse_args(["gui"] if argv is None and len(sys.argv) == 1 else ["--help"])
    return args.func(args)


def gui_main() -> None:
    """Entry point for the windowed tarkov-helper-gui.exe (no console). Crashes go to data/app.log."""
    try:
        code = main(["gui"])
    except Exception:
        import traceback
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "app.log", "a", encoding="utf-8") as f:
            traceback.print_exc(file=f)
        raise
    sys.exit(code)


if __name__ == "__main__":
    sys.exit(main())

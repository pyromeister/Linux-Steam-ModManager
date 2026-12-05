#!/usr/bin/env python3
"""
Linux Steam ModManager — CLI
Usage:
  lsmm --game starfield install <archive.zip> [mod_name]
  lsmm --game starfield uninstall <mod_name>
  lsmm --game starfield list
  lsmm --game starfield enable <mod_name>
  lsmm --game starfield disable <mod_name>
  lsmm --game starfield order                   (show load order)
  lsmm --game starfield order <mod> <position>  (move mod)
  lsmm --game starfield setup-se                (script extender setup)
  lsmm --game starfield setup-ini               (ini setup)
  lsmm --game starfield check                   (verify paths)
  lsmm games                                    (list available games)
"""

import logging
import sys
import argparse
from pathlib import Path

from lsmm.core.config import load_profile, LOG_PATH
from lsmm.core.installer import ArchiveVariantsError
from lsmm.core.utils import available_games
from lsmm.engines import load_engine
from lsmm.core.version import APP_VERSION_DISPLAY

logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    from lsmm.core.logsetup import setup_logging
    setup_logging()


def _load_engine(game: str):
    profile = load_profile(game)
    profile["slug"] = game
    return load_engine(profile)


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_install(engine, args):
    archive = Path(args.archive)
    if not archive.exists():
        print(f"File not found: {archive}")
        sys.exit(1)
    kwargs = {"variant": args.variant} if args.variant else {}
    try:
        engine.install(archive, args.name, **kwargs)
    except ArchiveVariantsError as error:
        if not error.variants:
            raise
        print("This archive contains alternative versions. Install one with --variant:")
        for name in error.variants:
            print(f'  lsmm --game {args.game} install "{archive}" --variant "{name}"')
        sys.exit(1)


def cmd_uninstall(engine, args):
    engine.uninstall(args.mod_name)


def cmd_list(engine, args):
    print(f"\n── Installed Mods ({engine.profile['name']}) ──")
    mods = engine.list_mods()
    if not mods:
        print("  (none)")
    else:
        for m in mods:
            status = "✓" if m["active"] else "✗"
            print(f"  [{status}] {m['name']}")

    if engine.has_load_order:
        print("\n── Load Order ──────────────────────────")
        for name in engine.get_load_order():
            print(f"  {name}")
    print()


def cmd_enable(engine, args):
    engine.enable_mod(args.mod_name)


def cmd_disable(engine, args):
    engine.disable_mod(args.mod_name)


def cmd_order(engine, args):
    if not engine.has_load_order:
        print("This game's engine does not support load order.")
        return
    if args.mod_name and args.position is not None:
        engine.move_mod(args.mod_name, args.position)
        print(f"✓ Moved '{args.mod_name}' to position {args.position}")
    else:
        order = engine.get_load_order()
        print("\n── Load Order ──────────────────────────")
        for i, name in enumerate(order):
            print(f"  {i:>3}. {name}")
        print()


def cmd_setup_se(engine, args):
    if not engine.has_script_extender:
        print("No script extender for this game.")
        return
    engine.setup_script_extender()


def cmd_setup_ini(engine, args):
    engine.ensure_ini()


def cmd_check(engine, args):
    warnings = engine.paths.verify()
    if warnings:
        for w in warnings:
            print(f"  ⚠ {w}")
    else:
        print("  ✓ All paths verified.")


def cmd_games(_engine, _args):
    print("\n── Available Games ─────────────────────")
    for slug, name in available_games():
        print(f"  {slug:<20} {name}")
    print()


# ── Entry point ───────────────────────────────────────────────────────────────

COMMANDS = {
    "install":   cmd_install,
    "uninstall": cmd_uninstall,
    "list":      cmd_list,
    "enable":    cmd_enable,
    "disable":   cmd_disable,
    "order":     cmd_order,
    "setup-se":  cmd_setup_se,
    "setup-ini": cmd_setup_ini,
    "check":     cmd_check,
    "games":     cmd_games,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lsmm",
        description="Linux Steam ModManager",
    )
    parser.add_argument(
        "--game", default="starfield", metavar="GAME",
        help="Game profile slug (default: starfield)",
    )

    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION_DISPLAY}")

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    # install
    p = sub.add_parser("install", help="Install a mod from an archive")
    p.add_argument("archive", help="Path to the archive file")
    p.add_argument("name", nargs="?", help="Override the mod name")
    p.add_argument("--variant", metavar="FOLDER",
                   help="For archives with alternative versions: the folder to install")

    # uninstall
    p = sub.add_parser("uninstall", help="Remove an installed mod")
    p.add_argument("mod_name", help="Mod name")

    # list
    sub.add_parser("list", help="List installed mods and load order")

    # enable
    p = sub.add_parser("enable", help="Enable a mod")
    p.add_argument("mod_name", help="Mod name")

    # disable
    p = sub.add_parser("disable", help="Disable a mod")
    p.add_argument("mod_name", help="Mod name")

    # order
    p = sub.add_parser("order", help="Show or change load order")
    p.add_argument("mod_name", nargs="?", help="Mod to move")
    p.add_argument("position", nargs="?", type=int, help="Target position (0-based)")

    # setup-se
    sub.add_parser("setup-se", help="Set up the script extender")

    # setup-ini
    sub.add_parser("setup-ini", help="Set up INI files")

    # check
    sub.add_parser("check", help="Verify installation paths")

    # games
    sub.add_parser("games", help="List available game profiles")

    # qa-report
    p = sub.add_parser("qa-report", help="Write a release QA report (no changes are made)")
    p.add_argument("--output", "-o", metavar="FILE", help="Write to FILE instead of printing")
    p.add_argument("--format", choices=("md", "json"), default=None,
                   help="Report format (default: from FILE extension, else md)")

    # self-update
    p = sub.add_parser("self-update", help="Update LSMM itself (git checkout: git pull + dependencies)")
    p.add_argument("--check", action="store_true", help="Only check, do not update")

    return parser


def cmd_qa_report(args) -> int:
    from lsmm.core import qa_report
    output = Path(args.output) if args.output else None
    fmt = args.format or ("json" if output and output.suffix.lower() == ".json" else "md")
    text = qa_report.write_report(output, fmt)
    if output is None:
        print(text)
    else:
        print(f"QA report written to {output}")
    return 0


def cmd_self_update(args) -> int:
    from lsmm.core import selfupdate
    print(f"LSMM {APP_VERSION_DISPLAY}")
    if selfupdate.install_kind() != "git":
        print(selfupdate.package_update_hint())
        return 0
    root = selfupdate.repo_root()
    status = selfupdate.check_git(root)
    if not status.update_available:
        print(status.problem or "Already up to date.")
        return 0
    print(f"{status.behind} new change(s) on {status.upstream}:")
    for subject in status.commits:
        print(f"  - {subject}")
    if status.problem:
        print(f"Cannot update: {status.problem}", file=sys.stderr)
        return 1
    if args.check:
        return 0
    result = selfupdate.apply_git_update(root)
    print(f"Updated to {result.new_head[:8]} ({len(result.changed_files)} files changed).")
    if result.deps_message:
        print(result.deps_message)
    return 0 if result.deps in ("unchanged", "installed") else 1


def main(argv: list[str] | None = None) -> int:
    _setup_logging()
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "games":
            cmd_games(None, args)
            return 0
        if args.command == "self-update":
            return cmd_self_update(args)
        if args.command == "qa-report":
            return cmd_qa_report(args)
        engine = _load_engine(args.game)
        COMMANDS[args.command](engine, args)
    except KeyboardInterrupt:
        print("Aborted.", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 - CLI boundary: show a message, not a traceback
        logger.exception("Command %r failed", args.command)
        print(f"Error: {e}", file=sys.stderr)
        print(f"Details: {LOG_PATH}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

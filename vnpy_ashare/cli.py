"""Command-line entry point for the headless A-share application."""

import argparse
from datetime import date
from pathlib import Path
import signal
from threading import Event as ThreadEvent
from typing import cast
from collections.abc import Sequence

from vnpy.trader.engine import MainEngine

from .app import AshareTurtleApp
from .base import APP_NAME
from .config import migrate_legacy_config
from .engine import AshareTurtleEngine
from .gateway import AshareMarketGateway, EmailAlertGateway


def build_main_engine() -> tuple[MainEngine, AshareTurtleEngine]:
    main_engine = MainEngine()
    main_engine.add_gateway(AshareMarketGateway)
    main_engine.add_gateway(EmailAlertGateway)
    engine = cast(AshareTurtleEngine, main_engine.add_app(AshareTurtleApp))
    return main_engine, engine


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ashare-turtle",
        description="A-share weekly selection and turtle email alerts on vn.py",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    migrate = subparsers.add_parser("migrate-config", help="convert legacy config only")
    migrate.add_argument("legacy_root", type=Path)
    migrate.add_argument("--output-dir", type=Path)

    bootstrap = subparsers.add_parser(
        "bootstrap", help="download a fresh universe and history"
    )
    bootstrap.add_argument("--as-of")

    weekly = subparsers.add_parser("weekly-once", help="run one weekly selection")
    weekly.add_argument("--as-of")

    scan = subparsers.add_parser("scan-once", help="poll current candidates once")
    scan.add_argument("--dry-run", action="store_true")
    scan.add_argument("--timeout", type=float, default=60)

    service = subparsers.add_parser("service", help="run the headless daemon")
    service.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = create_parser().parse_args(argv)
    if args.command == "migrate-config":
        vt_path, app_path = migrate_legacy_config(args.legacy_root, args.output_dir)
        print(f"Wrote {vt_path}")
        print(f"Wrote {app_path}")
        print(
            "Legacy history, portfolio, candidates and signal state were not migrated."
        )
        return 0

    main_engine, engine = build_main_engine()
    try:
        if args.command == "bootstrap":
            bootstrap_snapshot = engine.bootstrap(_date(args.as_of))
            print(
                f"Bootstrap completed: selector={bootstrap_snapshot.selector_name} "
                f"as_of={bootstrap_snapshot.as_of} selected={len(bootstrap_snapshot.selected)}"
            )
        elif args.command == "weekly-once":
            weekly_snapshot = engine.weekly_once(_date(args.as_of))
            if weekly_snapshot is None:
                print("The scheduled weekly run has already succeeded or is running.")
            else:
                print(
                    f"Weekly selection completed: as_of={weekly_snapshot.as_of} "
                    f"selected={len(weekly_snapshot.selected)}"
                )
        elif args.command == "scan-once":
            engine.initialize(dry_run=args.dry_run)
            engine.scan_once(args.timeout)
            print("Scan completed.")
        elif args.command == "service":
            engine.start_service(dry_run=args.dry_run)
            print(f"{APP_NAME} service is running; press Ctrl+C to stop.")
            stopped = ThreadEvent()

            def stop_service(signum: int, frame: object) -> None:
                del signum, frame
                stopped.set()

            signal.signal(signal.SIGINT, stop_service)
            signal.signal(signal.SIGTERM, stop_service)
            stopped.wait()
        return 0
    finally:
        main_engine.close()


if __name__ == "__main__":
    raise SystemExit(main())

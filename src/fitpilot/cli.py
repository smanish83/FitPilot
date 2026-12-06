"""Command line. With no arguments it starts the MCP server on stdio."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__, connectors, demo, report
from .connectors import ConnectorError
from .connectors.oauth import authorize
from .store import Store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fitpilot", description="FitPilot: your fitness data, one local store, served over MCP.")
    parser.add_argument("--version", action="version", version=f"fitpilot {__version__}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("serve", help="start the MCP server on stdio (default)")
    sub.add_parser("sources", help="show every source and its status")

    p = sub.add_parser("auth", help="one-time sign-in for an API source")
    p.add_argument("source", choices=sorted(connectors.OAUTH_PROVIDERS))
    p.add_argument("--no-browser", action="store_true", help="print the link instead of opening it")

    p = sub.add_parser("import", help="import an export file")
    p.add_argument("source", choices=sorted(connectors.FILE_SOURCES))
    p.add_argument("path")
    p.add_argument("--unit", help="lb / kg for strength files, mi / km for run files")

    p = sub.add_parser("sync", help="pull recent data from an online source")
    p.add_argument("source", choices=sorted(connectors.SYNC_SOURCES))
    p.add_argument("--days", type=int, default=30)

    p = sub.add_parser("report", help="write the PDF progress report")
    p.add_argument("--year", type=int)
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--out", help="output path (default: FITPILOT_HOME/reports)")

    p = sub.add_parser("export", help="export raw data as csv (zip) or json")
    p.add_argument("--format", default="csv", choices=["csv", "json"])
    p.add_argument("--start")
    p.add_argument("--end")

    sub.add_parser("demo", help="load one year of synthetic demo data")
    p = sub.add_parser("clear", help="delete everything a source contributed")
    p.add_argument("source")

    args = parser.parse_args(argv)
    if args.command in (None, "serve"):
        from .server import main as serve

        serve()
        return 0

    try:
        if args.command == "auth":
            print(authorize(connectors.OAUTH_PROVIDERS[args.source], open_browser=not args.no_browser))
            return 0
        store = Store()
        if args.command == "sources":
            out = connectors.status(store)
        elif args.command == "import":
            out = connectors.import_file(store, args.source, args.path, unit=args.unit).as_dict()
        elif args.command == "sync":
            out = connectors.sync(store, args.source, days=args.days).as_dict()
        elif args.command == "report":
            out = report.generate_pdf(store, start=args.start, end=args.end, year=args.year, path=args.out)
        elif args.command == "export":
            out = report.export_data(store, args.format, args.start, args.end)
        elif args.command == "demo":
            out = demo.load(store).as_dict()
        else:
            out = {"source": args.source, "rows_deleted": store.clear_source(args.source)}
        print(json.dumps(out, indent=2))
        return 0
    except (ConnectorError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

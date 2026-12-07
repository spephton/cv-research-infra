from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from .client import ApiError, Client
from .run import main_run


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cvr-collector", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    beat = sub.add_parser("heartbeat", help="tell the platform this node is alive")
    beat.add_argument("--phase", default="run")
    beat.add_argument("--message", default="")
    run = sub.add_parser("run", help="run a command, then upload its output directory")
    run.add_argument("argv", nargs=argparse.REMAINDER, help="-- command and arguments")
    args = parser.parse_args(argv)

    try:
        if args.command == "heartbeat":
            Client.from_env().post("heartbeat", {"phase": args.phase, "message": args.message})
            return 0
        command = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
        if not command:
            parser.error("run needs a command after --")
        return main_run(command)
    except ApiError as exc:
        print("[cvr] %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""The offline instance of tools/capture, in a process of its own.

bench.py starts it and talks to it by lines of JSON on its standard input and
output. A process of its own, because a journey may cut the server off in the
middle and start it again, and because the tree under test can be another one
than the tree this file is in (--root): its backend, its frontend and its
synthetic archive are then the ones loaded, and nothing of them is written to.

    {"do": "advance", "state": "live"}    see offline.STATES
    {"do": "pace", "seconds": 0.02}       what a page takes to come from the archive
    {"do": "pause", "seconds": 90}        the archive asks for a pause; 0 ends it
    {"do": "save"}                        write down what "--resume" needs
    {"do": "stop"}

A line it cannot carry out is answered with "error".
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import sys
import time
from pathlib import Path


def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, help="the tree whose application is started")
    parser.add_argument("--scratch", required=True, help="where its database goes")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--resume", action="store_true", help="the scratch directory holds a saved instance")
    parser.add_argument("--server", default="offline:CaptureServer",
                        help="MODULE:CLASS in <root>/tools/capture, for a tree with an instance of its own")
    args = parser.parse_args()

    # What is said goes to the bench; whatever else prints goes to the log.
    say_to = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def say(**answer) -> None:
        say_to.write(json.dumps(answer) + "\n")
        say_to.flush()

    sys.dont_write_bytecode = True
    # Two instances of this bench take turns with nobody: the archive is a double.
    os.environ["WAYTRACE_LOCK_DIR"] = args.scratch
    capture_dir = Path(args.root).resolve() / "tools" / "capture"
    sys.path.insert(0, str(capture_dir))
    offline = importlib.import_module("offline")
    module, _, name = args.server.partition(":")
    server = getattr(importlib.import_module(module), name)(args.scratch, port=args.port)
    saved = Path(args.scratch) / "bench.json"
    server.start()

    from routers import scan
    from services import archive_health

    pace = {"seconds": 0.0}
    download = scan.scrape_snapshots

    async def paced(snapshots, job_id, on_page=None, **options):
        async def slowly(page):
            if pace["seconds"]:
                await asyncio.sleep(pace["seconds"])
            if on_page is not None:
                await on_page(page)
        return await download(snapshots, job_id, on_page=slowly, **options)

    scan.scrape_snapshots = paced

    if args.resume:
        kept = json.loads(saved.read_text("utf-8"))
        server.state = kept["state"]
        for key, value in kept["own"].items():
            setattr(server, key, value)
        # The ids of the scans to come must not be those of the scans kept.
        import store
        for _ in range(500):
            store.generate_url_id()

    def status() -> dict:
        return {"base": server.base_url, "state": server.state, "ids": server.ids, "blocked": server.guard.blocked,
                "cookie": getattr(server, "cookie", None), "sessions": getattr(server, "sessions", {})}

    async def pause(seconds: float) -> None:
        # The breaker as a run of refusals leaves it, without the refusals.
        archive_health._open_until = time.time() + seconds if seconds else 0.0

    say(**status())
    for line in sys.stdin:
        try:
            order = json.loads(line)
            what = order.get("do")
            if what == "stop":
                break
            if what == "advance":
                server.advance(order["state"])
            elif what == "pace":
                pace["seconds"] = float(order["seconds"])
            elif what == "pause":
                server._call(pause(float(order["seconds"])))
            elif what == "save":
                own = {k: getattr(server, k) for k in ("ids", "cookie", "sessions", "users", "_as") if hasattr(server, k)}
                saved.write_text(json.dumps({"state": server.state, "own": own}), "utf-8")
            elif what != "status":
                raise ValueError(f"unknown order {what!r}")
            say(**status())
        except Exception as exc:  # noqa: BLE001  (said to the bench, which decides)
            say(error=f"{type(exc).__name__}: {exc}")
    server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(_main())

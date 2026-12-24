"""CLI: python -m agent.run AAPL  ->  briefs/AAPL_<date>.md, live progress, cost + time."""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent.llm import new_tracker
from agent.stream import stream_run
from agent.tracing import finish_trace, get_callbacks
from app.config import get_settings


async def run(query: str, out_dir: Path | None = None, live: bool = True) -> dict[str, Any]:
    s = get_settings()
    tracker = new_tracker()
    callbacks = get_callbacks()
    t0 = time.perf_counter()
    state: dict[str, Any] = {}

    async for ev in stream_run(query, tracker, callbacks):
        if ev["type"] == "final":
            state = ev["state"]
        elif not live:
            continue
        elif ev["type"] == "node_start":
            print(f"\n[{ev['t']:6.1f}s] >> {ev['node']} started", flush=True)
        elif ev["type"] == "node_end":
            print(f"\n[{ev['t']:6.1f}s] OK {ev['node']} done", flush=True)
        elif ev["type"] == "section_start":
            print(f"\n[{ev['t']:6.1f}s]    writing {ev['section']}:\n    ", end="", flush=True)
        elif ev["type"] == "token":
            print(ev["text"].replace("\n", "\n    "), end="", flush=True)
    if live:
        print(flush=True)

    elapsed = time.perf_counter() - t0
    trace_id = finish_trace(callbacks, tracker, elapsed)

    path = None
    if state.get("brief_md"):
        out = out_dir or s.briefs_dir
        out.mkdir(parents=True, exist_ok=True)
        ticker = state["company"]["ticker"]
        path = out / f"{ticker}_{datetime.now(UTC):%Y-%m-%d}.md"
        path.write_text(state["brief_md"], encoding="utf-8")
    return {
        "state": state,
        "path": path,
        "elapsed": elapsed,
        "tracker": tracker,
        "trace_id": trace_id,
    }


def citation_stats(md: str, valid_ids: set[str]) -> tuple[int, list[str]]:
    cited = re.findall(r"\[(S\d+)\]", md)
    return len(cited), sorted(set(cited) - valid_ids, key=lambda s: int(s[1:]))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Generate a cited investment brief for a US company.")
    p.add_argument("query", help="Ticker or company name, e.g. AAPL or 'Microsoft'")
    p.add_argument("--out", type=Path, default=None, help="Output directory (default: briefs/)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--quiet", action="store_true", help="No live streaming; just the summary")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else (logging.INFO if args.quiet else logging.WARNING),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("httpx", "httpcore", "yfinance", "primp", "ddgs", "urllib3", "peewee"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    r = asyncio.run(run(args.query, args.out, live=not args.quiet))
    st, tracker = r["state"], r["tracker"]

    if not st.get("company"):
        print(f"\nCould not resolve {args.query!r}.", file=sys.stderr)
        for c in st.get("candidates") or []:
            print(f"  - {c['ticker']:6} {c['name']}", file=sys.stderr)
        if st.get("candidates"):
            print("Re-run with one of the tickers above.", file=sys.stderr)
        return 2

    valid = {s["id"] for s in st["analysis"]["sources"]}
    n_cites, bad = citation_stats(st["brief_md"], valid)
    print("\n" + "=" * 64)
    print(f"Brief:     {r['path']}")
    print(f"Time:      {r['elapsed']:.1f}s")
    print(
        f"Cost:      ${tracker.usd:.4f}  ({tracker.tokens:,} tokens; budget ${tracker.budget_usd:.2f})"
    )
    for node, n in sorted(tracker.by_node.items()):
        print(
            f"   {node:28} ${n['usd']:.4f}  {int(n['tokens']):>7,} tok  {int(n['calls'])} call(s)"
        )
    print(f"Sources:   {len(valid)}   citations in brief: {n_cites}   unknown IDs: {bad or 'none'}")
    if st.get("errors"):
        print(
            f"Degraded:  {len(st['errors'])} note(s): " + " | ".join(e[:90] for e in st["errors"])
        )
    if r["trace_id"]:
        print(f"Trace:     {r['trace_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

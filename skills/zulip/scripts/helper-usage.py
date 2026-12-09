#!/usr/bin/env python3
"""Print how much the helpers on this box were used, as JSON, without spending a token.

Reads local records only:
  Copilot  ~/.copilot/session-store.db (read-only): turns (sessions), model calls, AI credits
  Qwen     ~/.local/state/qwen-usage.tsv (written by ~/bin/ask-qwen): calls, failures, seconds

Windows: today (local midnight) and the last 7 days. A source that is missing is
left out; nothing at all prints {"sections": []} and exits 0 (the bridge then posts
nothing). Prints counts only: no prompts, no replies, no session ids.
Python standard library only. Used by zulip-bridge.py (usage parse: "tally").

  helper-usage.py [--copilot-db PATH] [--qwen-log PATH] [--label-copilot TEXT] [--label-qwen TEXT]
"""
import argparse
import csv
import datetime
import json
import os
import sqlite3
import sys
import urllib.parse

DAY = 86400


def windows(now):
    midnight = datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return (("today", midnight), ("7 days", now - 7 * DAY))


def parse_time(text):
    """ISO time ('2026-12-08T18:19:36.142Z' or with an offset) as epoch seconds; None if unreadable."""
    try:
        t = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return t.timestamp()


def copilot(db, now):
    if not os.path.isfile(db):
        return None
    con = sqlite3.connect(f"file:{urllib.parse.quote(db)}?mode=ro", uri=True, timeout=5)
    try:
        events = [(parse_time(c), s, n or 0) for c, s, n in
                  con.execute("SELECT created_at, session_id, total_nano_aiu FROM assistant_usage_events")]
    finally:
        con.close()
    rows = []
    for label, start in windows(now):
        hit = [e for e in events if e[0] is not None and e[0] >= start]
        credits = sum(e[2] for e in hit) / 1e9
        turns = len({e[1] for e in hit})
        rows.append([label, f"{turns} turn{'' if turns == 1 else 's'} · {len(hit)} model calls · {credits:.1f} AI credits"])
    return rows


def qwen(log, now):
    if not os.path.isfile(log):
        return None
    calls = []
    with open(log, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            at = parse_time(r.get("time"))
            if at is None:
                continue
            try:
                secs = int(str(r.get("secs") or "0").rstrip("s"))
            except ValueError:
                secs = 0
            calls.append((at, str(r.get("exit")).strip() == "0", secs))
    rows = []
    for label, start in windows(now):
        hit = [c for c in calls if c[0] >= start]
        failed = sum(1 for c in hit if not c[1])
        busy = sum(c[2] for c in hit)
        text = f"{len(hit)} call" + ("" if len(hit) == 1 else "s") + (f" ({failed} failed)" if failed else "")
        text += f" · {busy // 60}m {busy % 60}s working" if hit else ""
        rows.append([label, text])
    return rows


def main(argv):
    home = os.path.expanduser("~")
    p = argparse.ArgumentParser()
    p.add_argument("--copilot-db", default=os.path.join(home, ".copilot", "session-store.db"))
    p.add_argument("--qwen-log", default=os.path.join(home, ".local", "state", "qwen-usage.tsv"))
    p.add_argument("--label-copilot", default="Copilot")
    p.add_argument("--label-qwen", default="Qwen")
    a = p.parse_args(argv)
    a.copilot_db, a.qwen_log = os.path.expanduser(a.copilot_db), os.path.expanduser(a.qwen_log)
    now = datetime.datetime.now().timestamp()
    sections = []
    for name, read, path in ((a.label_copilot, copilot, a.copilot_db), (a.label_qwen, qwen, a.qwen_log)):
        try:
            rows = read(path, now)
        except (OSError, sqlite3.Error, csv.Error) as e:
            print(f"{name}: {e}", file=sys.stderr)
            rows = None
        if rows is not None:
            sections.append({"name": name, "rows": rows})
    print(json.dumps({"sections": sections}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

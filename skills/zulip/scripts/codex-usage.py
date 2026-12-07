#!/usr/bin/env python3
"""Print the Codex (ChatGPT plan) rate limits as JSON, without spending a token.

Asks the local `codex app-server` over stdio for account/rateLimits/read and
prints only what a quota board needs: plan, and per limit the percentage used,
window length and reset time. No account id, no credit ids. Exit 1 on failure.
Python standard library only. Used by zulip-bridge.py (usage parse: "codex").
"""
import json
import select
import subprocess
import sys
import time

TIMEOUT = 20


def ask(proc, msg_id, method, params=None):
    msg = {"id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    end = time.time() + TIMEOUT
    while time.time() < end:
        ready, _, _ = select.select([proc.stdout], [], [], max(0, end - time.time()))
        if not ready:
            break
        line = proc.stdout.readline()
        if not line:
            break
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if isinstance(reply, dict) and reply.get("id") == msg_id:
            return reply.get("result")
    return None


def slim(result):
    """Keep plan, percentages, windows and reset times; drop everything else."""
    limits, plan = [], None
    by_id = result.get("rateLimitsByLimitId") or {}
    if not by_id and result.get("rateLimits"):
        by_id = {"codex": result["rateLimits"]}
    for limit_id, lim in by_id.items():
        if not isinstance(lim, dict):
            continue
        plan = plan or lim.get("planType")
        for slot in ("primary", "secondary"):
            w = lim.get(slot)
            if isinstance(w, dict) and w.get("usedPercent") is not None:
                limits.append({"limit": lim.get("limitName") or limit_id, "used_percent": w["usedPercent"],
                               "window_minutes": w.get("windowDurationMins"), "resets_at": w.get("resetsAt")})
    return {"plan": plan, "limits": limits}


def main():
    proc = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        if ask(proc, 1, "initialize", {"clientInfo": {"name": "codex-usage", "title": "codex-usage", "version": "1"}}) is None:
            sys.exit("codex app-server did not answer initialize")
        proc.stdin.write(json.dumps({"method": "initialized"}) + "\n")
        proc.stdin.flush()
        result = ask(proc, 2, "account/rateLimits/read")
        if not isinstance(result, dict):
            sys.exit("codex app-server gave no rate limits (not logged in with ChatGPT?)")
        print(json.dumps(slim(result)))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()

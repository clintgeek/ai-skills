#!/usr/bin/env python3
"""Zero-dependency Zulip CLI for AI agents (works on Linux & macOS).

Credential lookup order:
  1. --rc <path>
  2. --as <agent> / $ZULIP_AGENT  (~/.config/zulip/bots/<agent>.zuliprc, or $ZULIP_BOTS_DIR)
  3. $ZULIP_RC
  4. ~/.config/zulip/zuliprc
  5. $ZULIP_SITE + $ZULIP_EMAIL + $ZULIP_API_KEY
"""

import argparse
import base64
import configparser
import datetime
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def get_bot_dirs():
    dirs = [os.path.expanduser("~/.config/zulip/bots")]
    extra = os.environ.get("ZULIP_BOTS_DIR", "")
    for entry in extra.split(os.pathsep):
        entry = entry.strip()
        if entry:
            expanded = os.path.expanduser(entry)
            if expanded not in dirs:
                dirs.append(expanded)
    return dirs


BOT_DIRS = get_bot_dirs()
DEFAULT_RC = os.path.expanduser("~/.config/zulip/zuliprc")


def resolve_credentials(rc_arg, agent_arg):
    if rc_arg:
        path = os.path.expanduser(rc_arg)
        if not os.path.isfile(path):
            sys.exit(f"ERROR: zuliprc not found: {path}")
        return ("rc", path)

    agent = agent_arg or os.environ.get("ZULIP_AGENT")
    if agent:
        for d in BOT_DIRS:
            cand = os.path.join(d, f"{agent}.zuliprc")
            if os.path.isfile(cand):
                return ("rc", cand)
        sys.exit(
            f"ERROR: No zuliprc found for agent '{agent}'. "
            f"Checked: {', '.join(BOT_DIRS)}"
        )

    env_rc = os.environ.get("ZULIP_RC")
    if env_rc:
        path = os.path.expanduser(env_rc)
        if not os.path.isfile(path):
            sys.exit(f"ERROR: $ZULIP_RC not found: {path}")
        return ("rc", path)

    if os.path.isfile(DEFAULT_RC):
        return ("rc", DEFAULT_RC)

    env_site = os.environ.get("ZULIP_SITE", "").strip()
    env_email = os.environ.get("ZULIP_EMAIL", "").strip()
    env_key = os.environ.get("ZULIP_API_KEY", "").strip()
    if env_site and env_email and env_key:
        return ("env", (env_site, env_email, env_key))

    available = list_local_bots()
    hint = f" Available bots: {', '.join(available)}" if available else ""
    sys.exit(
        "ERROR: No Zulip credentials selected. Pass --as <agent>, set $ZULIP_AGENT, "
        f"create {DEFAULT_RC}, or set $ZULIP_SITE/$ZULIP_EMAIL/$ZULIP_API_KEY.{hint}"
    )


def list_local_bots():
    found = set()
    for d in BOT_DIRS:
        if os.path.isdir(d):
            for name in os.listdir(d):
                if name.endswith(".zuliprc"):
                    found.add(name[:-8])
    return sorted(found)


class ZulipClient:
    def __init__(self, creds):
        kind, payload = creds
        if kind == "rc":
            cfg = configparser.ConfigParser()
            cfg.read(payload)
            if "api" not in cfg:
                sys.exit(f"ERROR: Invalid zuliprc (missing [api] section): {payload}")
            self.email = cfg["api"]["email"].strip()
            self.key = cfg["api"]["key"].strip()
            self.site = cfg["api"]["site"].strip().rstrip("/")
        else:
            site, email, key = payload
            self.site = site.rstrip("/")
            self.email = email
            self.key = key
        token = base64.b64encode(f"{self.email}:{self.key}".encode()).decode()
        self.headers = {
            "Authorization": f"Basic {token}",
            "User-Agent": "zulip-chat/1.0",
        }

    def request(self, method, path, params=None, timeout=20):
        try:
            body = self._request_raw(method, path, params=params, timeout=timeout)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                err = json.loads(raw)
                msg = err.get("msg", raw)
            except Exception:
                msg = raw
            sys.exit(f"ERROR: HTTP {e.code} from {path}: {msg}")
        except urllib.error.URLError as e:
            sys.exit(f"ERROR: Could not reach {self.site}: {e.reason}")

        if body.get("result") != "success":
            sys.exit(f"ERROR: Zulip API error on {path}: {body.get('msg', body)}")
        return body

    def _request_raw(self, method, path, params=None, timeout=20):
        url = f"{self.site}/api/v1{path}"
        data = None
        if method in ("GET", "DELETE") and params:
            url += "?" + urllib.parse.urlencode(params)
        elif params is not None:
            data = urllib.parse.urlencode(params).encode("utf-8")

        req = urllib.request.Request(url, data=data, headers=self.headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_stream_id(self, channel_name):
        ch = channel_name.lstrip("#")
        res = self.request("GET", "/get_stream_id", {"stream": ch})
        return res["stream_id"]


def fmt_ts(epoch):
    dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc).astimezone()
    return dt.strftime("%Y-%m-%d %H:%M %Z")


def read_message_body(inline_parts, use_stdin):
    if use_stdin or (not inline_parts) or (inline_parts == ["-"]):
        if sys.stdin.isatty() and not use_stdin:
            sys.exit("ERROR: Provide a message argument or pipe text via stdin.")
        content = sys.stdin.read().strip()
    else:
        content = " ".join(inline_parts).strip()
    if not content:
        sys.exit("ERROR: Message content is empty.")
    return content


def cmd_bots(_args):
    bots = list_local_bots()
    if os.path.isfile(DEFAULT_RC):
        print(f"Default: {DEFAULT_RC}")
    if bots:
        print("Bots:    " + ", ".join(bots))
    else:
        print("No bot zuliprc files found in " + ", ".join(BOT_DIRS))


def cmd_whoami(client, args):
    me = client.request("GET", "/users/me")
    if args.json:
        print(json.dumps(me, indent=2))
        return
    print(f"Name:  {me.get('full_name')}")
    print(f"Email: {me.get('email')}")
    print(f"Site:  {client.site}")
    print(f"Bot:   {me.get('is_bot')}")


def cmd_channels(client, args):
    res = client.request("GET", "/users/me/subscriptions")
    subs = sorted(res.get("subscriptions", []), key=lambda s: s["name"].lower())
    if args.json:
        print(json.dumps(subs, indent=2))
        return
    for s in subs:
        desc = s.get("description", "").strip()
        print(f"#{s['name']:<16} {desc}")


def cmd_topics(client, args):
    ch = args.channel.lstrip("#")
    stream_id = client.get_stream_id(ch)
    res = client.request("GET", f"/users/me/{stream_id}/topics")
    topics = res.get("topics", [])
    if args.json:
        print(json.dumps(topics, indent=2))
        return
    if not topics:
        print(f"No topics yet in #{ch}.")
        return
    for t in topics[: args.limit]:
        print(f"[last #{t['max_id']}] {t['name']}")


def print_messages(messages, show_location=False):
    if not messages:
        print("(no messages)")
        return
    for m in messages:
        loc = ""
        if show_location:
            if m.get("type") == "stream":
                loc = f" | #{m.get('display_recipient')} > {m.get('subject')}"
            else:
                loc = " | DM"
        print(
            f"--- [#{m['id']}] {fmt_ts(m['timestamp'])} | "
            f"{m.get('sender_full_name')} ({m.get('sender_email')}){loc} ---"
        )
        print(m.get("content", "").rstrip())
        print()


def cmd_read(client, args):
    ch = args.channel.lstrip("#")
    narrow = [
        {"operator": "channel", "operand": ch},
        {"operator": "topic", "operand": args.topic},
    ]
    params = {
        "narrow": json.dumps(narrow),
        "apply_markdown": "false",
    }
    if args.after is not None:
        params["anchor"] = str(args.after)
        params["num_before"] = "0"
        params["num_after"] = str(args.limit)
        params["include_anchor"] = "false"
    else:
        params["anchor"] = "newest"
        params["num_before"] = str(args.limit)
        params["num_after"] = "0"

    res = client.request("GET", "/messages", params)
    msgs = res.get("messages", [])
    if args.json:
        print(json.dumps(msgs, indent=2))
        return
    print_messages(msgs, show_location=False)


def cmd_recent(client, args):
    params = {
        "anchor": "newest",
        "num_before": str(args.limit),
        "num_after": "0",
        "apply_markdown": "false",
    }
    if args.channel:
        ch = args.channel.lstrip("#")
        params["narrow"] = json.dumps([{"operator": "channel", "operand": ch}])
    res = client.request("GET", "/messages", params)
    msgs = res.get("messages", [])
    if args.json:
        print(json.dumps(msgs, indent=2))
        return
    print_messages(msgs, show_location=True)


def cmd_post(client, args):
    ch = args.channel.lstrip("#")
    content = read_message_body(args.message, args.stdin)
    res = client.request(
        "POST",
        "/messages",
        {
            "type": "stream",
            "to": ch,
            "topic": args.topic,
            "content": content,
        },
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return
    msg_id = res.get("id")
    url = res.get("message_url", f"{client.site}/#narrow/channel/{ch}/topic/{args.topic}/near/{msg_id}")
    print(f"Posted [#{msg_id}] to #{ch} > {args.topic}: {url}")


def cmd_edit(client, args):
    content = read_message_body(args.message, args.stdin)
    res = client.request("PATCH", f"/messages/{args.message_id}", {"content": content})
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print(f"Edited [#{args.message_id}]")


def cmd_join(client, args):
    names = [c.lstrip("#") for c in args.channel if c.lstrip("#")]
    # Zulip's subscribe call creates a channel that does not exist, so a typo
    # would open a new one. Look each name up first and refuse if it is missing.
    for n in names:
        try:
            found = client._request_raw("GET", "/get_stream_id", {"stream": n})
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            found = {}
        if found.get("result") != "success":
            sys.exit(f"ERROR: no channel named #{n} (join never creates one)")
    res = client.request(
        "POST",
        "/users/me/subscriptions",
        {"subscriptions": json.dumps([{"name": n} for n in names])},
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return
    joined = [c for chans in res.get("subscribed", {}).values() for c in chans]
    already = [c for chans in res.get("already_subscribed", {}).values() for c in chans]
    refused = res.get("unauthorized", [])
    if joined:
        print("Joined: " + ", ".join(f"#{c}" for c in joined))
    if already:
        print("Already in: " + ", ".join(f"#{c}" for c in already))
    if refused:
        sys.exit("ERROR: not allowed to join: " + ", ".join(f"#{c}" for c in refused))


def cmd_dm(client, args):
    content = read_message_body(args.message, args.stdin)
    res = client.request(
        "POST",
        "/messages",
        {
            "type": "direct",
            "to": json.dumps([args.recipient]),
            "content": content,
        },
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print(f"Sent DM [#{res.get('id')}] to {args.recipient}")


def _parse_wake_on(specs):
    """Turn --wake-on specs into a list of (kind, value) rules. Any one rule matching wakes."""
    rules = []
    for spec in specs or []:
        kind, _, value = spec.partition(":")
        kind = kind.strip().lower()
        if kind == "dm" and not value:
            rules.append(("dm", None))
        elif kind == "from" and value.strip():
            rules.append(("from", value.strip().lower()))
        elif kind in ("channel", "topic") and value.strip().lstrip("#"):
            rules.append((kind, value.strip().lstrip("#").lower()))
        elif kind == "word" and value.strip():
            rules.append(("re", re.compile(r"(?<!\w)" + re.escape(value.strip()) + r"(?!\w)", re.IGNORECASE)))
        elif kind == "re" and value:
            try:
                rules.append(("re", re.compile(value)))
            except re.error as e:
                sys.exit(f"ERROR: bad --wake-on pattern {value!r}: {e}")
        else:
            sys.exit(f"ERROR: bad --wake-on {spec!r}: use from:<email>, channel:<name>, topic:<name>, word:<text>, re:<pattern> or dm")
    return rules


def _wakes(msg, rules):
    if not rules:
        return True
    for kind, value in rules:
        if kind == "dm" and msg.get("type") != "stream":
            return True
        if kind == "from" and msg.get("sender_email", "").lower() == value:
            return True
        if kind == "channel" and msg.get("type") == "stream":
            recipient = msg.get("display_recipient")
            if isinstance(recipient, str) and recipient.lower() == value:
                return True
        if kind == "topic" and msg.get("type") == "stream" and (msg.get("subject") or "").lower() == value:
            return True
        if kind == "re" and value.search(msg.get("content") or ""):
            return True
    return False


def _matches_watch(msg, my_email, channels_lower, topic_lower, include_self, wake_rules=None):
    if not include_self and msg.get("sender_email", "").lower() == my_email:
        return False
    if not _wakes(msg, wake_rules):
        return False
    mtype = msg.get("type")
    if channels_lower:
        if mtype != "stream":
            return False
        recipient = msg.get("display_recipient")
        if not isinstance(recipient, str) or recipient.lower() not in channels_lower:
            return False
    if topic_lower is not None:
        if mtype != "stream":
            return False
        if (msg.get("subject") or "").lower() != topic_lower:
            return False
    return True


def _emit_watch_messages(msgs, as_json):
    if as_json:
        print(json.dumps(msgs if len(msgs) != 1 else msgs[0], indent=2), flush=True)
    else:
        print_messages(msgs, show_location=True)
        sys.stdout.flush()


def cmd_watch(client, args):
    my_email = client.email.lower()
    channels = [c.lstrip("#") for c in (args.channel or []) if c.lstrip("#")]
    channels_lower = {c.lower() for c in channels}
    topic_lower = args.topic.lower() if args.topic else None
    deadline = (time.monotonic() + args.timeout) if args.timeout else None
    wake_rules = _parse_wake_on(args.wake_on)

    def register_queue():
        return client.request(
            "POST",
            "/register",
            {
                "event_types": json.dumps(["message"]),
                "apply_markdown": "false",
            },
            timeout=20,
        )

    def delete_queue(qid):
        try:
            client._request_raw("DELETE", "/events", {"queue_id": qid}, timeout=3)
        except Exception:
            pass

    reg = register_queue()
    queue_id = reg["queue_id"]
    last_event_id = reg["last_event_id"]

    scope = ", ".join(f"#{c}" for c in channels) if channels else "all channels + DMs"
    if args.topic:
        scope += f" > {args.topic}"
    print(f"Watching {scope} as {client.email}...", file=sys.stderr, flush=True)

    try:
        # Catch up any messages posted between a prior watch exit and this registration.
        if args.after is not None:
            params = {
                "anchor": str(args.after),
                "num_before": "0",
                # A filter may skip most of the backlog, so look further back for a match.
                "num_after": "200" if wake_rules else "25",
                "include_anchor": "false",
                "apply_markdown": "false",
            }
            if len(channels) == 1:
                narrow = [{"operator": "channel", "operand": channels[0]}]
                if args.topic:
                    narrow.append({"operator": "topic", "operand": args.topic})
                params["narrow"] = json.dumps(narrow)
            res = client.request("GET", "/messages", params, timeout=20)
            backlog = [
                m for m in res.get("messages", [])
                if _matches_watch(m, my_email, channels_lower, topic_lower, args.include_self, wake_rules)
            ]
            if backlog:
                _emit_watch_messages(backlog, args.json)
                if not args.stream:
                    return

        consecutive_errors = 0
        while True:
            req_timeout = 110
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    sys.exit(124)
                req_timeout = max(1, min(110, remaining))

            try:
                res = client._request_raw(
                    "GET",
                    "/events",
                    {"queue_id": queue_id, "last_event_id": str(last_event_id)},
                    timeout=req_timeout,
                )
                consecutive_errors = 0
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", errors="replace")
                if "BAD_EVENT_QUEUE_ID" in raw:
                    reg = register_queue()
                    queue_id = reg["queue_id"]
                    last_event_id = reg["last_event_id"]
                    continue
                sys.exit(f"ERROR: HTTP {e.code} from /events: {raw}")
            except (TimeoutError, socket.timeout):
                if deadline is not None and time.monotonic() >= deadline:
                    sys.exit(124)
                continue
            except urllib.error.URLError as e:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    sys.exit(f"ERROR: Lost connection to {client.site}: {e.reason}")
                time.sleep(min(5, consecutive_errors))
                continue

            if res.get("result") != "success":
                if res.get("code") == "BAD_EVENT_QUEUE_ID":
                    reg = register_queue()
                    queue_id = reg["queue_id"]
                    last_event_id = reg["last_event_id"]
                    continue
                sys.exit(f"ERROR: Zulip API error on /events: {res.get('msg', res)}")

            matched = []
            for ev in res.get("events", []):
                ev_id = ev.get("id")
                if ev_id is not None and ev_id > last_event_id:
                    last_event_id = ev_id
                if ev.get("type") != "message":
                    continue
                msg = ev.get("message", {})
                if _matches_watch(msg, my_email, channels_lower, topic_lower, args.include_self, wake_rules):
                    matched.append(msg)

            if matched:
                _emit_watch_messages(matched, args.json)
                if not args.stream:
                    return
    except KeyboardInterrupt:
        return
    finally:
        delete_queue(queue_id)


def build_parser():
    p = argparse.ArgumentParser(
        prog="zulip-chat",
        description="Zero-dependency Zulip CLI for AI agents (Linux & macOS)",
    )
    p.add_argument("--as", dest="agent", help="Bot short name matching <name>.zuliprc in ~/.config/zulip/bots/")
    p.add_argument("--rc", help="Explicit path to a .zuliprc file")
    p.add_argument("--json", action="store_true", help="Output raw JSON")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("bots", help="List locally available bot credentials")
    sub.add_parser("whoami", help="Verify active bot identity")
    sub.add_parser("channels", help="List subscribed channels")

    pt = sub.add_parser("topics", help="List topics in a channel")
    pt.add_argument("channel", help="Channel name (with or without #)")
    pt.add_argument("--limit", type=int, default=20, help="Max topics to display")

    pr = sub.add_parser("read", help="Read messages in a channel topic")
    pr.add_argument("channel", help="Channel name")
    pr.add_argument("topic", help="Topic name")
    pr.add_argument("--limit", type=int, default=25, help="Max messages to fetch")
    pr.add_argument("--after", type=int, default=None, help="Only messages after this message ID")

    prec = sub.add_parser("recent", help="Read recent messages across org or one channel")
    prec.add_argument("--channel", help="Optional channel filter")
    prec.add_argument("--limit", type=int, default=15, help="Max messages to fetch")

    pp = sub.add_parser("post", help="Post a message to a channel topic")
    pp.add_argument("channel", help="Channel name")
    pp.add_argument("topic", help="Topic name")
    pp.add_argument("--stdin", action="store_true", help="Read message body from stdin")
    pp.add_argument("message", nargs="*", help="Message body (or omit/pipe stdin)")

    pe = sub.add_parser("edit", help="Replace the text of one of your own messages")
    pe.add_argument("message_id", type=int, help="ID of the message to edit")
    pe.add_argument("--stdin", action="store_true", help="Read the new body from stdin")
    pe.add_argument("message", nargs="*", help="New body (or omit/pipe stdin)")

    pj = sub.add_parser("join", help="Subscribe to one or more existing public channels")
    pj.add_argument("channel", nargs="+", help="Channel name(s)")

    pd = sub.add_parser("dm", help="Send a direct message")
    pd.add_argument("recipient", help="Recipient email address")
    pd.add_argument("--stdin", action="store_true", help="Read message body from stdin")
    pd.add_argument("message", nargs="*", help="Message body (or omit/pipe stdin)")

    pw = sub.add_parser("watch", help="Block on real-time Zulip events until a matching message arrives")
    pw.add_argument("--channel", action="append", help="Channel to watch (repeatable; default: all channels + DMs)")
    pw.add_argument("--topic", help="Optional topic filter (case-insensitive)")
    pw.add_argument("--after", type=int, default=None, help="Also emit any matching messages already posted after this ID")
    pw.add_argument(
        "--wake-on",
        action="append",
        metavar="RULE",
        help="Only wake for messages matching a rule (repeatable; any one match wakes): "
        "from:<sender email>, channel:<name>, topic:<name>, word:<whole word, any case>, "
        "re:<Python regex on the text>, dm. "
        "Other messages are skipped without output; read them with 'recent' when you next wake",
    )
    pw.add_argument("--include-self", action="store_true", help="Also wake up on own messages")
    pw.add_argument("--stream", action="store_true", help="Keep watching continuously instead of exiting on first match")
    pw.add_argument("--timeout", type=float, default=None, help="Optional overall timeout in seconds (exits 124)")

    return p


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd == "bots":
        cmd_bots(args)
        return

    creds = resolve_credentials(args.rc, args.agent)
    client = ZulipClient(creds)

    dispatch = {
        "whoami": cmd_whoami,
        "channels": cmd_channels,
        "topics": cmd_topics,
        "read": cmd_read,
        "recent": cmd_recent,
        "post": cmd_post,
        "edit": cmd_edit,
        "join": cmd_join,
        "dm": cmd_dm,
        "watch": cmd_watch,
    }
    dispatch[args.cmd](client, args)


if __name__ == "__main__":
    main()

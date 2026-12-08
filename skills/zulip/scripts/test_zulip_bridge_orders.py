"""Work orders (#1061): the owner's ticket is the permission, inside its topic.

Run: python3 test_zulip_bridge_orders.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_zulip_bridge as tb  # noqa: E402

zb, msg, drain, make_agent = tb.zb, tb.msg, tb.drain, tb.make_agent
OWNER, MANAGER, OTHER_BOT = tb.OWNER, tb.MANAGER, tb.OTHER_BOT
DENY = ["--disallowedTools"] + list(zb.ORDER_DENY_CLAUDE)
_TMP = tempfile.mkdtemp(prefix="wo-sandbox-")
atexit.register(shutil.rmtree, _TMP, True)


def sandbox_file(name="sandbox.json", **changes):
    """A sandbox settings file: the safe one, with any top-level sandbox keys changed."""
    box = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
           "network": {"allowedDomains": []}}
    box.update(changes)
    path = os.path.join(_TMP, name)
    with open(path, "w") as f:
        json.dump({"sandbox": box, "disableAllHooks": True}, f)
    return path


SANDBOX = sandbox_file()
WORKDIR = os.path.join(_TMP, "work")
os.makedirs(WORKDIR)
SAFE = ["--restricted", "--strict-mcp-config", "--settings", SANDBOX]
ORDER_CMD = ["claude", "-p", "--permission-mode", "acceptEdits"] + SAFE + DENY


def agent(**conf):
    cmds = {"working": ["true"], "readonly": ["true"], "order": ORDER_CMD}
    cmds.update(conf.pop("commands", {}))
    conf.setdefault("workdir", WORKDIR)
    return make_agent(commands=cmds, **conf)


def open_order(a, text="work order: qwen — write the parser tests", mid=50, topic="parser", age=0, sender=OWNER):
    a.handle(msg(mid, sender, text, topic=topic, age=age))
    drain(a)
    a.calls.clear()
    a.zulip.posts.clear()


def ask(a, sender=MANAGER, text="Qwen: please add the edge cases", topic="parser", mid=60, age=0):
    a.handle(msg(mid, sender, text, topic=topic, age=age))
    drain(a)
    return [c[0] for c in a.calls]


class Parsing(unittest.TestCase):
    def test_the_first_line_opens_an_order(self):
        self.assertEqual(zb.parse_work_order("work order: qwen, codex — the parser\nmore words"),
                         {"agents": ["qwen", "codex"], "scope": "the parser", "days": 14})

    def test_days_and_the_cap(self):
        self.assertEqual(zb.parse_work_order("Work Order: qwen - parser for 3d")["days"], 3)
        self.assertEqual(zb.parse_work_order("work order: qwen -- parser for 90 days")["days"], 30)

    def test_bold_is_fine(self):
        self.assertEqual(zb.parse_work_order("**work order: qwen — parser**")["agents"], ["qwen"])

    def test_only_the_first_line(self):
        self.assertIsNone(zb.parse_work_order("hello\nwork order: qwen — parser"))

    def test_never_from_a_quote_or_code(self):
        for text in ("> work order: qwen — parser", "```\nwork order: qwen — parser\n```",
                     "`work order: qwen — parser`"):
            self.assertIsNone(zb.parse_work_order(text), text)

    def test_needs_agents_and_a_scope(self):
        for text in ("work order: — parser", "work order: qwen —", "work order: qwen", "work order: q!x — parser"):
            self.assertIsNone(zb.parse_work_order(text), text)

    def test_closing(self):
        self.assertEqual(zb.parse_work_order("work order closed."), {"close": True})
        self.assertIsNone(zb.parse_work_order("is the work order closed?"))


class Opening(unittest.TestCase):
    def test_only_the_owner_opens_one(self):
        a = agent()
        open_order(a, sender=MANAGER)
        open_order(a, sender=OTHER_BOT, mid=51)
        self.assertEqual(a.state.work_orders(), [])
        self.assertEqual(ask(a), [zb.READONLY])

    def test_a_quoted_order_opens_nothing(self):
        a = agent()
        open_order(a, text="> work order: qwen — write the parser tests")
        self.assertEqual(ask(a), [zb.READONLY])

    def test_the_owner_opens_one_and_it_is_kept_in_state(self):
        a = agent()
        open_order(a)
        [rec] = a.state.work_orders()
        self.assertEqual((rec["id"], rec["topic"], rec["agents"]), (50, "parser", ["qwen"]))
        again = zb.State(a.state.path).work_orders()
        self.assertEqual(len(again), 1)   # survives a restart


class WhatItAllows(unittest.TestCase):
    def test_right_topic_delegator_named_agent_is_an_order_turn(self):
        a = agent()
        open_order(a)
        self.assertEqual(ask(a), [zb.ORDER])

    def test_each_condition_on_its_own(self):
        cases = {
            "another topic": dict(topic="elsewhere"),
            "not a delegator": dict(sender=OTHER_BOT),
        }
        for why, kw in cases.items():
            a = agent()
            open_order(a)
            self.assertEqual(ask(a, **kw), [zb.READONLY], why)

    def test_an_agent_the_order_does_not_name(self):
        a = agent()
        open_order(a, text="work order: codex — write the parser tests")
        self.assertEqual(ask(a), [zb.READONLY])

    def test_a_message_that_does_not_name_the_agent_starts_nothing(self):
        a = agent()
        open_order(a)
        self.assertEqual(ask(a, text="the parser is coming along"), [])

    def test_direct_messages_stay_read_only(self):
        a = agent()
        open_order(a)
        a.handle(msg(60, MANAGER, "Qwen: do it", dm=True)); drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.READONLY])

    def test_no_order_command_means_read_only(self):
        a = make_agent()
        open_order(a)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_no_turn_count_and_no_12_hour_clock(self):
        a = agent()
        open_order(a, age=3 * 86400)
        kinds = []
        for i in range(12):
            a.bot_turn_times.clear()       # the separate bot-chain brake is not what is tested here
            kinds += ask(a, mid=100 + i)
            a.calls.clear()
        self.assertEqual(kinds, [zb.ORDER] * 12)

    def test_the_bot_chain_brake_still_applies(self):
        a = agent()
        open_order(a)
        kinds = []
        for i in range(5):
            kinds += ask(a, mid=100 + i)
            a.calls.clear()
        self.assertEqual(kinds, [zb.ORDER] * zb.BOT_CHAIN_LIMIT)

    def test_the_prompt_names_the_order_and_the_limits(self):
        a = agent()
        open_order(a)
        ask(a)
        a.handle(msg(61, MANAGER, "Qwen: one more", topic="parser")); drain(a)
        prompt = a.calls[-1][1]
        self.assertIn("work order #50: write the parser tests", prompt)
        self.assertIn("risky actions", prompt)
        self.assertNotIn("=== The owner's order ===", prompt)

    def test_the_old_order_reference_path_is_unchanged(self):
        a = agent()
        a.zulip.by_id[100] = msg(100, OWNER, "please get the parser tests written", topic="parser")
        self.assertEqual(ask(a, text="Qwen: [order #100] write them"), [zb.WORKING])


class Ending(unittest.TestCase):
    def test_close(self):
        a = agent()
        open_order(a)
        open_order(a, text="work order closed", mid=55)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_close_only_counts_in_its_own_topic(self):
        a = agent()
        open_order(a)
        open_order(a, text="work order closed", mid=55, topic="elsewhere")
        self.assertEqual(ask(a), [zb.ORDER])

    def test_close_only_by_the_owner(self):
        a = agent()
        open_order(a)
        open_order(a, text="work order closed", mid=55, sender=MANAGER)
        self.assertEqual(ask(a), [zb.ORDER])

    def test_expiry(self):
        a = agent()
        open_order(a, text="work order: qwen — parser for 2d", age=3 * 86400)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_hive_stop_ends_it_and_resume_does_not_bring_it_back(self):
        a = agent()
        open_order(a, age=60)
        a.handle(msg(70, OWNER, "hive stop")); drain(a)
        a.handle(msg(71, OWNER, "hive resume")); drain(a)
        a.calls.clear()
        self.assertEqual(ask(a, mid=72), [zb.READONLY])

    def test_an_order_opened_after_the_resume_works(self):
        a = agent()
        a.test_clock.t = 1_000_000.0 - 600          # the stop is ten minutes ago
        a.handle(msg(70, OWNER, "hive stop", age=600)); drain(a)
        a.handle(msg(71, OWNER, "hive resume", age=500)); drain(a)
        a.test_clock.t = 1_000_000.0
        open_order(a, mid=80, age=10)
        self.assertEqual(ask(a, mid=81), [zb.ORDER])

    def test_closed_while_queued_runs_read_only(self):
        a = agent()
        open_order(a)
        a.handle(msg(60, MANAGER, "Qwen: please", topic="parser"))   # queued as an order turn
        a.state.close_work_orders("general", "parser", 2_000_000)
        drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.READONLY])


class OrderCommandConfig(unittest.TestCase):
    def cfg(self, order):
        return {"owner_user_id": 8, "agents": {"server": {"zuliprc": "x", "callsigns": ["Server"], "workdir": WORKDIR,
            "commands": {"working": ["claude"], "readonly": ["claude"], "order": order}}}}

    def test_the_deny_list_is_required(self):
        self.assertEqual(zb.validate_config(self.cfg(ORDER_CMD)), [])
        short = ["claude", "-p", "--disallowedTools", "Bash(docker:*)"]
        self.assertTrue(any("must deny" in p for p in zb.validate_config(self.cfg(short))))

    def test_a_bypass_flag_is_refused(self):
        self.assertTrue(zb.validate_config(self.cfg(ORDER_CMD + ["--dangerously-skip-permissions"])))
        self.assertTrue(zb.validate_config(self.cfg(ORDER_CMD + ["--permission-mode", "bypassPermissions"])))

    def test_codex_needs_its_sandbox(self):
        self.assertEqual(zb.validate_config(self.cfg(["codex", "exec", "--sandbox", "workspace-write"])), [])
        self.assertTrue(zb.validate_config(self.cfg(["codex", "exec"])))
        self.assertTrue(zb.validate_config(self.cfg(["codex", "exec", "--sandbox", "danger-full-access"])))

    def test_an_unknown_program_gets_no_order_turns(self):
        self.assertTrue(any("no known way" in p for p in zb.validate_config(self.cfg(["agy", "-p"]))))


class Board(unittest.TestCase):
    def test_open_orders_head_the_board(self):
        a = agent()
        open_order(a)

        class Pod:
            def board(self):
                return "# Board\n\n## Doing\n- server: [doing] a: x\n"
        z = BoardZulip()
        b = zb.Board(Pod(), z, a.state, "agents", "board", clock=lambda: 1_000_000.0)
        b.tick()
        text = z.posts[0][2]
        self.assertIn("## Open work orders", text)
        self.assertLess(text.index("Open work orders"), text.index("## Doing"))
        self.assertIn("#50", text)
        self.assertIn("write the parser tests", text)

    def test_closed_or_expired_orders_are_not_shown(self):
        a = agent()
        open_order(a)
        a.state.close_work_orders("general", "parser", 2_000_000)

        class Pod:
            def board(self):
                return "# Board\n"
        z = BoardZulip()
        zb.Board(Pod(), z, a.state, "agents", "board", clock=lambda: 1_000_000.0).tick()
        self.assertNotIn("Open work orders", z.posts[0][2])


class GemmyRound1(unittest.TestCase):
    """Gemmy's review of work orders (#1068)."""

    def test_close_matches_the_topic_without_case(self):
        a = agent()
        open_order(a, topic="Auth-Fix")
        open_order(a, text="work order closed", mid=55, topic="auth-fix")
        self.assertEqual(ask(a, topic="Auth-Fix"), [zb.READONLY])

    def test_an_order_matches_its_topic_without_case(self):
        a = agent()
        open_order(a, topic="Auth-Fix")
        self.assertEqual(ask(a, topic="auth-fix"), [zb.ORDER])

    def test_a_hyphen_inside_a_word_is_not_the_separator(self):
        self.assertIsNone(zb.parse_work_order("work order: dev-ops — check logs"))
        self.assertEqual(zb.parse_work_order("work order: qwen - check logs")["agents"], ["qwen"])

    def test_an_indented_code_block_is_not_an_order(self):
        self.assertIsNone(zb.parse_work_order("    work order: qwen — parser"))
        self.assertIsNone(zb.parse_work_order("\twork order: qwen — parser"))

    def test_an_edited_or_moved_order_is_ignored(self):
        for field in ("last_edit_timestamp", "last_moved_timestamp"):
            a = agent()
            m = msg(50, OWNER, "work order: qwen — parser", topic="parser")
            m[field] = 999_999
            a.handle(m); drain(a)
            self.assertEqual(a.state.work_orders(), [], field)

    def test_an_order_without_a_send_time_is_ignored(self):
        a = agent()
        m = msg(50, OWNER, "work order: qwen — parser", topic="parser")
        m["timestamp"] = 0
        a.handle(m); drain(a)
        self.assertEqual(a.state.work_orders(), [])

    def test_a_close_seen_before_its_order_still_counts(self):
        a = agent()
        open_order(a, text="work order closed", mid=55, age=0)
        open_order(a, mid=50, age=60)          # older order, caught up after the close
        self.assertEqual(ask(a), [zb.READONLY])

    def test_a_new_order_after_a_close_works(self):
        a = agent()
        open_order(a, text="work order closed", mid=55, age=60)
        open_order(a, mid=56, age=0)
        self.assertEqual(ask(a), [zb.ORDER])

    def test_a_batch_runs_as_an_order_only_if_every_message_qualifies(self):
        # A backstop: take_batch already keeps modes apart, so this cannot be told apart
        # from checking the last message alone. It pins the behaviour, not the guard.
        a = agent()
        open_order(a)
        m1 = msg(60, MANAGER, "Qwen: first", topic="parser")
        m2 = msg(61, MANAGER, "Qwen: second", topic="parser")
        a.handle(m1); a.handle(m2)
        a.state.close_work_orders("general", "parser", m1["timestamp"])   # closes the order for both
        drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.READONLY])

    def test_nested_empty_command_does_not_crash_the_check(self):
        cfg = {"owner_user_id": 8, "agents": {"s": {"zuliprc": "x", "callsigns": ["S"], "commands": {
            "working": ["claude"], "readonly": ["claude"], "order": [[]]}}}}
        self.assertTrue(zb.validate_config(cfg))

    def test_deny_entries_must_belong_to_disallowed_tools(self):
        cmd = ["claude", "-p", "--allowedTools"] + list(zb.ORDER_DENY_CLAUDE) + ["--disallowedTools", "Bash(x:*)"]
        self.assertTrue(zb.order_command_problems("o", cmd))
        joined = ["claude", "-p", "--permission-mode", "acceptEdits"] + SAFE + ["--disallowedTools", ",".join(zb.ORDER_DENY_CLAUDE)]
        self.assertEqual(zb.order_command_problems("o", joined), [])

    def test_codex_sandbox_must_be_the_flag_not_any_text(self):
        self.assertTrue(zb.order_command_problems("o", ["codex", "exec", "echo workspace-write"]))
        self.assertTrue(zb.order_command_problems("o", ["codex", "exec", "--sandbox", "danger-full-access"]))
        self.assertEqual(zb.order_command_problems("o", ["codex", "exec", "-s", "workspace-write"]), [])

    def test_the_prompt_says_guardrail_not_wall(self):
        a = agent()
        open_order(a)
        ask(a)
        self.assertIn("guardrail, not a wall", a.calls[-1][1] if a.calls else "")

    def test_the_board_drops_an_order_once_its_agents_were_stopped(self):
        a = agent()
        open_order(a, age=60)
        a.handle(msg(70, OWNER, "hive stop")); drain(a)

        class Pod:
            def board(self):
                return "# Board\n"
        z = BoardZulip()
        zb.Board(Pod(), z, a.state, "agents", "board", clock=lambda: 1_000_000.0, names={"qwen": "qwen"}).tick()
        self.assertNotIn("Open work orders", z.posts[0][2])


class GemmyRound2(unittest.TestCase):
    def test_an_edited_close_still_closes(self):
        a = agent()
        open_order(a)
        m = msg(55, OWNER, "work order closed", topic="parser")
        m["last_edit_timestamp"] = 999_999
        a.handle(m); drain(a)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_board_resolves_callsigns_and_keeps_orders_for_other_bridges(self):
        class Pod:
            def board(self):
                return "# Board\n"

        def shown(text, names):
            a = agent()
            open_order(a, text=text, age=60)
            a.handle(msg(70, OWNER, "hive stop")); drain(a)
            z = BoardZulip()
            zb.Board(Pod(), z, a.state, "agents", "board", clock=lambda: 1_000_000.0, names=names).tick()
            return "Open work orders" in z.posts[0][2]
        self.assertFalse(shown("work order: qwen — parser", {"qwen": "qwen"}))
        self.assertFalse(shown("work order: q7 — parser", {"qwen": "qwen", "q7": "qwen"}))   # by callsign
        self.assertTrue(shown("work order: qwen, mac — parser", {"qwen": "qwen"}))          # mac is elsewhere

    def test_codex_sandbox_in_any_form_and_every_occurrence(self):
        ok = zb.order_command_problems
        self.assertEqual(ok("o", ["codex", "--sandbox=workspace-write"]), [])
        self.assertTrue(ok("o", ["codex", "--sandbox", "workspace-write", "--sandbox=danger-full-access"]))
        self.assertTrue(ok("o", ["codex", "-s", "workspace-write", "-s=danger-full-access"]))
        # A later value the bypass scan does not know must still be refused.
        self.assertTrue(ok("o", ["codex", "--sandbox", "workspace-write", "--sandbox=something-else"]))
        self.assertTrue(ok("o", ["codex", "--sandbox", "workspace-write", "-ssomething-else"]))
        self.assertEqual(ok("o", ["codex", "-sread-only"]), [])

    def test_claude_disallowed_tools_once_and_in_either_form(self):
        ok = zb.order_command_problems
        self.assertEqual(ok("o", ["claude", "--permission-mode=acceptEdits"] + SAFE + ["--disallowedTools=" + ",".join(zb.ORDER_DENY_CLAUDE)]), [])
        twice = ["claude", "--disallowedTools"] + list(zb.ORDER_DENY_CLAUDE) + ["--disallowedTools", "Bash(x:*)"]
        self.assertTrue(any("once" in p for p in ok("o", twice)))
        alias = ["claude", "--disallowedTools"] + list(zb.ORDER_DENY_CLAUDE) + ["--disallowed-tools=Bash(x:*)"]
        self.assertTrue(any("once" in p for p in ok("o", alias)))

    def test_board_names_ignore_case(self):
        class Pod:
            def board(self):
                return "# Board\n"
        a = agent()
        open_order(a, text="work order: qwen — parser", age=60)
        a.handle(msg(70, OWNER, "hive stop")); drain(a)
        z = BoardZulip()
        zb.Board(Pod(), z, a.state, "agents", "board", clock=lambda: 1_000_000.0, names={"Qwen": "qwen"}).tick()
        self.assertNotIn("Open work orders", z.posts[0][2])


class ClaudeSandbox(unittest.TestCase):
    """Mac's point (#1066): a deny list matches how a command starts; the sandbox must hold."""
    def problems(self, cmd):
        return zb.order_command_problems("o", ["claude", "-p", "--permission-mode", "acceptEdits"] + cmd + DENY, WORKDIR)

    def test_the_safe_command_passes(self):
        self.assertEqual(self.problems(SAFE), [])
        self.assertEqual(self.problems(["--restricted", "--strict-mcp-config", "--settings=" + SANDBOX]), [])

    def test_restricted_is_required(self):
        self.assertTrue(any("--restricted" in p for p in self.problems(["--strict-mcp-config", "--settings", SANDBOX])))

    def test_settings_is_required_once_and_must_be_a_file(self):
        base = ["--restricted", "--strict-mcp-config"]
        self.assertTrue(self.problems(base))
        self.assertTrue(self.problems(SAFE + ["--settings", SANDBOX]))
        self.assertTrue(self.problems(base + ["--settings", os.path.join(_TMP, "missing.json")]))
        self.assertTrue(self.problems(base + ["--settings", '{"sandbox":{"enabled":true}}']))

    def test_add_dir_is_refused(self):
        self.assertTrue(any("--add-dir" in p for p in self.problems(SAFE + ["--add-dir", "/home"])))

    def test_each_widening_setting_is_refused(self):
        cases = {
            "off": {"enabled": False},
            "escape": {"allowUnsandboxedCommands": True},
            "escape-unset": {"allowUnsandboxedCommands": None},
            "net": {"network": {"allowedDomains": ["github.com"]}},
            "sock": {"network": {"allowUnixSockets": ["/var/run/docker.sock"]}},
            "write": {"filesystem": {"allowWrite": ["~"]}},
            "excluded": {"excludedCommands": ["git"]},
            "weaker": {"enableWeakerNestedSandbox": True},
            "proxy": {"network": {"allowedDomains": [], "httpProxyPort": 8080}},
            "allowread": {"filesystem": {"denyRead": ["~/.ssh"], "allowRead": ["~/.ssh"]}},
            "failopen": {"failIfUnavailable": False},
            "null-domains": {"network": {"allowedDomains": None}},
        }
        for name, change in cases.items():
            path = sandbox_file(name + ".json", **change)
            with self.subTest(name):
                self.assertTrue(self.problems(["--restricted", "--strict-mcp-config", "--settings", path]), name)

    def test_permissions_may_not_add_directories(self):
        with open(SANDBOX) as f:
            box = json.load(f)["sandbox"]
        for name, extra in {"dirs": {"permissions": {"additionalDirectories": ["/home"]}},
                            "allow": {"permissions": {"deny": [], "allow": ["Edit(//**)"]}},
                            "hooks": {"hooks": {"PreToolUse": []}}, "env": {"env": {"NODE_OPTIONS": "x"}},
                            "mcp": {"mcpServers": {}}, "helper": {"apiKeyHelper": "x"},
                            "hooks-on": {"disableAllHooks": False}}.items():
            path = os.path.join(_TMP, name + ".json")
            with open(path, "w") as f:
                json.dump(dict({"sandbox": box, "disableAllHooks": True}, **extra), f)
            with self.subTest(name):
                self.assertTrue(self.problems(["--restricted", "--strict-mcp-config", "--settings", path]), name)

    def test_a_settings_file_changed_after_start_drops_the_turn_to_read_only(self):
        path = sandbox_file("later.json")
        a = agent(commands={"order": ["claude", "-p", "--permission-mode", "acceptEdits", "--restricted",
                                      "--strict-mcp-config", "--settings", path] + DENY})
        open_order(a)
        self.assertEqual(ask(a), [zb.ORDER])
        sandbox_file("later.json", enabled=False)
        a.calls.clear()
        self.assertEqual(ask(a, mid=61), [zb.READONLY])


class GemmyRound4(unittest.TestCase):
    def problems(self, cmd, workdir=WORKDIR):
        return zb.order_command_problems("o", ["claude", "-p"] + cmd + DENY, workdir)

    def test_settings_path_must_be_absolute_and_outside_the_workdir(self):
        mode = ["--permission-mode", "acceptEdits", "--restricted", "--strict-mcp-config"]
        rel = os.path.relpath(SANDBOX)   # a real file, named relative to where the bridge runs
        self.assertTrue(os.path.exists(rel))
        self.assertTrue(any("absolute" in p for p in self.problems(mode + ["--settings", rel])))
        self.assertTrue(self.problems(mode + ["--settings", "~/sandbox.json"]))
        self.assertTrue(any("workdir" in p for p in self.problems(mode + ["--settings", SANDBOX], workdir=_TMP)))

    def test_flags_that_widen_or_run_outside_are_refused(self):
        mode = ["--permission-mode", "acceptEdits"]
        for extra in (["--mcp-config", "x.json"], ["--plugin-dir", "/p"], ["--setting-sources", "user"],
                      ["--allow-dangerously-skip-permissions"], ["--add-dir=/home"], ["--agents", "{}"], ["--", "x"],
                      ["--allowedTools", "Write"], ["--allowed-tools=WebFetch"], ["--chrome"]):
            with self.subTest(extra[0]):
                self.assertTrue(self.problems(mode + SAFE + extra), extra)
        self.assertTrue(self.problems(mode + ["--restricted", "--settings", SANDBOX]))   # no --strict-mcp-config

    def test_permission_mode_must_fail_closed(self):
        for mode in ([], ["--permission-mode", "auto"], ["--permission-mode", "acceptEdits", "--permission-mode", "auto"]):
            with self.subTest(mode):
                self.assertTrue(self.problems(mode + SAFE))
        self.assertEqual(self.problems(["--permission-mode", "default"] + SAFE), [])

    def test_order_workdir_rules(self):
        self.assertTrue(zb.order_workdir_problems("a", None))
        self.assertTrue(zb.order_workdir_problems("a", "~"))
        self.assertTrue(zb.order_workdir_problems("a", os.path.dirname(os.path.abspath(zb.__file__))))
        self.assertEqual(zb.order_workdir_problems("a", WORKDIR), [])
        for inside in ("~/.config/zulip", "~/.ai/skills/other", "~/.claude/hooks"):   # inside, not only holding
            with self.subTest(inside):
                self.assertTrue(zb.order_workdir_problems("a", inside))
        self.assertTrue(any("absolute" in p for p in zb.order_workdir_problems("a", "relative/dir")))
        self.assertTrue(zb.order_workdir_problems("a", 7))

    def test_hooks_must_be_switched_off(self):
        path = os.path.join(_TMP, "nohooks.json")
        with open(path, "w") as f:
            json.dump({"sandbox": json.load(open(SANDBOX))["sandbox"]}, f)
        mode = ["--permission-mode", "acceptEdits", "--restricted", "--strict-mcp-config"]
        self.assertTrue(any("disableAllHooks" in p for p in self.problems(mode + ["--settings", path])))

    def test_no_workdir_means_no_order_turn(self):
        a = agent(workdir=None)
        a.conf.pop("workdir", None)
        open_order(a)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_order_env_is_checked(self):
        cfg = {"owner_user_id": 8, "agents": {"s": {"zuliprc": "x", "callsigns": ["S"], "workdir": WORKDIR,
               "order_env": {"A": 1}, "commands": {"working": ["claude"], "readonly": ["claude"], "order": ORDER_CMD}}}}
        self.assertTrue(any("order_env" in p for p in zb.validate_config(cfg)))


class OrderEnvironment(unittest.TestCase):
    def test_order_turns_use_order_env_not_working_env(self):
        a = agent(working_env={"A": "working"}, order_env={"SSH_AUTH_SOCK": ""})
        os.environ["SSH_AUTH_SOCK"] = "/tmp/agent.sock"
        try:
            env = a.turn_env(zb.ORDER)
            self.assertNotIn("SSH_AUTH_SOCK", env)
            self.assertNotIn("A", env)
            self.assertEqual(a.turn_env(zb.WORKING)["A"], "working")
        finally:
            del os.environ["SSH_AUTH_SOCK"]


class BoardZulip:
    def __init__(self):
        self.posts = []

    def post_stream(self, channel, topic, text):
        self.posts.append((channel, topic, text))
        return 900 + len(self.posts)


if __name__ == "__main__":
    unittest.main()

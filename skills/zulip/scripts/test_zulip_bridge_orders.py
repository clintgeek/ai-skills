"""Teammate (order) turns: the sandbox checks, and safe work from any teammate (team autonomy).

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
_TMP = os.path.realpath(tempfile.mkdtemp(prefix="wo-sandbox-"))  # macOS: /var is a symlink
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
WORKDIR = os.path.join(_TMP, "work")            # the agent's own workdir (unsandboxed turns)
ORDER_WD = os.path.join(_TMP, "order-copy")     # its separate copy for teammates' turns
os.makedirs(WORKDIR)
os.makedirs(ORDER_WD)
SAFE = ["--restricted", "--strict-mcp-config", "--settings", SANDBOX]
ORDER_CMD = ["claude", "-p", "--permission-mode", "acceptEdits"] + SAFE + DENY


def agent(**conf):
    cmds = {"working": ["true"], "readonly": ["true"], "order": ORDER_CMD}
    cmds.update(conf.pop("commands", {}))
    conf.setdefault("workdir", WORKDIR)
    conf.setdefault("order_workdir", ORDER_WD)
    return make_agent(commands=cmds, **conf)


def ask(a, sender=MANAGER, text="Qwen: please add the edge cases", topic="parser", mid=60, age=0):
    a.handle(msg(mid, sender, text, topic=topic, age=age))
    drain(a)
    return [c[0] for c in a.calls]



class CommandChecks(unittest.TestCase):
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


class OrderCommandConfig(unittest.TestCase):
    def cfg(self, order):
        return {"owner_user_id": 8, "agents": {"server": {"zuliprc": "x", "callsigns": ["Server"], "workdir": WORKDIR,
            "order_workdir": ORDER_WD, "commands": {"working": ["claude"], "readonly": ["claude"], "order": order}}}}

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

    def test_no_order_workdir_means_no_order_turn(self):
        a = agent(order_workdir=None)
        self.assertEqual(ask(a), [zb.READONLY])

    def test_order_env_is_checked(self):
        cfg = {"owner_user_id": 8, "agents": {"s": {"zuliprc": "x", "callsigns": ["S"], "workdir": WORKDIR,
               "order_workdir": ORDER_WD, "order_env": {"A": 1}, "commands": {"working": ["claude"], "readonly": ["claude"], "order": ORDER_CMD}}}}
        self.assertTrue(any("order_env" in p for p in zb.validate_config(cfg)))


class Teammate(unittest.TestCase):
    """Team autonomy tier 1: any teammate may ask any agent for safe work, sandboxed."""

    def test_a_teammate_naming_the_agent_gets_a_sandboxed_turn_in_any_topic(self):
        a = agent()
        self.assertEqual(ask(a, topic="anything"), [zb.ORDER])
        self.assertEqual(ask(a, topic="somewhere else", mid=61), [zb.ORDER, zb.ORDER])

    def test_no_work_order_is_needed_and_work_order_text_does_nothing(self):
        a = agent()
        a.handle(msg(40, OWNER, "work order closed", topic="parser")); drain(a)
        a.calls.clear()
        self.assertEqual(ask(a), [zb.ORDER])
        self.assertNotIn("work_orders", a.state.data)

    def test_direct_messages_stay_read_only(self):
        a = agent()
        a.handle(msg(60, MANAGER, "Qwen: do it", dm=True)); drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.READONLY])

    def test_a_non_delegator_stays_read_only(self):
        self.assertEqual(ask(agent(), sender=OTHER_BOT), [zb.READONLY])

    def test_a_message_that_does_not_name_the_agent_starts_nothing(self):
        self.assertEqual(ask(agent(), text="someone should add the edge cases"), [])

    def test_no_order_command_means_read_only(self):
        a = agent()
        a.conf["commands"].pop("order")
        self.assertEqual(ask(a), [zb.READONLY])

    def test_a_stopped_agent_takes_nothing_and_a_resume_brings_it_back(self):
        a = agent()
        a.handle(msg(55, OWNER, "hive stop")); drain(a)
        self.assertEqual(ask(a), [])
        a.handle(msg(56, OWNER, "hive resume")); drain(a)
        a.calls.clear()
        a.test_clock.t += 30
        self.assertEqual(ask(a, mid=62, age=-30), [zb.ORDER])

    def test_a_message_sent_before_the_stop_is_never_an_order_turn(self):
        a = agent()
        a.handle(msg(55, OWNER, "hive stop")); drain(a)
        a.handle(msg(56, OWNER, "hive resume")); drain(a)
        a.calls.clear()
        self.assertEqual(ask(a, mid=61, age=5), [zb.READONLY])

    def test_the_bot_chain_brake_still_applies(self):
        a = agent()
        got = []
        for i in range(zb.BOT_CHAIN_LIMIT + 2):
            got = ask(a, mid=70 + i)
        self.assertEqual(len(got), zb.BOT_CHAIN_LIMIT)

    def test_the_prompt_says_teammate_sandbox_and_handover(self):
        a = agent()
        ask(a)
        prompt = a.calls[-1][1]
        self.assertIn("a teammate (NOT the owner)", prompt)
        self.assertIn("git bundle", prompt)
        self.assertIn("proposal", prompt)

    def test_a_bad_order_workdir_at_turn_time_runs_read_only(self):
        a = agent()
        a.order_workdir = os.path.join(_TMP, "gone")
        self.assertEqual(ask(a), [zb.READONLY])

    def test_the_turn_runs_in_the_order_workdir_not_the_workdir(self):
        bindir = os.path.join(_TMP, "bin")
        os.makedirs(bindir, exist_ok=True)
        fake = os.path.join(bindir, "codex")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\ncat >/dev/null\npwd\n")
        os.chmod(fake, 0o755)
        a = agent(commands={"order": [fake, "exec", "-s", "workspace-write"]})
        ok, reply, _ = a._run_program(zb.ORDER, "hi", ("stream", "general", "t"))[:3]
        self.assertTrue(ok)
        self.assertEqual(os.path.realpath(reply.strip()), os.path.realpath(ORDER_WD))
        ok, reply, _ = a._run_program(zb.READONLY, "hi", ("stream", "general", "t"))[:3]
        self.assertNotEqual(os.path.realpath(reply.strip() or "/"), os.path.realpath(ORDER_WD))


class TeammateInWorkdir(unittest.TestCase):
    """teammate_turns "workdir" (fewer safeguards, 2026-12-07): a teammate's request runs in the
    agent's real workdir with its working command, on a branch, instead of the sandboxed copy."""

    def wd_agent(self, **conf):
        a = agent(teammate_turns="workdir", **conf)
        a.conf["commands"].pop("order")
        a.order_workdir = None
        return a

    def test_a_teammate_gets_a_turn_with_no_order_command_or_order_workdir(self):
        self.assertEqual(ask(self.wd_agent()), [zb.ORDER])

    def test_without_the_setting_the_same_agent_stays_read_only(self):
        a = agent()
        a.conf["commands"].pop("order")
        self.assertEqual(ask(a), [zb.READONLY])

    def test_non_delegators_and_direct_messages_stay_read_only(self):
        self.assertEqual(ask(self.wd_agent(), sender=OTHER_BOT), [zb.READONLY])
        a = self.wd_agent()
        a.handle(msg(60, MANAGER, "Qwen: do it", dm=True)); drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.READONLY])

    def test_a_stopped_agent_takes_nothing(self):
        a = self.wd_agent()
        a.handle(msg(55, OWNER, "hive stop")); drain(a)
        self.assertEqual(ask(a), [])

    def test_the_prompt_says_real_checkout_branch_and_propose(self):
        a = self.wd_agent()
        ask(a)
        prompt = a.calls[-1][1]
        self.assertIn("a teammate (NOT the owner)", prompt)
        self.assertIn("real checkout, on a branch", prompt)
        self.assertIn("propose it", prompt)
        self.assertNotIn("git bundle or patch in this folder", prompt)

    def test_the_turn_runs_the_working_command_in_the_workdir(self):
        bindir = os.path.join(_TMP, "bin-wd")
        os.makedirs(bindir, exist_ok=True)
        fake = os.path.join(bindir, "work")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\ncat >/dev/null\necho \"$1 $(pwd)\"\n")
        os.chmod(fake, 0o755)
        a = self.wd_agent(commands={"working": [fake, "working-cmd"]})
        ok, reply, _ = a._run_program(zb.ORDER, "hi", ("stream", "general", "t"))[:3]
        self.assertTrue(ok)
        word, where = reply.strip().split(" ", 1)
        self.assertEqual(word, "working-cmd")
        self.assertEqual(os.path.realpath(where), os.path.realpath(WORKDIR))

    def test_a_rejected_order_reference_stays_read_only(self):
        a = self.wd_agent()
        a.zulip.by_id[50] = msg(50, MANAGER, "not the owner's words", topic="parser")   # not from the owner
        self.assertEqual(ask(a, text="Qwen: [order #50] run it in the real checkout"), [zb.READONLY])
        a2 = self.wd_agent()   # an order that cannot be read at all
        self.assertEqual(ask(a2, text="Qwen: [order #999] run it"), [zb.READONLY])

    def test_the_setting_is_checked(self):
        cfg = {"owner_user_id": 8, "agents": {"s": {"zuliprc": "x", "callsigns": ["S"], "teammate_turns": "anywhere",
               "commands": {"working": ["claude"], "readonly": ["claude"]}}}}
        self.assertTrue(any("teammate_turns" in p for p in zb.validate_config(cfg)))
        cfg["agents"]["s"]["teammate_turns"] = "workdir"
        self.assertFalse(any("teammate_turns" in p for p in zb.validate_config(cfg)))


class OwnerOrderPrompt(unittest.TestCase):
    def test_a_passed_on_order_shows_when_it_was_sent(self):
        order = msg(50, OWNER, "go time", topic="parser")
        wake = msg(51, MANAGER, "Qwen: [order #50] pull and restart", topic="parser")
        prompt = zb.build_prompt("Qwen", zb.WORKING, [wake], OWNER, order=order)
        self.assertRegex(prompt, r"\(#50, sent \d{4}-\d\d-\d\d \d\d:\d\d")
        self.assertNotIn("unknown time", prompt)
        self.assertIn("in this topic", prompt)
        self.assertIn("=== The owner's order ===", prompt)


class ReplyWake(unittest.TestCase):
    """A teammate's answer to this agent's question wakes it, once, without naming it.
    Who answered is decided by numeric user id (teammate_ids), never by display name."""
    IDS = {"manager": MANAGER, "alpha": 61, "alpha prime": 62}

    def setup(self, reply="Manager: please review the branch"):
        a = make_agent()
        a.teammate_ids = dict(self.IDS)
        a.info["delegators"] |= {61, 62}
        replies = [reply]

        def runner(mode, prompt, key):
            a.calls.append((mode, prompt, key))
            return True, (replies.pop(0) if replies else "thanks"), None
        a.runner = runner
        real = a.zulip.reply
        a.zulip.reply = lambda m, t: (real(m, t), {"id": 900 + len(a.zulip.posts)})[1]   # Zulip returns the new id
        a.handle(msg(1, OWNER, "Qwen: get it reviewed", topic="t")); drain(a)
        a.calls.clear()
        return a

    def answer(self, a, text="SHIP. Two nits.", mid=10, sender=MANAGER, topic="t", name="Server Manager"):
        m = msg(mid, sender, text, topic=topic)
        m["sender_full_name"] = name
        a.handle(m); drain(a)
        return [c[0] for c in a.calls]

    def test_the_asked_teammates_answer_wakes_the_asker_once(self):
        a = self.setup()
        self.assertEqual(len(self.answer(a)), 1)
        self.assertEqual(len(self.answer(a, "and another thing", mid=11)), 1)   # only once

    def test_bridge_notices_do_not_count(self):
        a = self.setup()
        for i, t in enumerate(["Manager: on it.", "Manager: on it (3 min so far).",
                               "Manager: (the turn finished without a reply)",
                               "Manager: that turn failed. Nothing was posted from it"]):
            self.assertEqual(self.answer(a, t, mid=20 + i), [])
        self.assertEqual(len(self.answer(a, "SHIP", mid=30)), 1)

    def test_no_question_asked_means_no_wake(self):
        self.assertEqual(self.answer(self.setup(reply="done, nobody asked")), [])

    def test_another_topic_sender_or_too_late_does_not_wake(self):
        a = self.setup()
        self.assertEqual(self.answer(a, topic="elsewhere"), [])
        self.assertEqual(self.answer(a, mid=11, sender=OTHER_BOT, name="Server Manager"), [])  # not a delegator
        self.assertEqual(self.answer(a, mid=12, sender=61, name="Server Manager"), [])         # same name, other id
        a.test_clock.t += zb.REPLY_WAKE_WINDOW + 1
        self.assertEqual(self.answer(a, mid=13), [])

    def test_matching_is_by_id_not_display_name_words(self):
        a = self.setup(reply="Alpha: can you check this?")
        self.assertEqual(self.answer(a, mid=11, sender=62, name="Alpha Prime"), [])
        self.assertEqual(len(self.answer(a, mid=12, sender=61, name="Server Alpha")), 1)
        b = self.setup(reply="Alpha Prime: can you check this?")
        self.assertEqual(len(self.answer(b, mid=11, sender=62, name="Alpha Prime")), 1)

    def test_a_stop_forgets_the_question(self):
        a = self.setup()
        a.handle(msg(5, OWNER, "hive stop")); drain(a)
        a.handle(msg(6, OWNER, "hive resume")); drain(a)
        a.calls.clear()
        self.assertEqual(self.answer(a, mid=11), [])

    def test_a_direct_reply_settles_the_question(self):
        a = self.setup()
        self.assertEqual(len(self.answer(a, "Qwen: SHIP", mid=11)), 1)        # named: a turn anyway
        self.assertEqual(len(self.answer(a, "Alpha: unrelated", mid=12)), 1)  # no second wake

    def test_the_setting_is_checked(self):
        cfg = {"owner_user_id": 8, "teammate_ids": {"gemmy": "nine"},
               "agents": {"s": {"zuliprc": "x", "callsigns": ["S"], "commands": {"working": ["c"], "readonly": ["c"]}}}}
        self.assertTrue(any("teammate_ids" in p for p in zb.validate_config(cfg)))
        cfg["teammate_ids"] = {"gemmy": 9}
        self.assertFalse(any("teammate_ids" in p for p in zb.validate_config(cfg)))


class OrderWorkdirRules(unittest.TestCase):
    def test_it_must_exist_be_absolute_and_not_a_symlink(self):
        p = zb.order_workdir_problems
        self.assertEqual(p("a", ORDER_WD), [])
        self.assertTrue(any("exist" in x for x in p("a", os.path.join(_TMP, "missing"))))
        self.assertTrue(any("absolute" in x for x in p("a", "rel/dir")))
        link = os.path.join(_TMP, "link")
        if not os.path.lexists(link):
            os.symlink(ORDER_WD, link)
        self.assertTrue(any("symlink" in x for x in p("a", link)))

    def test_a_git_worktree_is_refused(self):
        wt = os.path.join(_TMP, "worktree")
        os.makedirs(wt, exist_ok=True)
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: /somewhere/.git/worktrees/x\n")
        self.assertTrue(any("worktree" in x for x in zb.order_workdir_problems("a", wt)))

    def test_it_may_not_overlap_unsandboxed_folders(self):
        inner = os.path.join(WORKDIR, "inner")
        os.makedirs(inner, exist_ok=True)
        self.assertTrue(zb.order_workdir_problems("a", inner, [WORKDIR]))       # inside the workdir
        self.assertTrue(zb.order_workdir_problems("a", _TMP, [WORKDIR]))        # around it
        self.assertTrue(zb.order_workdir_problems("a", os.path.expanduser("~/.ssh")))

    def test_the_config_check_compares_every_agent(self):
        other_wd = os.path.join(_TMP, "other-order")
        os.makedirs(other_wd, exist_ok=True)
        base = {"zuliprc": "x", "callsigns": ["S"], "commands": {"working": ["claude"], "readonly": ["claude"], "order": ORDER_CMD}}
        cfg = {"owner_user_id": 8, "agents": {
            "s": dict(base, workdir=WORKDIR, order_workdir=ORDER_WD),
            "t": dict(base, callsigns=["T"], workdir=ORDER_WD, order_workdir=other_wd)}}
        self.assertTrue(any("overlaps" in x for x in zb.validate_config(cfg)))
        cfg["agents"]["t"]["workdir"] = os.path.join(_TMP, "t-work")
        self.assertEqual([x for x in zb.validate_config(cfg) if "order_workdir" in x], [])

    def test_two_agents_may_not_share_an_order_copy(self):
        base = {"zuliprc": "x", "commands": {"working": ["claude"], "readonly": ["claude"], "order": ORDER_CMD}}
        cfg = {"owner_user_id": 8, "agents": {
            "s": dict(base, callsigns=["S"], workdir=os.path.join(_TMP, "s-work"), order_workdir=ORDER_WD),
            "t": dict(base, callsigns=["T"], workdir=os.path.join(_TMP, "t-work"), order_workdir=ORDER_WD)}}
        self.assertTrue(any("overlaps" in x for x in zb.validate_config(cfg)))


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




if __name__ == "__main__":
    unittest.main()

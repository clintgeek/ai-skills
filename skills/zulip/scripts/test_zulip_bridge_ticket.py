"""Tests for the heartbeat + housekeeping ticket (#agents > zulip-bridge, #989/#1004).

Run: python3 test_zulip_bridge_ticket.py
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_zulip_bridge as tb  # noqa: E402  (shares its loaded bridge module and helpers)

zb, msg, drain, make_agent, OWNER = tb.zb, tb.msg, tb.drain, tb.make_agent, tb.OWNER


def usage(**models):
    return json.dumps({"result": "the answer", "session_id": "s1",
                       "modelUsage": {m: {"outputTokens": n, "canonicalModel": m} for m, n in models.items()}})


class ModelFooter(unittest.TestCase):
    """Item 6: the bridge, not the agent, names a model other than the default (Chef, #982)."""

    def test_only_the_default_model_gets_no_footer(self):
        self.assertEqual(zb.model_footer(usage(**{"claude-opus-5-5": 900}), "claude-opus-5-5"), "")

    def test_a_fable_sub_agent_is_named(self):
        out = usage(**{"claude-opus-5-5": 900, "claude-fable-5-2": 4000})
        self.assertEqual(zb.model_footer(out, "claude-opus-5-5"), "— also ran on: claude-fable-5-2")

    def test_harness_background_calls_are_not_named(self):
        out = usage(**{"claude-opus-5-5": 900, "claude-haiku-5-5": 3000})
        self.assertEqual(zb.model_footer(out, "claude-opus-5-5"), "")

    def test_a_model_that_did_almost_nothing_is_not_named(self):
        out = usage(**{"claude-opus-5-5": 900, "claude-sonnet-5-5": 10})
        self.assertEqual(zb.model_footer(out, "claude-opus-5-5"), "")

    def test_a_fallback_that_replaced_the_default_is_named(self):
        self.assertEqual(zb.model_footer(usage(**{"claude-sonnet-5-5": 700}), "claude-opus-5-5"),
                         "— also ran on: claude-sonnet-5-5")

    def test_a_resumed_sessions_earlier_history_is_not_this_turns_work(self):
        # the report counts the whole session: Fable did 44k before the switch, 0 since
        out = usage(**{"claude-sonnet-5-5": 900, "claude-fable-5-2": 44000})
        self.assertEqual(zb.model_footer(out, "claude-sonnet-5-5", {"claude-fable-5-2": 44000, "claude-sonnet-5-5": 300}), "")

    def test_new_work_on_another_model_since_the_baseline_is_still_named(self):
        out = usage(**{"claude-sonnet-5-5": 900, "claude-fable-5-2": 44500})
        self.assertEqual(zb.model_footer(out, "claude-sonnet-5-5", {"claude-fable-5-2": 44000}),
                         "— also ran on: claude-fable-5-2")

    def test_usage_totals_reads_the_report(self):
        self.assertEqual(zb.usage_totals(usage(**{"claude-sonnet-5-5": 12})), {"claude-sonnet-5-5": 12})
        self.assertIsNone(zb.usage_totals("not json"))

    def test_no_model_asked_for_or_no_report_means_no_footer(self):
        self.assertEqual(zb.model_footer(usage(**{"claude-fable-5-2": 700}), None), "")
        self.assertEqual(zb.model_footer("not json", "claude-opus-5-5"), "")
        self.assertEqual(zb.model_footer(json.dumps({"result": "x"}), "claude-opus-5-5"), "")

    def test_command_model(self):
        self.assertEqual(zb.command_model(["claude", "-p", "--model", "claude-opus-5-5"]), "claude-opus-5-5")
        self.assertEqual(zb.command_model(["agy", "--model=gemini-x"]), "gemini-x")
        self.assertIsNone(zb.command_model(["claude", "-p"]))

    def _report(self, a, models, reply="the answer", session="s1"):
        body = json.dumps({"result": reply, "session_id": session,
                           "modelUsage": {m: {"outputTokens": n} for m, n in models.items()}})
        with open(a.report_path, "w") as f:
            f.write(body)   # a file: braces in a command template are placeholders

    def _real(self, models, reply="the answer", resume=False, session="s1"):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        prog = f"import sys; sys.stdin.read(); sys.stdout.write(open({path!r}).read())"
        cmd = [sys.executable, "-c", prog, "--model", "claude-opus-5-5"]
        if resume:
            cmd.append(["--resume", "{session}"])
        a = make_agent(runner=None, workdir=tempfile.mkdtemp(), output="json",
                       json_keys={"reply": "result", "session": "session_id"},
                       commands={"working": cmd, "readonly": ["false"]})
        a.report_path = path
        self._report(a, models, reply, session)
        a.runner = a._run_program
        return a

    def test_footer_is_posted_through_the_real_runner(self):
        a = self._real({"claude-opus-5-5": 900, "claude-fable-5-2": 2000})
        a.handle(msg(1, OWNER, "Qwen: design it")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer\n\n— also ran on: claude-fable-5-2")

    def test_no_footer_through_the_real_runner_on_the_default(self):
        a = self._real({"claude-opus-5-5": 900})
        a.handle(msg(1, OWNER, "Qwen: plain")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer")

    def test_a_resumed_session_names_only_the_new_turns_work(self):
        a = self._real({"claude-opus-5-5": 900, "claude-fable-5-2": 44000}, resume=True)
        a.state.set_session(a.name, ("stream", "general", "chat"), "s1")
        a.handle(msg(1, OWNER, "Qwen: first after the fix")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer")        # no record of its history: stay quiet
        a.handle(msg(2, OWNER, "Qwen: again")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer")        # same totals: nothing new on Fable
        self.assertEqual(a.state.usage_base(a.name, "s1")["claude-fable-5-2"], 44000)
        self._report(a, {"claude-opus-5-5": 1200, "claude-fable-5-2": 44500})
        a.handle(msg(3, OWNER, "Qwen: design it")); drain(a)        # Fable did real work this turn
        self.assertEqual(a.zulip.posts[-1][1], "the answer\n\n— also ran on: claude-fable-5-2")

    def test_a_fresh_session_after_a_failed_resume_is_not_hidden(self):
        a = self._real({"claude-opus-5-5": 900, "claude-fable-5-2": 2000}, resume=True, session="s2")
        a.state.set_session(a.name, ("stream", "general", "chat"), "s1")   # asked to resume s1, got s2
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer\n\n— also ran on: claude-fable-5-2")

    def test_a_mode_that_does_not_resume_is_not_hidden(self):
        a = self._real({"claude-opus-5-5": 900, "claude-fable-5-2": 2000}, resume=False)
        a.state.set_session(a.name, ("stream", "general", "chat"), "s1")   # a session exists, the command ignores it
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "the answer\n\n— also ran on: claude-fable-5-2")

    def test_an_agent_cannot_forge_or_hide_it(self):
        a = self._real({"claude-opus-5-5": 900, "claude-fable-5-2": 2000}, reply="done")
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertTrue(a.zulip.posts[-1][1].endswith("— also ran on: claude-fable-5-2"))

    def test_the_footer_goes_below_a_waiting_line_that_was_taken_off(self):
        a = tb.wait_agent()
        a.runner = lambda mode, prompt, key: (True, tb.MARKED, None, "— also ran on: claude-fable-5-2")
        a.handle(msg(1, OWNER, "Qwen: migrate?")); drain(a)
        posted = a.zulip.posts[-1][1]
        self.assertNotIn("[waiting-on-owner", posted)
        self.assertTrue(posted.endswith("— also ran on: claude-fable-5-2"))
        self.assertEqual(len(tb.waits(a)), 1)


KEY = ("stream", "general", "chat")
ECHO_ARGS = "import sys; open(sys.argv[1],'w').write('args ' + ' '.join(sys.argv[2:]))"


class FreshSessionAfterAQuietGap(unittest.TestCase):
    """Item 4: a conversation quiet for longer than session_idle_reset starts a new session."""

    def agent(self, **conf):
        a = make_agent(runner=None, workdir=tempfile.mkdtemp(), output="file", commands={
            "working": [sys.executable, "-c", ECHO_ARGS, "{out}", ["--resume", "{session}"]], "readonly": ["false"]},
            **conf)
        a.runner = a._run_program
        return a

    def turn(self, a, mid):
        a.handle(msg(mid, OWNER, "Qwen: go")); drain(a)
        return a.zulip.posts[-1][1]

    def test_a_recent_session_is_resumed(self):
        a = self.agent()
        a.state.set_session("qwen", KEY, "abc", when=a.test_clock() - 3600)
        self.assertEqual(self.turn(a, 1), "args --resume abc")

    def test_a_session_quiet_past_the_limit_is_not_resumed(self):
        a = self.agent()
        a.state.set_session("qwen", KEY, "abc", when=a.test_clock() - 3 * 3600)
        self.assertEqual(self.turn(a, 1), "args")
        self.assertIsNone(a.state.session("qwen", KEY))

    def test_the_limit_comes_from_the_config_and_zero_switches_it_off(self):
        a = self.agent(session_idle_reset=600)
        a.state.set_session("qwen", KEY, "abc", when=a.test_clock() - 900)
        self.assertEqual(self.turn(a, 1), "args")
        b = self.agent(session_idle_reset=0)
        b.state.set_session("qwen", KEY, "abc", when=b.test_clock() - 30 * 24 * 3600)
        self.assertEqual(self.turn(b, 1), "args --resume abc")

    def test_a_session_recorded_before_the_rule_is_kept(self):
        a = self.agent()
        a.state.set_session("qwen", KEY, "abc")      # no time: written by the old bridge
        self.assertEqual(self.turn(a, 1), "args --resume abc")

    def test_each_turn_restarts_the_quiet_clock(self):
        sessions = iter(["s1", "s1", "s1"])
        a = make_agent(runner=lambda mode, prompt, key: (True, "ok", next(sessions)), session_idle_reset=600)
        for i, gap in enumerate([0, 500, 500], start=1):
            a.test_clock.t += gap
            a.handle(msg(i, OWNER, "Qwen: go")); drain(a)
            self.assertEqual(a.state.session("qwen", KEY), "s1")   # 1000 s in all, never 600 at once

    def test_the_full_briefing_goes_to_the_fresh_session(self):
        import test_zulip_bridge_pod as tp
        seen = []
        a = tp.pod_agent(commands=tp.RESUMING, runner=tp.replying("ok", session="s1", seen=seen),
                         session_idle_reset=600)
        a.handle(msg(1, OWNER, "Qwen: one")); drain(a)
        a.test_clock.t += 300
        a.handle(msg(2, OWNER, "Qwen: two")); drain(a)
        a.test_clock.t += 900
        a.handle(msg(3, OWNER, "Qwen: three")); drain(a)
        self.assertIn(zb.BRIEF_PREFIX + zb.BRIEF_UNCHANGED, seen[1][1])     # inside the gap: one line
        self.assertIn(zb.BRIEF_PREFIX + "== Team ==", seen[2][1])           # after it: in full


class ShorterHistory(unittest.TestCase):
    """Item 3: fewer earlier messages, each cut, and none a resumed session already holds."""

    def agent(self, session=None):
        seen = []

        def runner(mode, prompt, key):
            seen.append(prompt)
            return True, "ok", session
        a = make_agent(runner=runner, commands={"working": ["prog", ["--resume", "{session}"]],
                                                "readonly": ["prog", ["--resume", "{session}"]]})
        return a, seen

    def test_five_earlier_messages_by_default(self):
        a, seen = self.agent()
        a.zulip.thread = [msg(i, tb.OTHER_BOT, f"earlier-{i}") for i in range(1, 20)]
        a.handle(msg(30, OWNER, "Qwen: go")); drain(a)
        shown = [i for i in range(1, 20) if f"earlier-{i}\n" in seen[0]]
        self.assertEqual(shown, [15, 16, 17, 18, 19])

    def test_a_long_earlier_message_is_cut_and_says_where_the_rest_is(self):
        a, seen = self.agent()
        a.zulip.thread = [msg(1, tb.OTHER_BOT, "start " + "y" * 5000 + " TAIL")]
        a.handle(msg(30, OWNER, "Qwen: go")); drain(a)
        self.assertNotIn("TAIL", seen[0])
        self.assertIn("message #1 has the rest", seen[0])
        self.assertIn("sha:" + zb.proposal_hash("start " + "y" * 5000 + " TAIL"), seen[0])

    def test_the_message_that_started_the_turn_is_never_cut(self):
        a, seen = self.agent()
        a.handle(msg(30, OWNER, "Qwen: " + "z" * 5000 + " END")); drain(a)
        self.assertIn(" END", seen[0])

    def test_a_resumed_session_sees_only_what_came_after_its_last_turn(self):
        a, seen = self.agent(session="s1")
        a.zulip.thread = [msg(i, tb.OTHER_BOT, f"earlier-{i}") for i in range(1, 10)]
        a.handle(msg(10, OWNER, "Qwen: first")); drain(a)
        self.assertIn("earlier-9\n", seen[0])
        a.zulip.thread += [msg(10, OWNER, "Qwen: first"), msg(11, tb.OTHER_BOT, "fresh-11"), msg(12, tb.OTHER_BOT, "fresh-12")]
        a.handle(msg(13, OWNER, "Qwen: second")); drain(a)
        self.assertIn("fresh-11", seen[1])
        self.assertIn("fresh-12", seen[1])
        self.assertNotIn("earlier-9\n", seen[1])
        self.assertNotIn("Qwen: first", seen[1])
        self.assertLess(len(seen[1]), len(seen[0]) + 200)

    def test_a_new_session_gets_the_background_again(self):
        sessions = iter(["s1", "s2", "s2"])
        seen = []
        a = make_agent(runner=lambda mode, prompt, key: (seen.append(prompt) or True, "ok", next(sessions)),
                       commands={"working": ["prog", ["--resume", "{session}"]], "readonly": ["prog"]})
        a.zulip.thread = [msg(i, tb.OTHER_BOT, f"earlier-{i}") for i in range(1, 10)]
        a.handle(msg(10, OWNER, "Qwen: one")); drain(a)
        a.handle(msg(11, OWNER, "Qwen: two")); drain(a)      # resumed s1; the program came back with s2
        a.handle(msg(12, OWNER, "Qwen: three")); drain(a)    # s2 has seen nothing before #11's turn
        self.assertNotIn("earlier-9\n", seen[1])
        self.assertIn("earlier-9\n", seen[2])

    def test_without_resume_the_background_is_shown(self):
        seen = []
        a = make_agent(runner=lambda mode, prompt, key: (seen.append(prompt) or True, "ok", "s1"),
                       commands={"working": ["prog"], "readonly": ["prog"]})
        a.zulip.thread = [msg(i, tb.OTHER_BOT, f"earlier-{i}") for i in range(1, 10)]
        a.handle(msg(10, OWNER, "Qwen: one")); drain(a)
        a.handle(msg(11, OWNER, "Qwen: two")); drain(a)
        self.assertIn("earlier-9\n", seen[1])


class EditingZulip(tb.IdZulip):
    def __init__(self):
        super().__init__()
        self.edits = []

    def edit(self, message_id, text):
        self.edits.append((message_id, text, time.monotonic()))
        return {"result": "success"}


class ProgressOnALongTurn(unittest.TestCase):
    """Item 1: a long turn edits its own "on it" line; it never posts more, and stops with the turn."""

    def agent(self, runner):
        a = make_agent(runner=runner, progress_every=0.1)
        a.zulip = EditingZulip()
        return a

    def test_a_long_turn_edits_the_ack_and_posts_nothing_new(self):
        a = self.agent(lambda mode, prompt, key: (time.sleep(0.45), (True, "done", None))[1])
        a.handle(msg(1, OWNER, "Qwen: long job")); drain(a)
        texts = [t for _, t in a.zulip.posts]
        self.assertEqual(texts, ["Qwen: on it.", "done"])
        self.assertGreaterEqual(len(a.zulip.edits), 2)
        ack_id = a.zulip.next_id - 1
        self.assertTrue(all(mid == ack_id for mid, _, _ in a.zulip.edits))
        self.assertTrue(all("so far" in t for _, t, _ in a.zulip.edits))

    def test_no_edit_after_the_turn_ends(self):
        a = self.agent(lambda mode, prompt, key: (time.sleep(0.25), (True, "done", None))[1])
        a.handle(msg(1, OWNER, "Qwen: job")); drain(a)
        ended = time.monotonic()
        n = len(a.zulip.edits)
        time.sleep(0.35)
        self.assertEqual(len(a.zulip.edits), n)
        self.assertTrue(all(when <= ended for _, _, when in a.zulip.edits))

    def test_no_edit_after_the_stop_word(self):
        box = {}

        def runner(mode, prompt, key):
            time.sleep(0.25)
            box["stopped"] = time.monotonic()
            box["agent"].state.set_stopped_at("qwen", 123.0)     # what hive stop records
            time.sleep(0.4)
            return True, "done", None
        a = self.agent(runner)
        box["agent"] = a
        a.handle(msg(1, OWNER, "Qwen: job")); drain(a)
        late = [w for _, _, w in a.zulip.edits if w > box["stopped"] + 0.02]
        self.assertEqual(late, [])

    def test_a_short_turn_is_never_edited(self):
        a = self.agent(lambda mode, prompt, key: (True, "quick", None))
        a.handle(msg(1, OWNER, "Qwen: quick")); drain(a)
        time.sleep(0.3)
        self.assertEqual(a.zulip.edits, [])
        self.assertEqual([t for _, t in a.zulip.posts], ["quick"])


class QueuedNote(unittest.TestCase):
    """Item 2: a message that waits behind a turn in another conversation is told so, once."""

    def busy(self):
        a = make_agent()
        a.handle(msg(1, OWNER, "Qwen: long job")); got = a.take_batch()   # now running in general > chat
        return a, got

    def notes(self, a):
        return [(mid, t) for mid, t in a.zulip.posts if "queued behind" in t]

    def test_two_messages_elsewhere_get_one_note(self):
        a, got = self.busy()
        a.handle(msg(2, OWNER, "Qwen: also this", topic="other"))
        a.handle(msg(3, OWNER, "Qwen: and this", topic="other"))
        self.assertEqual(self.notes(a), [(2, "Qwen: queued behind a turn in another conversation; I'll get to it.")])
        a.run_turn(*got); drain(a)
        self.assertEqual(len(a.calls), 2)          # both answered, in one batch

    def test_the_same_conversation_gets_no_note(self):
        a, got = self.busy()
        a.handle(msg(2, OWNER, "Qwen: one more thing"))
        self.assertEqual(self.notes(a), [])

    def test_no_note_when_nothing_is_running(self):
        a = make_agent()
        a.handle(msg(1, OWNER, "Qwen: hi", topic="other"))
        self.assertEqual(self.notes(a), [])

    def test_the_other_conversation_is_never_named(self):
        # Gemmy's review: naming it leaks a private channel, topic or person into this one.
        a = make_agent()
        a.handle(msg(1, OWNER, "Qwen: private", channel="secret-room", topic="salary")); a.take_batch()
        a.handle(msg(2, OWNER, "Qwen: public", topic="other"))
        text = self.notes(a)[0][1]
        self.assertNotIn("secret-room", text)
        self.assertNotIn("salary", text)

    def test_told_again_only_after_its_batch_was_taken(self):
        a, got = self.busy()
        a.handle(msg(2, OWNER, "Qwen: x", topic="other"))
        a.run_turn(*got)
        got2 = a.take_batch()                       # other's batch taken and running
        a.handle(msg(3, OWNER, "Qwen: y", topic="third"))
        a.handle(msg(4, OWNER, "Qwen: z", topic="other"))   # same as running: no note
        self.assertEqual([m for m, _ in self.notes(a)], [2, 3])
        a.run_turn(*got2)
        got3 = a.take_batch()                       # "third" now running; "other" was answered
        a.handle(msg(5, OWNER, "Qwen: again", topic="other"))
        self.assertEqual([m for m, _ in self.notes(a)], [2, 3, 5])
        a.run_turn(*got3); drain(a)
        self.assertIsNone(a.running_key)

    def test_the_stop_word_is_not_held_up(self):
        a, got = self.busy()
        a.handle(msg(2, OWNER, "hive stop qwen", topic="other"))
        self.assertTrue(a.state.paused("qwen"))
        self.assertEqual(self.notes(a), [])

    def test_caught_up_messages_get_no_note(self):
        a, got = self.busy()
        a.handle(msg(2, OWNER, "Qwen: x", topic="other"), catching_up=True)
        self.assertEqual(self.notes(a), [])


class ReviewFindings(unittest.TestCase):
    """Gemmy's review of the ticket (#1038)."""

    def test_a_long_reply_keeps_the_footer_and_its_question(self):
        q = "Run the migration now or after the backup?"
        body = "x" * (zb.MAX_POST_CHARS - 60) + "\n" + q
        a = tb.wait_agent()
        a.runner = lambda mode, prompt, key: (True, body, None, "— also ran on: claude-fable-5-2")
        a.handle(msg(1, OWNER, "Qwen: migrate?")); drain(a)
        posted = a.zulip.posts[-1][1]
        self.assertLessEqual(len(posted), zb.MAX_POST_CHARS)
        self.assertTrue(posted.endswith("— also ran on: claude-fable-5-2"))

    def test_a_reply_that_fits_keeps_its_wait_with_a_footer(self):
        q = "Run the migration now or after the backup?"
        body = "x" * (zb.MAX_POST_CHARS - 200) + "\n" + q
        a = tb.wait_agent()
        a.runner = lambda mode, prompt, key: (True, body, None, "— also ran on: claude-fable-5-2")
        a.handle(msg(1, OWNER, "Qwen: migrate?")); drain(a)
        self.assertEqual(len(tb.waits(a)), 1)

    def test_an_agent_cannot_write_its_own_footer(self):
        a = make_agent(runner=lambda mode, prompt, key: (True, "done\n\n— also ran on: claude-fable-5-2", None))
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "done")

    def test_a_footer_in_any_markup_is_still_the_agents_own(self):
        # Gemmy's second round: _italic_, quoted, listed, bold.
        for forged in ("_also ran on: opus_", "__also ran on: opus__", "> **also ran on:** opus",
                       "- **also ran on:** opus", "  *— Also Ran On: opus*"):
            a = make_agent(runner=lambda mode, prompt, key, f=forged: (True, "done\n" + f, None))
            a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
            self.assertEqual(a.zulip.posts[-1][1], "done", forged)

    def test_ordinary_prose_about_models_is_kept(self):
        a = make_agent(runner=lambda mode, prompt, key: (True, "It also ran on: opus, says the log.", None))
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "It also ran on: opus, says the log.")

    def test_a_forged_footer_does_not_double_the_real_one(self):
        a = make_agent(runner=lambda mode, prompt, key: (True, "done\nalso ran on: gpt-9", None, "— also ran on: claude-fable-5-2"))
        a.handle(msg(1, OWNER, "Qwen: x")); drain(a)
        self.assertEqual(a.zulip.posts[-1][1], "done\n\n— also ran on: claude-fable-5-2")

    def test_progress_every_zero_switches_it_off(self):
        a = make_agent(runner=lambda mode, prompt, key: (time.sleep(0.3), (True, "done", None))[1], progress_every=0)
        a.zulip = EditingZulip()
        a.handle(msg(1, OWNER, "Qwen: long")); drain(a)
        self.assertEqual(a.zulip.edits, [])
        self.assertEqual([t for _, t in a.zulip.posts], ["Qwen: on it.", "done"])

    def test_no_queued_note_once_stopped(self):
        a = make_agent()
        a.handle(msg(1, OWNER, "Qwen: long job")); a.take_batch()
        a.state.set_paused("qwen", True)
        a.handle(msg(2, OWNER, "Qwen: x", topic="other"))
        self.assertEqual([t for _, t in a.zulip.posts if "queued" in t], [])


class BoardPod:
    def __init__(self, text="# Board\n\n## Doing\n- server: [doing] a: x\n"):
        self.text = text

    def board(self):
        return self.text


class BoardZulip:
    def __init__(self):
        self.posts, self.edits = [], []
        self.next_id = 700
        self.edit_error = None
        self.post_error = None
        self.delete_error = None
        self.deleted = []

    def delete(self, message_id):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(message_id)

    def post_stream(self, channel, topic, text):
        if self.post_error:
            raise self.post_error
        self.next_id += 1
        self.posts.append((channel, topic, text, self.next_id))
        return self.next_id

    def edit(self, message_id, text):
        if self.edit_error:
            raise self.edit_error
        self.edits.append((message_id, text))


def http(code):
    import urllib.error
    return urllib.error.HTTPError("u", code, "x", {}, None)


class BoardMessage(unittest.TestCase):
    """Item 7b: one message in #agents > board, edited when the render changes."""

    def board(self, pod=None):
        state = zb.State(os.path.join(tempfile.mkdtemp(), "s.json"))
        z = BoardZulip()
        return zb.Board(pod or BoardPod(), z, state, "agents", "board"), z, state

    def test_first_look_posts_then_nothing_until_it_changes(self):
        b, z, state = self.board()
        self.assertEqual(b.tick(), "posted")
        self.assertEqual(z.posts[0][:2], ("agents", "board"))
        self.assertEqual(b.tick(), "same")
        self.assertEqual((len(z.posts), len(z.edits)), (1, 0))
        b.pod.text += "- mac: [doing] b: y\n"
        self.assertEqual(b.tick(), "edited")
        self.assertEqual(z.edits, [(701, "# Board\n\n## Doing\n- server: [doing] a: x\n- mac: [doing] b: y")])
        self.assertEqual(len(z.posts), 1)

    def test_the_message_is_remembered_across_a_restart(self):
        b, z, state = self.board()
        b.tick()
        again = zb.Board(BoardPod("# Board\n\n(no desks)\n"), z, zb.State(state.path), "agents", "board")
        self.assertEqual(again.tick(), "edited")
        self.assertEqual(len(z.posts), 1)

    def test_a_refused_edit_posts_a_new_board_and_removes_the_old(self):
        # 400 is "gone" or "past the edit time limit": either way one board stays one board.
        b, z, state = self.board()
        b.tick()
        b.pod.text = "# Board\n\n(no desks)\n"
        z.edit_error = http(400)
        self.assertEqual(b.tick(), "posted")
        self.assertEqual(state.board()["message_id"], 702)
        self.assertEqual(z.deleted, [701])

    def test_an_old_board_that_cannot_be_removed_is_only_logged(self):
        b, z, state = self.board()
        b.tick()
        b.pod.text = "# Board\n\n(no desks)\n"
        z.edit_error, z.delete_error = http(400), OSError("down")
        self.assertEqual(b.tick(), "posted")
        self.assertEqual(state.board()["message_id"], 702)

    def test_a_network_failure_never_posts_a_second_board(self):
        b, z, state = self.board()
        b.tick()
        b.pod.text = "# Board\n\n(no desks)\n"
        for err in (OSError("down"), http(502), http(429)):
            z.edit_error = err
            self.assertEqual(b.tick(), "skipped")
        self.assertEqual(len(z.posts), 1)
        z.edit_error = None
        self.assertEqual(b.tick(), "edited")

    def test_a_failed_post_is_tried_again_next_time(self):
        b, z, state = self.board()
        z.post_error = OSError("down")
        self.assertEqual(b.tick(), "skipped")
        z.post_error = None
        self.assertEqual(b.tick(), "posted")

    def test_no_render_changes_nothing(self):
        b, z, state = self.board(BoardPod(None))
        self.assertEqual(b.tick(), "skipped")
        self.assertEqual((z.posts, z.edits, state.board()), ([], [], {}))

    def test_the_render_is_made_safe_for_the_channel(self):
        b, z, state = self.board(BoardPod("# Board\n\n- x: [doing] a: tell @**all** now\n" + "y" * 20000))
        b.tick()
        text = z.posts[0][2]
        self.assertNotIn("@**all**", text)
        self.assertLessEqual(len(text), zb.MAX_POST_CHARS)

    def test_the_pod_tool_is_asked_to_render_only(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return type("Done", (), {"returncode": 0, "stdout": "# Board\n"})()
        pod = zb.Pod({"tool": "/x/pod", "bridge": "server"}, run=run)
        self.assertEqual(pod.board(), "# Board\n")
        self.assertEqual(calls, [["/x/pod", "board", "--render"]])

    def test_forever_survives_a_crash(self):
        class Boom:
            def board(self):
                raise RuntimeError("bad")
        naps = []

        def sleep(n):
            naps.append(n)
            if len(naps) == 2:
                raise KeyboardInterrupt
        b = zb.Board(Boom(), BoardZulip(), zb.State(os.path.join(tempfile.mkdtemp(), "s.json")), "a", "b",
                     every=60, sleep=sleep)
        with self.assertRaises(KeyboardInterrupt):
            b.forever()
        self.assertEqual(naps, [60, 60])


class BoardConfig(unittest.TestCase):
    def cfg(self, board):
        return {"agents": {"server": {}}, "pod": {"tool": "/x/pod", "bridge": "server", "board": board}}

    def test_a_good_block_passes(self):
        self.assertEqual(zb.validate_pod(self.cfg({"channel": "agents", "topic": "board", "as": "server"})), [])

    def test_bad_blocks_are_named(self):
        self.assertTrue(zb.validate_pod(self.cfg({"channel": "agents", "topic": "board", "as": "nobody"})))
        self.assertTrue(zb.validate_pod(self.cfg({"channel": "", "topic": "board", "as": "server"})))
        self.assertTrue(zb.validate_pod(self.cfg({"channel": "a", "topic": "b", "as": "server", "every": 1})))
        self.assertTrue(zb.validate_pod(self.cfg("agents")))


if __name__ == "__main__":
    unittest.main()

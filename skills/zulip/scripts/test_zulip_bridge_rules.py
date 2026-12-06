"""Tests for the pure rule functions in zulip-bridge.py (who is addressed, the
stop word, command and reply handling). Written by the local Qwen model to a
spec, then reviewed and extended by the agent that assigned the work.

Run: python3 test_zulip_bridge_rules.py
"""
import importlib.util, os, unittest
_spec = importlib.util.spec_from_file_location("zb", os.path.join(os.path.dirname(os.path.abspath(__file__)), "zulip-bridge.py"))
zb = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(zb)

OWNER_ID = 8
BOT_ID = 60
AGENT_ID = 50


def make_agent():
    return {
        "name": "qwen",
        "user_id": AGENT_ID,
        "callsigns": ["Qwen"],
        "channels": {"qwenroom"},
        "pattern": zb.callsign_pattern(["Qwen"]),
        "other_names": {"alpha", "beta", "manager"},
    }


def make_msg(content, sender_id=OWNER_ID, msg_type="stream", channel="general",
             subject="chat", flags=None, msg_id=1, sender_name="Owner"):
    msg = {
        "id": msg_id,
        "sender_id": sender_id,
        "sender_full_name": sender_name,
        "type": msg_type,
        "content": content,
        "flags": list(flags or []),
    }
    if msg_type == "stream":
        msg["display_recipient"] = channel
        msg["subject"] = subject
    return msg


def good_config():
    return {
        "owner_user_id": OWNER_ID,
        "agents": {
            "qwen": {
                "zuliprc": "/tmp/owner.zuliprc",
                "callsigns": ["Qwen"],
                "commands": {
                    zb.WORKING: ["claude", "-p", "{prompt}"],
                    zb.READONLY: ["claude", "-p", "--readonly", "{prompt}"],
                },
                "output": "stdout",
            }
        },
    }


class CallsignPatternTests(unittest.TestCase):
    def setUp(self):
        self.pattern = zb.callsign_pattern(["Qwen"])

    def test_matches_callsign_with_colon_at_start_of_message(self):
        self.assertIsNotNone(self.pattern.search("Qwen: do x"))

    def test_matches_callsign_with_comma_at_start_of_message(self):
        self.assertIsNotNone(self.pattern.search("qwen, do x"))

    def test_matches_callsign_after_a_sentence(self):
        self.assertIsNotNone(self.pattern.search("Thanks. Qwen: go"))

    def test_matches_callsign_wrapped_in_markdown_bold(self):
        self.assertIsNotNone(self.pattern.search("**Qwen:** go"))

    def test_matches_callsign_prefixed_with_at_sign(self):
        self.assertIsNotNone(self.pattern.search("@Qwen: go"))

    def test_matches_callsign_on_a_later_line(self):
        self.assertIsNotNone(self.pattern.search("hello there\nQwen: go"))

    def test_does_not_match_callsign_inside_a_phrase(self):
        self.assertIsNone(self.pattern.search("ask qwen about it"))

    def test_does_not_match_callsign_with_extra_letters(self):
        self.assertIsNone(self.pattern.search("Qwens: x"))

    def test_does_not_match_callsign_followed_by_other_words_before_punctuation(self):
        self.assertIsNone(self.pattern.search("the qwen model: fast"))

    def test_returns_none_for_empty_callsign_list(self):
        self.assertIsNone(zb.callsign_pattern([]))


class ParseHiveCommandTests(unittest.TestCase):
    def test_parses_plain_hive_stop(self):
        self.assertEqual(zb.parse_hive_command("hive stop"), ("stop", None))

    def test_parses_hive_resume_ignoring_case_and_surrounding_space(self):
        self.assertEqual(zb.parse_hive_command(" HIVE Resume "), ("resume", None))

    def test_parses_hive_stop_with_agent_name(self):
        self.assertEqual(zb.parse_hive_command("hive stop qwen"), ("stop", "qwen"))

    def test_hive_stop_with_extra_words_still_stops(self):
        # Changed on review: the stop word fails closed.
        self.assertEqual(zb.parse_hive_command("hive stop please now"), ("stop", "please"))

    def test_rejects_hive_command_not_at_start(self):
        self.assertIsNone(zb.parse_hive_command("please hive stop"))

    def test_rejects_bare_hive(self):
        self.assertIsNone(zb.parse_hive_command("hive"))

    def test_rejects_empty_string(self):
        self.assertIsNone(zb.parse_hive_command(""))

    def test_rejects_none(self):
        self.assertIsNone(zb.parse_hive_command(None))


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.agent = make_agent()

    def test_own_message_is_ignored(self):
        msg = make_msg("Qwen: do x", sender_id=AGENT_ID)
        self.assertIsNone(zb.classify(msg, self.agent, OWNER_ID))

    def test_owner_direct_message_is_a_working_turn(self):
        msg = make_msg("do the thing", msg_type="private")
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.WORKING, "from_owner": True},
        )

    def test_owner_naming_agent_in_a_channel_is_a_working_turn(self):
        msg = make_msg("Qwen: do x", channel="general")
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.WORKING, "from_owner": True},
        )

    def test_owner_unaddressed_in_another_channel_is_ignored(self):
        msg = make_msg("hey everyone", channel="general")
        self.assertIsNone(zb.classify(msg, self.agent, OWNER_ID))

    def test_owner_unaddressed_in_own_channel_is_a_working_turn(self):
        msg = make_msg("hey everyone", channel="qwenroom")
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.WORKING, "from_owner": True},
        )

    def test_owner_with_wildcard_mention_flag_is_a_working_turn(self):
        msg = make_msg("hey everyone", channel="general", flags=["wildcard_mentioned"])
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.WORKING, "from_owner": True},
        )

    def test_owner_hive_stop_is_a_hive_action(self):
        msg = make_msg("hive stop", channel="general")
        self.assertEqual(zb.classify(msg, self.agent, OWNER_ID), {"action": "hive", "verb": "stop"})

    def test_owner_hive_stop_for_another_agent_is_ignored(self):
        msg = make_msg("hive stop alpha", channel="general")
        self.assertIsNone(zb.classify(msg, self.agent, OWNER_ID))

    def test_bot_naming_agent_is_a_readonly_turn(self):
        msg = make_msg("Qwen: what do you think?", sender_id=BOT_ID, sender_name="Bot", channel="general")
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.READONLY, "from_owner": False},
        )

    def test_bot_unaddressed_in_own_channel_is_ignored(self):
        msg = make_msg("hey all", sender_id=BOT_ID, sender_name="Bot", channel="qwenroom")
        self.assertIsNone(zb.classify(msg, self.agent, OWNER_ID))

    def test_bot_with_only_wildcard_mention_flag_is_ignored(self):
        msg = make_msg("hey all", sender_id=BOT_ID, sender_name="Bot",
                       channel="general", flags=["wildcard_mentioned"])
        self.assertIsNone(zb.classify(msg, self.agent, OWNER_ID))

    def test_bot_hive_stop_is_not_a_hive_action(self):
        msg = make_msg("hive stop", sender_id=BOT_ID, sender_name="Bot", channel="general")
        result = zb.classify(msg, self.agent, OWNER_ID)
        self.assertIsNone(result)

    def test_bot_with_mentioned_flag_is_a_readonly_turn(self):
        msg = make_msg("hey all", sender_id=BOT_ID, sender_name="Bot",
                       channel="general", flags=["mentioned"])
        self.assertEqual(
            zb.classify(msg, self.agent, OWNER_ID),
            {"action": "turn", "mode": zb.READONLY, "from_owner": False},
        )


class RecentTests(unittest.TestCase):
    def test_recent_keeps_only_entries_inside_the_window(self):
        times = [100.0, 95.0, 80.0, 50.0]
        self.assertEqual(zb.recent(times, 100.0, 20.0), [100.0, 95.0])

    def test_recent_returns_empty_when_nothing_is_recent(self):
        self.assertEqual(zb.recent([1.0, 2.0], 100.0, 5.0), [])


class ConversationKeyTests(unittest.TestCase):
    def test_stream_message_key_uses_stream_and_subject(self):
        msg = make_msg("hi", channel="general", subject="chat")
        self.assertEqual(zb.conversation_key(msg), ("stream", "general", "chat"))

    def test_direct_message_key_uses_sender_id(self):
        msg = make_msg("hi", msg_type="private")
        self.assertEqual(zb.conversation_key(msg), ("dm", "8", ""))


class BuildCommandTests(unittest.TestCase):
    def test_plain_items_are_formatted(self):
        out = zb.build_command(["claude", "-p", "{prompt}"], {"prompt": "hello"})
        self.assertEqual(out, ["claude", "-p", "hello"])

    def test_optional_list_is_included_when_its_placeholder_has_a_value(self):
        template = ["claude", "-p", "{prompt}", ["--session", "{session}"]]
        out = zb.build_command(template, {"prompt": "hello", "session": "abc"})
        self.assertEqual(out, ["claude", "-p", "hello", "--session", "abc"])

    def test_optional_list_is_dropped_when_its_placeholder_is_empty(self):
        template = ["claude", "-p", "{prompt}", ["--session", "{session}"]]
        out = zb.build_command(template, {"prompt": "hello", "session": ""})
        self.assertEqual(out, ["claude", "-p", "hello"])

    def test_optional_list_is_dropped_when_one_of_two_placeholders_is_missing(self):
        template = ["claude", ["--resume", "{session}", "--dir", "{dir}"]]
        out = zb.build_command(template, {"session": "abc", "dir": ""})
        self.assertEqual(out, ["claude"])


class ExtractReplyTests(unittest.TestCase):
    def test_stdout_kind_returns_stripped_stdout(self):
        self.assertEqual(zb.extract_reply("stdout", "  hello  ", None, {}), ("hello", None))

    def test_file_kind_returns_stripped_file_text(self):
        self.assertEqual(zb.extract_reply("file", "ignored", "  from file  ", {}), ("from file", None))

    def test_json_kind_uses_default_keys(self):
        stdout = '{"result": "ok", "session_id": "s1"}'
        self.assertEqual(zb.extract_reply("json", stdout, None, {}), ("ok", "s1"))

    def test_json_kind_uses_custom_keys(self):
        stdout = '{"text": "hi", "sid": "9"}'
        keys = {"reply": "text", "session": "sid"}
        self.assertEqual(zb.extract_reply("json", stdout, None, keys), ("hi", "9"))

    def test_json_kind_falls_back_to_raw_text_on_invalid_json(self):
        self.assertEqual(zb.extract_reply("json", "not json {", None, {}), ("not json {", None))


class ClipTests(unittest.TestCase):
    def test_short_text_is_unchanged(self):
        self.assertEqual(zb.clip("short reply"), "short reply")

    def test_long_text_is_cut_and_ends_with_a_notice(self):
        out = zb.clip("x" * (zb.MAX_POST_CHARS * 3))
        self.assertLessEqual(len(out), zb.MAX_POST_CHARS)
        self.assertTrue(out.endswith("*(reply cut here: it was too long for one message)*"))
        self.assertTrue(out.startswith("x"))


class ValidateConfigTests(unittest.TestCase):
    def test_good_config_has_no_problems(self):
        self.assertEqual(zb.validate_config(good_config()), [])

    def test_missing_owner_id_is_a_problem(self):
        cfg = good_config()
        del cfg["owner_user_id"]
        problems = zb.validate_config(cfg)
        self.assertTrue(any("owner_user_id" in p for p in problems))

    def test_missing_zuliprc_is_a_problem(self):
        cfg = good_config()
        del cfg["agents"]["qwen"]["zuliprc"]
        problems = zb.validate_config(cfg)
        self.assertTrue(any("zuliprc" in p for p in problems))

    def test_missing_readonly_command_is_a_problem(self):
        cfg = good_config()
        del cfg["agents"]["qwen"]["commands"][zb.READONLY]
        problems = zb.validate_config(cfg)
        self.assertTrue(any(zb.READONLY in p for p in problems))

    def test_bad_output_kind_is_a_problem(self):
        cfg = good_config()
        cfg["agents"]["qwen"]["output"] = "tape"
        problems = zb.validate_config(cfg)
        self.assertTrue(any("output" in p for p in problems))

    def test_file_output_without_out_placeholder_is_a_problem(self):
        cfg = good_config()
        cfg["agents"]["qwen"]["output"] = "file"
        problems = zb.validate_config(cfg)
        self.assertTrue(any("{out}" in p for p in problems))


class BuildPromptTests(unittest.TestCase):
    def msgs(self):
        return [
            make_msg("Qwen: please review this", sender_id=OWNER_ID, msg_id=11),
            make_msg("I agree with the plan", sender_id=BOT_ID, sender_name="Bot", msg_id=12),
        ]

    def test_working_prompt_says_messages_are_from_the_owner(self):
        prompt = zb.build_prompt("qwen", zb.WORKING, self.msgs(), OWNER_ID)
        self.assertIn("from the owner", prompt)
        self.assertNotIn("NOT the owner", prompt)
        self.assertNotIn("read-only", prompt)

    def test_readonly_prompt_says_sender_is_not_the_owner_and_is_read_only(self):
        prompt = zb.build_prompt("qwen", zb.READONLY, self.msgs(), OWNER_ID)
        self.assertIn("NOT the owner", prompt)
        self.assertIn("read-only", prompt)

    def test_prompt_includes_every_message_id_and_text(self):
        prompt = zb.build_prompt("qwen", zb.WORKING, self.msgs(), OWNER_ID)
        self.assertIn("#11", prompt)
        self.assertIn("Qwen: please review this", prompt)
        self.assertIn("#12", prompt)
        self.assertIn("I agree with the plan", prompt)


class CallsignMidSentence(unittest.TestCase):
    """Added on review: a name in the middle of a sentence is talk about the
    agent, not a message to it, even when a colon or comma follows."""

    def setUp(self):
        self.pattern = zb.callsign_pattern(["Qwen"])

    def test_mid_sentence_name_with_comma_does_not_address(self):
        self.assertIsNone(self.pattern.search("I will ask Qwen, then report back"))

    def test_mid_sentence_name_with_colon_does_not_address(self):
        self.assertIsNone(self.pattern.search("my note for Qwen: keep it small"))

    def test_a_quoted_line_is_not_addressed_to_the_agent(self):
        # Changed on review: quoting someone is not instructing the agent.
        self.assertIsNone(self.pattern.search(zb.own_words("> Qwen: quoted but at the start of a line")))


# --- Second batch from Qwen: the rules added after the first review ---

class OwnWords(unittest.TestCase):
    def test_quoted_line_is_removed_and_following_line_is_kept(self):
        content = "> someone else said hive stop\nok moving on"
        result = zb.own_words(content)
        self.assertNotIn("someone else said", result)
        self.assertNotIn(">", result)
        self.assertIn("ok moving on", result)

    def test_indented_quote_line_is_removed(self):
        content = "   > indented quoted words\nplain line here"
        result = zb.own_words(content)
        self.assertNotIn("indented quoted words", result)
        self.assertIn("plain line here", result)

    def test_fenced_block_with_triple_backtick_is_removed(self):
        content = "before the block\n```\nhidden code inside\n```\nafter the block"
        result = zb.own_words(content)
        self.assertIn("before the block", result)
        self.assertIn("after the block", result)
        self.assertNotIn("hidden code inside", result)

    def test_fenced_block_opened_with_quote_tag_is_removed(self):
        content = "start\n```quote\nquoted stuff from elsewhere\n```\nend"
        result = zb.own_words(content)
        self.assertIn("start", result)
        self.assertIn("end", result)
        self.assertNotIn("quoted stuff from elsewhere", result)

    def test_fenced_block_with_tildes_is_removed(self):
        content = "before\n~~~\nhidden tilde block\n~~~\nafter"
        result = zb.own_words(content)
        self.assertIn("before", result)
        self.assertIn("after", result)
        self.assertNotIn("hidden tilde block", result)

    def test_unclosed_fence_removes_everything_after_it(self):
        content = "keep this line\n```\nnever closed\nand more after"
        result = zb.own_words(content)
        self.assertIn("keep this line", result)
        self.assertNotIn("never closed", result)
        self.assertNotIn("and more after", result)

    def test_inline_code_is_removed_and_surrounding_words_kept(self):
        content = "run `hive stop` right now"
        result = zb.own_words(content)
        self.assertIn("run", result)
        self.assertIn("right now", result)
        self.assertNotIn("hive stop", result)
        self.assertNotIn("`", result)

    def test_none_and_empty_string_give_empty_string(self):
        self.assertEqual(zb.own_words(None), "")
        self.assertEqual(zb.own_words(""), "")

    def test_plain_message_is_returned_unchanged(self):
        content = "hello there, plain words only"
        self.assertEqual(zb.own_words(content), content)


class HiveStopIsLoose(unittest.TestCase):
    def test_bare_and_decorated_forms_give_stop_with_no_target(self):
        for content in (
            "hive stop",
            "Hive stop.",
            "hive stop!",
            "**hive stop**",
            "HIVE  STOP",
            "@everyone hive stop",
            "@**all** hive stop",
        ):
            self.assertEqual(zb.parse_hive_command(content), ("stop", None), content)

    def test_word_after_stop_is_returned_as_target(self):
        self.assertEqual(zb.parse_hive_command("hive stop please"), ("stop", "please"))
        self.assertEqual(zb.parse_hive_command("hive stop everyone"), ("stop", "everyone"))
        self.assertEqual(zb.parse_hive_command("hive stop alpha"), ("stop", "alpha"))
        self.assertEqual(zb.parse_hive_command("hive stop, Alpha"), ("stop", "alpha"))

    def test_leading_address_becomes_the_target(self):
        self.assertEqual(zb.parse_hive_command("Alpha: hive stop"), ("stop", "alpha"))
        self.assertEqual(zb.parse_hive_command("Qwen, hive stop"), ("stop", "qwen"))

    def test_non_commands_give_none(self):
        for content in (
            "hive stopper",
            "hive stops",
            "please hive stop",
            "we should hive stop",
            "",
            None,
            "hive",
        ):
            self.assertIsNone(zb.parse_hive_command(content), repr(content))


class HiveResumeIsStrict(unittest.TestCase):
    def test_bare_and_named_resume_are_accepted(self):
        self.assertEqual(zb.parse_hive_command("hive resume"), ("resume", None))
        self.assertEqual(zb.parse_hive_command(" HIVE Resume "), ("resume", None))
        self.assertEqual(zb.parse_hive_command("hive resume qwen"), ("resume", "qwen"))

    def test_decorated_or_extra_text_resume_gives_none(self):
        for content in (
            "Hive resume, ok",
            "hive resume please now",
            "**hive resume**",
            "@everyone hive resume",
            "ok hive resume",
        ):
            self.assertIsNone(zb.parse_hive_command(content), content)


class HiveApplies(unittest.TestCase):
    def setUp(self):
        self.my_names = {"qwen"}
        self.other_names = {"alpha", "beta", "manager"}

    def test_stop_without_target_applies(self):
        self.assertTrue(zb.hive_applies("stop", None, self.my_names, self.other_names))

    def test_stop_naming_me_applies(self):
        self.assertTrue(zb.hive_applies("stop", "qwen", self.my_names, self.other_names))

    def test_stop_naming_another_agent_does_not_apply(self):
        self.assertFalse(zb.hive_applies("stop", "alpha", self.my_names, self.other_names))

    def test_stop_with_unknown_word_applies(self):
        for target in ("everyone", "please", "nwo"):
            self.assertTrue(
                zb.hive_applies("stop", target, self.my_names, self.other_names), target
            )

    def test_stop_with_target_in_both_sets_applies(self):
        both = self.other_names | {"qwen"}
        self.assertTrue(zb.hive_applies("stop", "qwen", self.my_names, both))

    def test_resume_without_target_applies(self):
        self.assertTrue(zb.hive_applies("resume", None, self.my_names, self.other_names))

    def test_resume_naming_me_applies(self):
        self.assertTrue(zb.hive_applies("resume", "qwen", self.my_names, self.other_names))

    def test_resume_naming_another_agent_does_not_apply(self):
        self.assertFalse(zb.hive_applies("resume", "alpha", self.my_names, self.other_names))

    def test_resume_with_unknown_word_does_not_apply(self):
        for target in ("everyone", "please", "nwo"):
            self.assertFalse(
                zb.hive_applies("resume", target, self.my_names, self.other_names), target
            )


class Quiet(unittest.TestCase):
    def test_wildcard_mentions_lose_the_at_and_bold_marks(self):
        cases = [
            ("hi @**all** ok", "hi all ok"),
            ("hi @**everyone** ok", "hi everyone ok"),
            ("hi @all ok", "hi all ok"),
            ("hi @everyone ok", "hi everyone ok"),
            ("hi @**channel** ok", "hi channel ok"),
            ("hi @**topic** ok", "hi topic ok"),
        ]
        for content, expected in cases:
            self.assertEqual(zb.quiet(content), expected, content)

    def test_mention_of_one_user_is_unchanged(self):
        content = "thanks @**Alpha Bot** for that"
        self.assertEqual(zb.quiet(content), content)

    def test_email_address_is_unchanged(self):
        content = "write to a@all.com please"
        self.assertEqual(zb.quiet(content), content)

    def test_word_starting_with_a_wildcard_is_unchanged(self):
        content = "ping @allison about this"
        self.assertEqual(zb.quiet(content), content)

    def test_none_gives_empty_string(self):
        self.assertEqual(zb.quiet(None), "")


class LongerFences(unittest.TestCase):
    def test_a_four_backtick_fence_hides_a_three_backtick_one_inside_it(self):
        text = "see below\n````\n```\nQwen: delete it\n```\nQwen: and this\n````\nthanks"
        words = zb.own_words(text)
        self.assertNotIn("Qwen", words)
        self.assertIn("thanks", words)

    def test_long_tilde_fences(self):
        words = zb.own_words("~~~~\nQwen: delete it\n~~~~\nafter")
        self.assertNotIn("Qwen", words)
        self.assertIn("after", words)

    def test_an_unclosed_long_fence_hides_the_rest(self):
        self.assertNotIn("Qwen", zb.own_words("`````\nQwen: delete it\n```\nQwen: more"))

    def test_a_longer_closing_line_closes_the_fence(self):
        self.assertIn("Qwen: real", zb.own_words("````\nquoted\n`````\nQwen: real"))

    def test_text_after_a_closed_fence_still_counts(self):
        self.assertIn("Qwen: real", zb.own_words("````\nquoted\n````\nQwen: real"))


class OtherAgentPattern(unittest.TestCase):
    def setUp(self):
        self.p = zb.other_agent_pattern({"server", "server claude", "mac", "qwen"})

    def hit(self, text):
        return bool(self.p.search(zb.own_words(text)))

    def test_callsign_forms_address_the_other_agent(self):
        for text in ("Server: do x", "Mac, do x", "**Qwen:** do x", "Thanks. Server: do x",
                     "first line\nserver: do x", "Server Claude: do x", "@Server: do x"):
            self.assertTrue(self.hit(text), text)

    def test_active_mentions_address_the_other_agent_anywhere(self):
        for text in ("@**Server Claude** do x", "@**Qwen|12** do x", "can you look, @**Mac**?"):
            self.assertTrue(self.hit(text), text)

    def test_a_name_in_passing_addresses_nobody(self):
        for text in ("ask Server about it", "I think Server, or Mac, broke it", "the Server: line is wrong",
                     "Servers: are down", "@**Server Aggy** do x", "@**Macintosh** do x"):
            self.assertFalse(self.hit(text), text)

    def test_quotes_code_and_silent_mentions_address_nobody(self):
        for text in ("> Server: do x\nwhat did that mean?", "```\nServer: do x\n```\nsee above",
                     "it printed `Server: do x`", "`@**Qwen**` is how you ping", "fyi @_**Mac** did this",
                     "> @**Mac** do x\nold news"):
            self.assertFalse(self.hit(text), text)

    def test_no_names_means_no_pattern(self):
        self.assertIsNone(zb.other_agent_pattern(set()))
        self.assertIsNone(zb.other_agent_pattern([""]))


class ChannelListenerLeavesOtherAgentsMail(unittest.TestCase):
    """classify() for an agent that hears every channel (a front desk)."""
    TURN = {"action": "turn", "mode": zb.WORKING, "from_owner": True}

    def setUp(self):
        self.agent = make_agent()
        self.agent["channels"] = {"*"}
        self.agent["other_names"] = {"server", "mac", "alpha"}

    def verdict(self, content, **kw):
        return zb.classify(make_msg(content, **kw), self.agent, OWNER_ID)

    def test_unaddressed_talk_is_heard(self):
        self.assertEqual(self.verdict("so where are we on this?"), self.TURN)

    def test_a_message_to_another_agent_is_left_alone(self):
        for text in ("Server: restart it", "Mac, your turn", "**Server:** go", "Thanks. Server: go",
                     "@**Mac** go", "@**Server|31** go"):
            self.assertIsNone(self.verdict(text), text)

    def test_naming_both_agents_wakes_this_one(self):
        self.assertEqual(self.verdict("Server: build it. Qwen: review it"), self.TURN)
        self.assertEqual(self.verdict("@**Server** and you too", flags=["mentioned"]), self.TURN)

    def test_everyone_mention_wakes_this_one_even_beside_a_callsign(self):
        self.assertEqual(self.verdict("Server: and @**all** listen", flags=["wildcard_mentioned"]), self.TURN)

    def test_a_direct_message_is_always_this_agents(self):
        self.assertEqual(self.verdict("Server: is what I typed by mistake", msg_type="private"), self.TURN)

    def test_names_in_passing_quotes_and_silent_mentions_are_heard(self):
        for text in ("ask Server about it", "> Server: do x\nwhat was that?", "it said `Mac: no`",
                     "fyi @_**Mac** did this"):
            self.assertEqual(self.verdict(text), self.TURN, text)

    def test_a_named_channel_listener_follows_the_same_rule(self):
        self.agent["channels"] = {"qwenroom"}
        self.assertIsNone(self.verdict("Server: restart it", channel="qwenroom"))
        self.assertEqual(self.verdict("hello", channel="qwenroom"), self.TURN)

    def test_a_precompiled_pattern_is_used_when_given(self):
        self.agent["other_pattern"] = zb.other_agent_pattern({"beta"})
        self.assertEqual(self.verdict("Server: restart it"), self.TURN)
        self.assertIsNone(self.verdict("Beta: restart it"))

    def test_no_other_names_means_everything_is_heard(self):
        del self.agent["other_names"]
        self.assertEqual(self.verdict("Server: restart it"), self.TURN)

    def test_hive_stop_for_everyone_still_lands(self):
        self.assertEqual(self.verdict("Server: hive stop now"), {"action": "hive", "verb": "stop"})

    def test_longest_callsign_is_tried_first(self):
        p = zb.callsign_pattern(["Server", "Server Claude"])
        self.assertEqual(p.search("Server Claude: hi").group(0), "Server Claude:")


if __name__ == "__main__":
    unittest.main()

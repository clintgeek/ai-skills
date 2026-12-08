"""Team autonomy tier 2: dangerous work by two keys (Server and Gemmy), or the owner.

Run: python3 test_zulip_bridge_two_key.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_zulip_bridge as tb  # noqa: E402

zb, msg, drain = tb.zb, tb.msg, tb.drain
OWNER, QWEN, OTHER_BOT, MANAGER = tb.OWNER, tb.QWEN, tb.OTHER_BOT, tb.MANAGER
SERVER, GEMMY, CODEXKEY, OTHERGEMINI = 90, 91, 92, 93
FAMILIES = {str(SERVER): "claude", str(GEMMY): "gemini", str(CODEXKEY): "claude", str(OTHERGEMINI): "gemini"}
TWO_KEY = {"keys": [SERVER, GEMMY], "channels": ["general"]}


def agent(user_id=QWEN, reply="done", two_key=TWO_KEY, families=FAMILIES):
    a = tb.make_agent(runner=None)
    calls = []

    def runner(mode, prompt, key):
        calls.append((mode, prompt, key))
        return True, reply if not callable(reply) else reply(mode, prompt), None
    a.runner = runner
    a.calls = calls
    a.two_key_keys = set(two_key.get("keys") or ())
    a.two_key_channels = {c.lower() for c in two_key.get("channels") or ()}
    a.two_key_per_hour = two_key.get("max_per_hour", zb.TWO_KEY_PER_HOUR)
    a.families = {int(k): v for k, v in families.items()}
    a.info["user_id"] = user_id
    return a


def put(a, m):
    """A message as Zulip holds it (fetchable by id), and heard live."""
    a.zulip.by_id[m["id"]] = m
    return m


def proposal(a, mid=100, sender=SERVER, text="proposal: qwen — deploy notegeek at abc1234\nexact steps, check, undo",
             topic="ops", channel="general", age=60):
    return put(a, msg(mid, sender, text, channel=channel, topic=topic, age=age))


def approval(a, prop, mid=101, sender=GEMMY, digest=None, topic=None, channel="general", age=30, dm=False):
    digest = digest or zb.two_key_hash(prop)
    return put(a, msg(mid, sender, f"approve #{prop['id']} {digest}", channel=channel,
                      topic=topic or prop["subject"], age=age, dm=dm))


def heard(a, m):
    a.handle(m)
    drain(a)
    return [c[0] for c in a.calls]


class Runs(unittest.TestCase):
    def test_a_proposal_approved_by_the_other_key_runs_once_as_a_working_turn(self):
        a = agent()
        p = proposal(a)
        self.assertEqual(heard(a, approval(a, p)), [zb.WORKING])
        prompt = a.calls[0][1]
        self.assertIn("Authority: two-key", prompt)
        self.assertIn("deploy notegeek at abc1234", prompt)

    def test_the_owner_may_approve(self):
        a = agent()
        p = proposal(a)
        self.assertEqual(heard(a, approval(a, p, sender=OWNER)), [zb.WORKING])

    def test_either_key_may_propose(self):
        a = agent()
        p = proposal(a, sender=GEMMY)
        self.assertEqual(heard(a, approval(a, p, sender=SERVER)), [zb.WORKING])


class Refused(unittest.TestCase):
    def none(self, a, m):
        self.assertEqual(heard(a, m), [])

    def test_a_key_cannot_approve_its_own_proposal(self):
        a = agent(); p = proposal(a)
        self.none(a, approval(a, p, sender=SERVER))

    def test_the_keys_must_be_of_different_families(self):
        a = agent(two_key={"keys": [SERVER, CODEXKEY], "channels": ["general"]})
        p = proposal(a)
        self.none(a, approval(a, p, sender=CODEXKEY))

    def test_a_non_key_cannot_approve(self):
        a = agent(); p = proposal(a)
        self.none(a, approval(a, p, sender=MANAGER))

    def test_a_non_key_of_the_other_family_cannot_approve(self):
        a = agent(); p = proposal(a)
        self.none(a, approval(a, p, sender=OTHERGEMINI))

    def test_a_non_key_proposal_is_never_run_even_with_the_owner(self):
        a = agent(); p = proposal(a, sender=MANAGER)
        self.none(a, approval(a, p, sender=OWNER))

    def test_the_wrong_hash_or_an_edited_proposal(self):
        a = agent(); p = proposal(a)
        self.none(a, approval(a, p, digest="0" * 16))
        b = agent(); q = proposal(b)
        digest = zb.two_key_hash(q)
        q["last_edit_timestamp"] = 999_999
        self.none(b, approval(b, q, digest=digest))

    def test_the_hash_binds_the_text(self):
        a = agent(); p = proposal(a)
        digest = zb.two_key_hash(p)
        p["content"] = p["content"] + " and drop the database"
        self.none(a, approval(a, p, digest=digest))

    def test_another_topic_a_dm_or_a_channel_not_listed(self):
        a = agent(); p = proposal(a)
        self.none(a, approval(a, p, topic="elsewhere"))
        b = agent(); q = proposal(b)
        self.assertNotIn(zb.WORKING, heard(b, approval(b, q, dm=True)))   # a DM gets a read-only answer at most
        c = agent(); r = proposal(c, channel="secret")
        self.none(c, approval(c, r, channel="secret"))

    def test_an_approval_older_than_the_proposal(self):
        a = agent(); p = proposal(a, mid=200)
        self.none(a, approval(a, p, mid=150))

    def test_an_approval_too_late_or_run_too_late(self):
        a = agent(); p = proposal(a, age=3 * 3600)
        self.none(a, approval(a, p, age=10))
        b = agent(); q = proposal(b, age=60)
        b.handle(approval(b, q))
        b.test_clock.t += 3 * 3600          # the bridge was busy or offline: it is stale by run time
        drain(b)
        self.assertEqual(b.calls, [])

    def test_proposed_before_a_stop(self):
        a = agent(); p = proposal(a, age=60)
        a.handle(msg(5, OWNER, "hive stop")); drain(a)
        a.handle(msg(6, OWNER, "hive resume")); drain(a)
        a.calls.clear()
        self.none(a, approval(a, p, age=-10))

    def test_a_proposal_for_another_agent_is_not_ours(self):
        a = agent(); p = proposal(a, text="proposal: mac — restart hammerspoon\nsteps")
        self.none(a, approval(a, p))

    def test_two_agents_in_one_proposal(self):
        a = agent(); p = proposal(a, text="proposal: qwen, mac — restart\nsteps")
        self.none(a, approval(a, p))


class UsedOnce(unittest.TestCase):
    def test_two_approvals_run_one_turn(self):
        a = agent(); p = proposal(a)
        a.handle(approval(a, p, mid=101))
        a.handle(approval(a, p, mid=102, sender=OWNER))
        drain(a)
        self.assertEqual([c[0] for c in a.calls], [zb.WORKING])

    def test_a_later_second_approval_does_not_run_it_again(self):
        a = agent(); p = proposal(a)
        self.assertEqual(heard(a, approval(a, p, mid=101)), [zb.WORKING])
        self.assertEqual(heard(a, approval(a, p, mid=102, sender=OWNER)), [zb.WORKING])

    def test_the_hourly_cap(self):
        a = agent(two_key=dict(TWO_KEY, max_per_hour=2))
        for i in range(3):
            p = proposal(a, mid=300 + 10 * i)
            a.handle(approval(a, p, mid=301 + 10 * i))
            drain(a)
        self.assertEqual(len(a.calls), 2)


class Declines(unittest.TestCase):
    def test_a_decline_by_the_other_key_blocks_its_approval(self):
        a = agent(); p = proposal(a)
        put(a, msg(101, GEMMY, f"decline #{p['id']}", topic="ops", age=40))
        self.assertEqual(heard(a, approval(a, p, mid=102, sender=GEMMY)), [])

    def test_the_owner_overrides_a_key_decline(self):
        a = agent(); p = proposal(a)
        put(a, msg(101, GEMMY, f"decline #{p['id']}", topic="ops", age=40))
        self.assertEqual(heard(a, approval(a, p, mid=102, sender=OWNER)), [zb.WORKING])

    def test_the_owner_decline_is_final(self):
        a = agent(); p = proposal(a)
        put(a, msg(101, OWNER, f"decline #{p['id']}", topic="ops", age=40))
        self.assertEqual(heard(a, approval(a, p, mid=102, sender=OWNER)), [])

    def test_a_decline_after_the_approval_but_before_the_run(self):
        a = agent(); p = proposal(a)
        a.handle(approval(a, p, mid=101))
        put(a, msg(102, OWNER, f"decline #{p['id']}", topic="ops", age=20))
        drain(a)
        self.assertEqual(a.calls, [])

    def test_a_proposers_own_decline_does_not_block_and_other_ids_do_not_count(self):
        a = agent(); p = proposal(a)
        put(a, msg(101, OTHER_BOT, f"decline #{p['id']}", topic="ops", age=40))
        put(a, msg(102, OWNER, f"decline #{p['id'] + 1}", topic="ops", age=35))
        self.assertEqual(heard(a, approval(a, p, mid=103)), [zb.WORKING])


class Review(unittest.TestCase):
    """Gemmy's side: a proposal from the other key starts a review turn, and only that
    turn's trailer can post an approval, which the bridge writes with the hash."""

    def test_a_proposal_from_the_other_key_starts_a_review(self):
        g = agent(user_id=GEMMY, reply="Looks right.\n[two-key: approve]")
        p = proposal(g)
        self.assertEqual(heard(g, p), [zb.READONLY])
        self.assertIn("two-key review", g.calls[0][1])
        posted = [t for _, t in g.zulip.posts]
        self.assertIn(f"approve #{p['id']} {zb.two_key_hash(p)}", posted)
        self.assertFalse(any("[two-key" in t for t in posted))

    def test_decline(self):
        g = agent(user_id=GEMMY, reply="Too vague.\n[two-key: decline]")
        p = proposal(g)
        heard(g, p)
        self.assertIn(f"decline #{p['id']}", [t for _, t in g.zulip.posts])

    def test_no_review_for_its_own_family_a_non_key_or_an_edit(self):
        g = agent(user_id=GEMMY, reply="[two-key: approve]")
        self.assertEqual(heard(g, proposal(g, sender=MANAGER)), [])
        g2 = agent(user_id=SERVER, reply="[two-key: approve]")
        self.assertEqual(heard(g2, proposal(g2, sender=SERVER)), [])          # its own proposal
        g3 = agent(user_id=GEMMY, reply="[two-key: approve]")
        p = proposal(g3); p["last_edit_timestamp"] = 999_999
        self.assertEqual(heard(g3, p), [])

    def test_an_edit_after_the_review_means_no_approval(self):
        def reply(mode, prompt):
            p["content"] += " and more"
            return "ok\n[two-key: approve]"
        g = agent(user_id=GEMMY, reply=reply)
        p = proposal(g)
        heard(g, p)
        self.assertFalse(any(t.startswith("approve #") for _, t in g.zulip.posts))

    def test_a_non_key_agent_does_not_review(self):
        q = agent(user_id=QWEN, reply="[two-key: approve]")
        self.assertEqual(heard(q, proposal(q)), [])


class SigningOracle(unittest.TestCase):
    """Gemmy's round-1 spec finding: a reply must never become a control line by accident."""

    def test_an_ordinary_reply_that_starts_like_an_approval_is_quoted(self):
        a = agent(user_id=GEMMY, reply="approve #100 0123456789abcdef")
        a.handle(msg(100, MANAGER, "Qwen: what would an approval look like?", topic="ops"))
        drain(a)
        text = a.zulip.posts[-1][1]
        self.assertTrue(text.startswith("> approve #100"))
        self.assertIsNone(zb.parse_approve(text))

    def test_a_trailer_from_the_wrong_turn_does_nothing(self):
        a = agent(user_id=GEMMY, reply="fine\n[two-key: approve]")
        a.handle(msg(100, MANAGER, "Qwen: hi", topic="ops"))
        drain(a)
        posted = [t for _, t in a.zulip.posts]
        self.assertFalse(any(t.startswith("approve") for t in posted))
        self.assertFalse(any("[two-key" in t for t in posted))

    def test_a_trailer_anywhere_is_removed(self):
        a = agent(user_id=GEMMY, reply="[two-key: approve]\nand then more words\nand more\nand more")
        a.handle(msg(100, MANAGER, "Qwen: hi", topic="ops"))
        drain(a)
        self.assertFalse(any("[two-key" in t for _, t in a.zulip.posts))

    def test_a_key_holder_proposes_from_a_working_turn(self):
        s = agent(user_id=SERVER, reply="proposal: qwen — deploy notegeek at abc1234\nsteps\n[two-key: propose]")
        s.handle(msg(100, OWNER, "Qwen: get notegeek out", topic="ops"))
        drain(s)
        text = s.zulip.posts[-1][1]
        self.assertTrue(text.startswith("proposal: qwen"))
        self.assertEqual(zb.parse_proposal(text)[0], "qwen")

    def test_a_proposal_from_a_read_only_turn_is_quoted(self):
        s = agent(user_id=SERVER, reply="proposal: qwen — deploy\nsteps\n[two-key: propose]")
        s.handle(msg(100, OTHER_BOT, "Qwen: deploy it", topic="ops"))
        drain(s)
        self.assertTrue(s.zulip.posts[-1][1].startswith("> proposal: qwen"))

    def test_a_non_key_cannot_propose(self):
        q = agent(user_id=QWEN, reply="proposal: qwen — deploy\nsteps\n[two-key: propose]")
        q.handle(msg(100, OWNER, "Qwen: deploy", topic="ops"))
        drain(q)
        self.assertTrue(q.zulip.posts[-1][1].startswith("> proposal"))

    def test_only_key_holders_are_told_how_to_propose(self):
        s = agent(user_id=SERVER); s.handle(msg(100, OWNER, "Qwen: hi", topic="ops")); drain(s)
        q = agent(user_id=QWEN); q.handle(msg(100, OWNER, "Qwen: hi", topic="ops")); drain(q)
        self.assertIn("two-key: propose", s.calls[0][1])
        self.assertNotIn("two-key: propose", q.calls[0][1])


class Config(unittest.TestCase):
    def cfg(self, **tk):
        base = {"owner_user_id": OWNER, "hive_families": FAMILIES,
                "agents": {"q": {"zuliprc": "x", "callsigns": ["Q"], "commands": {"working": ["x"], "readonly": ["x"]}}}}
        if tk is not None:
            base["two_key"] = dict({"keys": [SERVER, GEMMY], "channels": ["general"]}, **tk)
        return base

    def test_good_and_absent(self):
        self.assertEqual(zb.validate_two_key_tier(self.cfg()), [])
        c = self.cfg(); del c["two_key"]
        self.assertEqual(zb.validate_two_key_tier(c), [])

    def test_bad(self):
        for bad in ({"keys": [SERVER]}, {"keys": [SERVER, SERVER]}, {"keys": [SERVER, CODEXKEY]},
                    {"keys": [OWNER, GEMMY]}, {"channels": []}, {"max_per_hour": 0}):
            with self.subTest(bad):
                c = self.cfg(**bad)
                if bad.get("keys") == [OWNER, GEMMY]:
                    c["hive_families"] = dict(FAMILIES, **{str(OWNER): "human"})
                self.assertTrue(zb.validate_two_key_tier(c), bad)


if __name__ == "__main__":
    unittest.main()

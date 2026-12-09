import datetime, importlib.util, json, os, sqlite3, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "helper-usage.py")


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class HelperUsage(unittest.TestCase):
    def run_it(self, *args):
        out = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_counts_today_and_week_from_both_sources(self):
        now = datetime.datetime.now().astimezone()
        today, old, ancient = now - datetime.timedelta(seconds=5), now - datetime.timedelta(days=3), now - datetime.timedelta(days=30)
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "s.db")
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE assistant_usage_events (session_id TEXT, created_at TEXT, total_nano_aiu INTEGER, model TEXT)")
            con.executemany("INSERT INTO assistant_usage_events VALUES (?,?,?,'m')", [
                ("a", iso(today), 2_000_000_000), ("a", iso(today), 1_000_000_000),
                ("b", iso(old), 500_000_000), ("c", iso(ancient), 9_000_000_000)])
            con.commit(); con.close()
            log = os.path.join(d, "q.tsv")
            with open(log, "w") as f:
                f.write("time\tcaller\tmode\tsecs\texit\tprompt_chars\treply_chars\n")
                f.write(f"{today.isoformat()}\tx\tread-only\t35s\t0\t1\t1\n")
                f.write(f"{old.isoformat()}\tx\tread-only\t90s\t1\t1\t1\n")
                f.write("garbage line\n")
            got = self.run_it("--copilot-db", db, "--qwen-log", log, "--label-copilot", "SC")
        cop, qw = got["sections"]
        self.assertEqual(cop["name"], "SC")
        self.assertEqual(cop["rows"][0], ["today", "1 turn · 2 model calls · 3.0 AI credits"])
        self.assertEqual(cop["rows"][1], ["7 days", "2 turns · 3 model calls · 3.5 AI credits"])
        self.assertEqual(qw["rows"][0], ["today", "1 call · 0m 35s working"])
        self.assertEqual(qw["rows"][1], ["7 days", "2 calls (1 failed) · 2m 5s working"])

    def test_tilde_and_odd_characters_in_paths(self):
        with tempfile.TemporaryDirectory() as d:
            odd = os.path.join(d, "a ?#b")
            os.mkdir(odd)
            db = os.path.join(odd, "s.db")
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE assistant_usage_events (session_id TEXT, created_at TEXT, total_nano_aiu INTEGER)")
            con.execute("INSERT INTO assistant_usage_events VALUES ('a', 'not a time', 1), ('b', NULL, NULL)")
            con.commit(); con.close()
            env = dict(os.environ, HOME=odd)
            out = subprocess.run([sys.executable, "-I", SCRIPT, "--copilot-db", "~/s.db", "--qwen-log", "~/none.tsv"],
                                 capture_output=True, text=True, check=True, env=env)
        got = json.loads(out.stdout)
        self.assertEqual(got["sections"][0]["rows"][0], ["today", "0 turns · 0 model calls · 0.0 AI credits"])
        self.assertEqual(len(got["sections"]), 1)

    def test_missing_sources_are_left_out(self):
        got = self.run_it("--copilot-db", "/nonexistent/x.db", "--qwen-log", "/nonexistent/q.tsv")
        self.assertEqual(got, {"sections": []})


if __name__ == "__main__":
    unittest.main()

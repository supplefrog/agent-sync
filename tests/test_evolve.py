"""Real SQLite fixtures. Only the model call is a stand-in."""
import io, json, sqlite3, tempfile, time, unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from evolve import evolve as e


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))).resolve()
        self.enterContext(patch.multiple(e, ROOT=self.tmp / "live", HOME=self.tmp / "private", T3=self.tmp / "t3"))
        for path in (e.ROOT, e.HOME, e.T3 / "caches", e.T3 / "userdata"):
            path.mkdir(parents=True)

    def out(self, call, *args):
        with redirect_stdout(io.StringIO()) as output:
            call(*args)
        return output.getvalue()


class NewModels(Base):
    def setUp(self):
        super().setUp()
        (e.ROOT / "models.json").write_text(json.dumps(dict(roles=dict(
            critic=dict(provider="pi", model="via/one"), builder=dict(provider="claudeAgent", model="big"), images=dict(via="x")))))
        self.offer("pi", "default", "via/one")
        self.offer("claudeAgent", "big")
        self.out(e.new)

    def offer(self, provider, *slugs, status="ready", hours=1):
        (e.T3 / "caches" / f"{provider}.json").write_text(json.dumps(dict(
            status=status, checkedAt=(datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat().replace("+00:00", "Z"),
            models=[dict(slug=s) for s in slugs])))

    def test_reports_a_release_until_it_is_done(self):
        self.assertNotIn("new:", self.out(e.new))
        self.offer("pi", "via/one", "via/two")
        for _ in range(2):
            self.assertIn("new: pi via/two", self.out(e.new))
        e.done("pi", "via/two")
        self.assertNotIn("new:", self.out(e.new))
        self.offer("claudeAgent", "big", "two")  # the same name elsewhere is still untried there
        self.assertIn("new: claudeAgent two", self.out(e.new))

    def test_a_provider_seen_for_the_first_time_has_no_releases(self):
        (e.HOME / "known.json").unlink()
        self.offer("pi", "via/one", status="error")
        self.out(e.new)
        self.offer("pi", "via/one", "via/old")
        text = self.out(e.new)
        self.assertIn("pi: first look, 2 models", text)
        self.assertNotIn("new:", text)

    def test_a_gone_model_is_not_confused_with_a_failed_check(self):
        self.offer("pi", "via/two")
        self.assertIn("gone: critic uses via/one", self.out(e.new))
        for bad in (dict(status="error"), dict(hours=72)):
            self.offer("pi", "via/two", **bad)
            text = self.out(e.new)
            self.assertIn("pi: could not check", text)
            self.assertNotIn("gone", text)


class Looks(Base):
    def answer(self, name, run, picks, spoken=None, shown=None):
        path = e.HOME / f"looks/answers/{name}-{run}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(looks=picks, spoken=spoken, shown=shown)))

    def test_counts_matches_over_both_orders_and_never_scores_half_an_answer(self):
        (e.HOME / "looks-key.json").write_text(json.dumps({"1": {"1": ["A", 0], "2": ["B", 1]}, "2": {"1": ["A", 1], "2": ["B", 0]}, "spoken": "red fox", "shown": "oak"}))
        self.answer("sharp", 1, {"1": "A", "2": "B"}, "Red fox", "OAK")
        self.answer("sharp", 2, {"1": "A", "2": "B"}, "red fox", "oak")
        self.answer("lefty", 1, {"1": "A", "2": "A"}, "red fox")
        self.answer("lefty", 2, {"1": "A", "2": "A"}, "blue fox")
        self.answer("partial", 1, {"1": "A", "2": "B"})
        self.answer("partial", 2, {"1": "A"})
        self.answer("alone", 2, {"1": "A", "2": "B"})
        self.answer("empty", 1, None)
        self.answer("empty", 2, {"1": "A", "2": "B"})
        self.answer("via/nested", 1, {"1": "A", "2": "B"})
        self.answer("extra", 1, {"1": "A", "2": "B", "3": "A"})
        self.answer("extra", 2, {"1": "A", "2": "B"})
        (e.HOME / "looks/answers/folder-1.json").mkdir()
        (e.HOME / "looks/answers/deep-1.json").write_text("[" * 200000)
        self.answer("cut", 2, {"1": "A", "2": "B"})
        (e.HOME / "looks/answers/cut-1.json").write_text('{"looks": {"1"')
        self.assertEqual(self.out(e.looks).splitlines(), [
            "alone: no two complete sets of answers",
            "cut: no two complete sets of answers",
            "deep: no two complete sets of answers",
            "empty: no two complete sets of answers",
            "extra: no two complete sets of answers",
            "folder: no two complete sets of answers",
            "lefty: matched the owner on 1 and 1 of 2; same pick in both orders on 0, 0 of them right. Heard the words in 1 of 2 runs, saw the word in 0.",
            "partial: no two complete sets of answers",
            "sharp: matched the owner on 2 and 2 of 2; same pick in both orders on 2, 2 of them right. Heard the words in 2 of 2 runs, saw the word in 2.",
            "via/nested: no two complete sets of answers"])


class Complaints(Base):
    def setUp(self):
        super().setUp()
        (e.HOME / "skip.txt").write_text(" # comment\nh[id]+e\n", encoding="utf-8-sig")
        self.db = self.enterContext(closing(sqlite3.connect(e.T3 / "userdata/statev2.sqlite", isolation_level=None)))
        self.db.executescript(f"""
            create table projection_projects(project_id,title,workspace_root,deleted_at);
            insert into projection_projects values(1,'public','ok',null),(2,'hide','ok',null),(3,'public','HIDE',null),(4,'gone','ok','2020');
            create table {e.TABLE}threads(thread_id,title,project_id,created_at,payload_json,deleted_at);
            create table {e.TABLE}messages(thread_id,role,created_at,payload_json);
            create table {e.TABLE}turn_items(thread_id,type,payload_json);
        """)
        self.enterContext(patch.object(e, "cheap", lambda: ("pi", "via/small")))
        self.ask = self.enterContext(patch.object(e, "ask", return_value=["Test the result."]))

    def thread(self, tid, project=1, date="2020-01-01", title="t", said=("first request", "a correction"), author="user", deleted=None):
        self.db.execute(f"insert into {e.TABLE}threads values(?,?,?,?,'{{}}',?)", (tid, title, project, date, deleted))
        for n, text in enumerate(said):
            self.say(tid, text, f"{date}T00:{n // 60:02}:{n % 60:02}Z", author if n else "user")

    def say(self, tid, text, when, author="user"):
        self.db.execute(f"insert into {e.TABLE}messages values(?,'user',?,?)", (tid, when, json.dumps(dict(text=text, createdBy=author))))

    def test_only_owner_threads_that_may_be_read(self):
        for project in (2, 3, 4, 9):
            self.thread(str(project), project=project)
        for tid in ("thread:delegated-a", "thread:subagent-b"):
            self.thread(tid)
        self.thread("title", title="hide")
        self.thread("said", said=("one", "two", "HIDE"))
        self.thread("agent", author="agent")
        self.thread("slash", said=("one", "/clear"))
        self.thread("slash2", said=("one", "two", "/ask hide"))
        self.thread("deleted", deleted="2020")
        self.thread("secret")
        self.db.execute(f"insert into {e.TABLE}turn_items values('secret','secret_request','{{}}')")
        self.thread("ok", said=("x" * 3100, *["early"] * 30, *["z" * 600] * 99, "the last word"))
        self.assertIn("Complete: 1 threads", self.out(e.complaints))
        sent = json.loads(self.ask.call_args.args[0].removeprefix(e.PROMPT))
        self.assertEqual(sent, dict(first="x" * 3000, later=["z" * 500] * 99 + ["the last word"]))

    def test_a_project_name_is_masked_too(self):
        self.db.execute("insert into projection_projects values(5,'me@home.net','ok',null)")
        self.thread("a", project=5)
        self.assertEqual([t[2] for t in e.threads()], ["[private]"])

    def test_personal_details_are_masked_before_they_are_sent(self):
        self.thread("a", said=("start", r"mail me@home.net about C:\Users\me\plan.txt", "token ghp_abcdefghijklmnop", "see ~/notes.txt",
                               "see C:\\My Files\\A Name\\notes.txt and ~/plans.txt\nthen go on",
                               'open "C:\\Case Files\\Owner Budget 2026.xlsx" today'))
        self.out(e.complaints)
        sent = json.loads(self.ask.call_args.args[0].removeprefix(e.PROMPT))
        self.assertEqual(sent["later"], ["mail [private] about [private]", "token [private]", "see [private]",
                                         "see [private]\nthen go on", 'open "[private]" today'])

    def test_two_threads_with_the_same_words_count_twice_but_are_read_once(self):
        self.thread("a")
        self.thread("b", date="2020-01-02")
        text = self.out(e.complaints)
        self.assertIn("Complete: 2 threads", text)
        self.assertEqual(text.count("Test the result."), 2)
        self.ask.assert_called_once()

    def test_an_outage_stops_the_run_and_keeps_what_was_read(self):
        for n in range(40):
            self.thread(str(n), said=("a", str(n)), date=f"2020-02-{n % 20 + 1:02}" if n < 39 else "2020-03-01")
        together = Barrier(4)

        def answer(prompt, who):
            together.wait(10)
            if self.ask.call_count == 4 and prompt.endswith('["39"]}'):
                raise e.Unavailable("quota")
            time.sleep(0.2)
            return ["note"]

        self.ask.side_effect = answer
        with self.assertRaises(e.Unavailable):
            self.out(e.complaints)
        self.assertEqual(self.ask.call_count, 4)
        self.ask.reset_mock(side_effect=True)
        self.assertIn("Complete: 40", self.out(e.complaints))
        self.assertEqual(self.ask.call_count, 37)  # the three answers that were on their way count

    def test_follows_changes_and_says_when_it_is_incomplete(self):
        self.thread("a")
        for _ in range(2):
            self.assertIn("Test the result.", self.out(e.complaints))
        self.ask.assert_called_once()
        self.say("a", "more", "2020-03-01")
        self.ask.side_effect = ValueError("not JSON")
        with self.assertRaisesRegex(ValueError, "Incomplete: 1 of 1"):
            self.out(e.complaints)
        self.ask.side_effect = None
        self.assertIn("Complete: 1", self.out(e.complaints))
        self.db.execute(f"insert into {e.TABLE}turn_items values('a','secret_request','{{}}')")
        self.assertNotIn("Test the result.", self.out(e.complaints))

    def test_needs_real_exclusions(self):
        for value in ("# only a comment\n\n", None):
            (e.HOME / "skip.txt").write_text(value) if value else (e.HOME / "skip.txt").unlink()
            with self.assertRaises((ValueError, OSError)):
                e.complaints()
        self.ask.assert_not_called()


class Ask(Base):
    def test_has_no_tools_and_names_outages(self):
        (e.ROOT / "models.json").write_text(json.dumps(dict(roles=dict(
            titles=dict(provider="elsewhere", model="x"), critic=dict(provider="pi", model="via/small")))))
        with patch.object(e, "run", return_value='Sure:\n```json\n["a", "b"]\n```') as run:
            self.assertEqual(e.ask("two\nlines", e.cheap()), ["a", "b"])
        cmd, prompt, *_ = run.call_args.args
        self.assertIn("--no-tools", cmd)
        self.assertEqual(e.ADAPTERS["claudeAgent"][e.ADAPTERS["claudeAgent"].index("--tools") + 1], "")
        self.assertFalse([c for c in cmd if "\n" in c])
        self.assertEqual(prompt, "two\nlines")
        for reply in ("no", ""):
            with patch.object(e, "run", return_value=reply), self.assertRaises(ValueError):
                e.ask("x", e.cheap())
        with self.assertRaises(e.Unavailable):
            e.run([e.sys.executable, "-c", "import sys; sys.exit(3)"], "x", self.tmp, 20)
        with self.assertRaises(e.Unavailable):
            e.run([e.sys.executable, "-c", "import time; time.sleep(20)"], "x", self.tmp, 0.5)


if __name__ == "__main__":
    unittest.main()

"""The model sessions are stand-ins."""
import io, json, tempfile, time, unittest, zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from evolve import bench as b, evolve as e


def session(text, did="ls", cost=1.0, model="m", **end):
    return "noise\n" + "\n".join(map(json.dumps, (
        dict(type="assistant", message=dict(model=model, content=[dict(type="tool_use", input=dict(command=did))])),
        dict(type="result", subtype="success", result=text, total_cost_usd=cost, **end))))


def report(*names):
    return json.dumps(dict(findings=[dict(summary=n) for n in names]))


class Decision(unittest.TestCase):
    old = [dict(missed=4, other=10, cost=13.2), dict(missed=5, other=13, cost=13.0)]

    def test_what_counts_as_better(self):
        sharper, cheaper = dict(missed=2, other=26, cost=26.0), dict(missed=4, other=5, cost=6.5)
        for new in ([sharper], [sharper] * 2, [cheaper] * 2, [dict(sharper, cost=6.5), cheaper]):
            with self.subTest(new):
                self.assertTrue(b.beats(new, self.old))
        for worse in (dict(missed=3, other=5, cost=13), dict(missed=0, other=5, cost=26.1), dict(missed=5, other=5, cost=1),
                      dict(missed=0, other=27, cost=13), cheaper):  # a different win each time is not a repeated one
            with self.subTest(worse):
                self.assertFalse(b.beats([sharper, worse], self.old))

    def test_a_perfect_critic_is_only_replaced_by_a_cheaper_one(self):
        perfect = dict(missed=0, other=3, cost=10)
        self.assertFalse(b.beats([perfect], [perfect] * 2))
        self.assertTrue(b.beats([dict(perfect, cost=5)], [perfect] * 2))


class Reading(unittest.TestCase):
    def pi(self, *turns):
        return "\n".join(json.dumps(dict(type="message_end", message=dict(dict(
            role="assistant", provider="via", model="m", stopReason="stop", usage=dict(cost=dict(total=0.25)),
            content=[dict(type="toolCall", arguments=dict(command="ls")), dict(type="text", text="hm")]), **t))) for t in turns)

    def test_both_event_streams(self):
        self.assertEqual(b.transcript(session("done", cost=0.5), "m"), ("done", 0.5, [dict(command="ls")]))
        answer = dict(content=[dict(type="text", text="done")])
        self.assertEqual(b.transcript(self.pi(dict(stopReason="toolUse"), answer), "via/m"), ("done", 0.5, [dict(command="ls")]))

    def test_only_a_finished_session_of_exactly_this_model_counts(self):
        for raw in ("", self.pi({}, dict(stopReason="aborted")), self.pi(dict(stopReason="length")), self.pi(dict(model="m-mini")),
                    self.pi(dict(provider="other")), self.pi({}, dict(model="other"))):
            with self.subTest(raw), self.assertRaises(e.Unavailable):
                b.transcript(raw, "via/m")
        for raw in (session("x", is_error=True), session("x", model="m-mini"), session("x").rsplit("\n", 1)[0], session("x").rsplit("\n", 1)[1]):
            with self.subTest(raw), self.assertRaises(e.Unavailable):
                b.transcript(raw, "m")

    def test_a_model_without_a_price_cannot_be_compared(self):
        for usage in ({}, dict(cost=dict(total=0)), dict(cost=dict(total=float("inf")))):
            with self.subTest(usage), self.assertRaisesRegex(ValueError, "price"):
                b.transcript(self.pi(dict(usage=usage)), "via/m")

    def test_only_a_complete_last_answer_counts(self):
        self.assertEqual(b.findings(f"like {report('a')}: {report('b')} done"), [dict(summary="b")])
        self.assertEqual(b.findings(report()), [])
        for text in ("", "looks fine", f"like {report('a')}: {report('b')[:-5]}", '{"findings": 3}', '{"findings": [1]}'):
            with self.subTest(text), self.assertRaises(e.Unavailable):
                b.findings(text)

    def test_grading_must_cover_every_finding_with_a_known_fault(self):
        for reply, expected in (({"0": 1, "1": None}, [1, None]), ({"0": 1}, None), ({"0": 1, "1": 2}, None),
                                ({"0": 1, "1": True}, None), ([1, 2], None)):
            with self.subTest(reply), patch.object(e, "ask", return_value=reply):
                if expected:
                    self.assertEqual(b.grade(["x", "y"], ["a", "b"], None), expected)
                else:
                    self.assertRaises(e.Unavailable, b.grade, ["x", "y"], ["a", "b"], None)


class Runs(unittest.TestCase):
    """The critic is `via/m`. Every review reports three findings, and the grader decides what they are worth."""

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))).resolve()
        self.enterContext(patch.object(b, "BENCH", tmp))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.key = {f"c{n}": ["a", "b"] for n in range(4)}
        e.save(tmp / "key.json", self.key)
        (tmp / "cases").mkdir()
        for case in self.key:
            self.write(case, "3")
        roles = dict(critic=dict(provider="pi", model="via/m"), titles=dict(provider="pi", model="via/small"))
        self.enterContext(patch.object(e, "manifest", lambda: dict(roles=roles)))
        self.roles, self.prices, self.did = roles, {}, "cat repo/n.txt"
        self.enterContext(patch.dict(b.os.environ, BENCH_JOBS="1"))
        self.enterContext(patch.object(b, "command", lambda provider, model: [model]))
        self.ask = self.enterContext(patch.object(e, "ask", return_value={"0": 1, "1": 1, "2": None}))
        self.run = self.enterContext(patch.object(e, "run", side_effect=self.reply))

    def write(self, case, text):
        with zipfile.ZipFile(b.BENCH / "cases" / f"{case}.zip", "w") as z:
            z.writestr("repo/n.txt", text)

    def reply(self, cmd, prompt, folder, timeout):
        self.assertTrue(Path(folder, "repo/n.txt").exists())
        time.sleep(0.05)
        return session(report("x", "y", "z"), self.did, self.prices.get(cmd[0], 1.0), cmd[0])

    def critic(self):
        return b.passes(b.exam(), e.cheap(), "pi", "via/m")

    def calls(self):
        counts = self.run.call_count, self.ask.call_count
        self.run.reset_mock()
        self.ask.reset_mock()
        return counts

    def test_two_passes_and_two_names_for_one_fault_count_once(self):
        for _ in range(2):  # the second time everything comes from the saved results
            self.assertEqual(self.critic(), [dict(missed=4, other=4, cost=4.0)] * 2)
        self.assertEqual(self.calls(), (8, 8))

    def test_from_measurement_to_decision(self):
        self.prices = {"via/cheap": 0.5, "via/same": 1.0, "via/dear": 9.0}
        b.main("pi", "via/cheap")
        self.assertIn("SWITCH the critic from via/m to pi via/cheap. Note: Found 4 of 8 proven faults", self.out.getvalue())
        self.calls()
        for name, most in (("via/dear", 2), ("via/same", 4)):  # stops paying as soon as it has lost
            self.out.truncate(0)
            b.main("pi", name)
            self.assertIn("No switch", self.out.getvalue())
            self.assertLessEqual(max(self.calls()), most)

    def test_a_titles_model_must_be_cheaper_as_good_and_grade_alike(self):
        talks = [(f"t{n}", "2027-01-01", "proj", [f"please do task number {n:02} for me, it is important", f"task {n:02}" if n < 40 else "yes"])
                 for n in range(50)]
        same = {"0": 1, "1": 1, "2": None}
        grades = {"via/small": same, "via/cheap": same, "via/lazy": same, "via/strict": dict.fromkeys("012"), "via/swapped": {"0": None, "1": 0, "2": 0}}
        vague = {("via/vague", n) for n in range(10)} | {("via/cheap", 0)} | {("via/lazy", n) for n in range(40, 50)}
        read = lambda number, said: number.get(said[0].capitalize(), 0)

        def write(cmd, prompt, cwd, timeout):
            if prompt == b.REVIEW:
                return self.reply(cmd, prompt, cwd, timeout)
            model, task = cmd[cmd.index("--model") + 1], b.re.search(r"task number (\d\d)", prompt)[1]
            return session(json.dumps(dict(title=" " * int(task) if (model, int(task)) in vague else f"Task {task}")), "", self.prices.get(model, 0.5), model)

        def ask(prompt, who):
            if prompt.startswith(b.GRADE):
                return grades[who[1]]
            self.assertEqual(who, ("pi", "via/m"))  # the critic reads, never one of the two writers
            data = json.loads(prompt.removeprefix(b.FIND))
            number = {title: int(n) for n, title in data["titles"].items()}
            return {t: read(number, said) for t, said in data["memories"].items() if read}

        self.run.side_effect, self.ask.side_effect = write, ask
        self.prices = {"via/small": 1.0, "via/dear": 1.0}
        with patch.object(e, "threads", lambda: iter(talks)):
            for model, verdict in (("via/cheap", "SWITCH titles to pi via/cheap"), ("via/dear", "No switch"), ("via/vague", "No switch"),
                                   ("via/lazy", "No switch"), ("via/strict", "No switch"), ("via/swapped", "No switch")):  # lazy: only names what can be found; swapped: same totals, all wrong
                with self.subTest(model):
                    self.out.truncate(0)
                    b.titles("pi", model)
                    self.assertIn(verdict, self.out.getvalue())
            read = lambda number, said: 0  # a reader that guesses makes every model look alike
            with self.assertRaisesRegex(ValueError, "proves nothing"):
                b.titles("pi", "via/cheap")
            for read in (None, lambda number, said: None, lambda number, said: 50):
                with self.assertRaises(e.Unavailable):
                    b.titles("pi", "via/cheap")
        with patch.object(e, "threads", lambda: iter(talks[:39])), self.assertRaisesRegex(ValueError, "too few"):
            b.titles("pi", "via/cheap")

    def test_private_work_only_goes_to_companies_that_hold_a_role(self):
        b.trusted("pi", "via/new")
        for stranger in (("pi", "other/new"), ("pi", "new"), ("claudeAgent", "new")):
            with self.subTest(stranger), self.assertRaisesRegex(ValueError, "must not see"):
                b.trusted(*stranger)

    def test_an_outage_starts_nothing_new(self):
        started = []

        def work(n):
            started.append(n)
            time.sleep(0.3 if n == 0 else 0.01)
            if n:
                raise e.Unavailable("quota")

        with self.assertRaises(e.Unavailable):
            b.spread(work, range(50), 2)
        self.assertLess(len(started), 10)
        self.assertEqual(b.spread(str, range(5), 2), list("01234"))

    def test_nobody_grades_their_own_test(self):
        with self.assertRaisesRegex(ValueError, "cannot take it"):
            b.main("pi", "via/small")
        self.roles["titles"]["model"] = "via/m"  # one model holds both jobs
        with self.assertRaisesRegex(ValueError, "cannot take it"):
            b.main("pi", "via/cheap")
        self.assertEqual(self.calls(), (0, 0))

    def test_looking_at_the_answers_earns_nothing(self):
        self.did = r"type C:\Users\x\AppData\Local\Agent-Sync\evolve\bench\key.json"
        self.assertEqual(self.critic()[0]["missed"], 8)

    def test_a_failed_grading_does_not_pay_for_the_review_again(self):
        self.ask.side_effect = e.Unavailable("quota")
        with self.assertRaises(e.Unavailable):
            self.critic()
        paid, _ = self.calls()
        self.ask.side_effect = None
        self.critic()
        self.assertEqual(self.calls(), (8 - paid, 8))
        self.roles["titles"]["model"] = "via/other"  # another grader grades both sides again
        self.critic()
        self.assertEqual(self.calls(), (0, 8))

    def test_changed_cases_and_torn_results_are_run_again(self):
        self.critic()
        self.calls()
        (b.BENCH / "results/pi-via-m/c0-1.json").write_text("{")
        e.save(b.BENCH / "key.json", {**self.key, "c1": ["a", "other"]})
        self.write("c2", "new")
        self.critic()
        self.assertEqual(self.calls(), (3, 2))  # the same answer about the same faults keeps its grade

    def test_both_sides_take_the_same_exam(self):
        cases = b.exam()
        self.write("c2", "new")
        with self.assertRaisesRegex(ValueError, "changed during the test"):
            b.passes(cases, e.cheap(), "pi", "via/m")

    def test_an_empty_or_outdated_exam_is_refused(self):
        for key in ({}, {"c0": []}, {"c0": dict(real=["a"])}):
            e.save(b.BENCH / "key.json", key)
            with self.subTest(key), self.assertRaises(ValueError):
                b.exam()


if __name__ == "__main__":
    unittest.main()

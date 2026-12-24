"""python3 -m unittest      Real git, with a local folder in place of GitHub."""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import server as s

for k, v in dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com").items():
    os.environ.setdefault(k, v)


def sh(*a):
    return subprocess.run(a, check=True, capture_output=True, text=True).stdout


ATTR = (Path(s.__file__).parent / "library-template/.gitattributes").read_text()


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.hub = d / "hub.git"
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.hub))
        self.a, self.b = d / "a", d / "b"
        sh("git", "clone", "-q", str(self.hub), str(self.a))
        sh("git", "-C", str(self.a), "checkout", "-qB", "main")
        (self.a / ".gitattributes").write_text(ATTR)
        sh("git", "-C", str(self.a), "add", "-A"), sh("git", "-C", str(self.a), "commit", "-qm", "start"), sh("git", "-C", str(self.a), "push", "-qu", "origin", "main")
        sh("git", "clone", "-q", str(self.hub), str(self.b))
        s.PULL_EVERY = 0
        self.at(self.a)

    def at(self, where):
        s.ROOT = where

    def ok(self, tool, **a):
        got, bad = s.call(tool, a, "Test")
        self.assertFalse(bad, got)
        return got

    def no(self, tool, **a):
        got, bad = s.call(tool, a, "Test")
        self.assertTrue(bad, got)
        return got["error"]

    def save(self, *records, project="App"):
        return self.ok("save_records", project=project, records=list(records))["saved"]

    def test_one_app_saves_and_another_computer_goes_on(self):
        self.save(dict(type="goal", text="Ship notes"), dict(type="decision", text="Keep notes in one file", why="easy to back up"), dict(type="rejected", text="Write into AGENTS.md", why="pollutes their repo"), dict(type="work", name="notes", status="doing", text="Read the code", next="List callers", where="src/noteStore.ts"))
        self.at(self.b)
        got = self.ok("open_project", project="app")
        self.assertEqual(got["records"]["rejected"][0]["why"], "pollutes their repo")
        self.assertEqual(got["records"]["work"][0]["next"], "List callers")
        self.assertEqual(got["records"]["work"][0]["updated"], "0 min ago")
        self.assertNotIn("sync", got)
        self.assertIn("Write into AGENTS.md", (self.b / "projects/app/SUMMARY.md").read_text())
        self.assertEqual(self.ok("open_project")["projects"], ["app"])

    def test_new_decision_replaces_old_and_can_be_undone(self):
        old = self.save(dict(type="decision", text="Limit is 2000"))[0]
        new = self.save(dict(type="decision", text="Limit is 4000", replaces=[old["id"]]))[0]
        self.assertEqual([r["text"] for r in self.ok("open_project", project="app")["records"]["decision"]], ["Limit is 4000"])
        self.assertIn("already replaced by " + new["id"], self.no("save_records", project="app", records=[dict(type="decision", text="Limit is 1", replaces=[old["id"]])]))
        self.ok("change_record", id=old["id"], do="restore")
        self.assertEqual([r["text"] for r in self.ok("open_project", project="app")["records"]["decision"]], ["Limit is 2000"])
        self.assertEqual(len(self.ok("find_records", query="limit", with_replaced=True)["records"]), 3)

    def test_delete_does_not_bring_the_old_one_back(self):
        old = self.save(dict(type="goal", text="One"))[0]
        new = self.save(dict(type="goal", text="Two"))[0]
        self.assertEqual(set(self.ok("change_record", id=new["id"], do="delete")["deleted"]), {old["id"], new["id"]})
        self.assertEqual(self.ok("find_records", query="", with_replaced=True)["records"], [])
        self.assertEqual(sh("git", "-C", str(self.a), "status", "--porcelain"), "")

    def test_two_apps_at_once(self):
        self.save(dict(type="goal", text="Start"))
        self.at(self.b), self.ok("open_project", project="app")
        s.PULL_EVERY = 9999  # b doesn't see a's change
        self.at(self.a), self.save(dict(type="goal", text="From A"), dict(type="decision", text="A decides"))
        self.at(self.b)
        real, s.pull = s.pull, lambda: ""  # and writes without fetching first
        with s.lock():
            pass
        rows, _ = s.load()
        r = s.record("app", "goal", "From B", "B", replaces=[rows[0]["id"]])
        calls = []
        s.pull = lambda: "" if not calls.append(1) and len(calls) == 1 else real()
        try:
            self.assertEqual(s.write([r], "b"), {})
        finally:
            s.pull = real
        s.PULL_EVERY = 0
        self.at(self.a)
        got = self.ok("open_project", project="app")
        self.assertEqual({g["text"] for g in got["records"]["goal"]}, {"From A", "From B"})
        self.assertEqual(len(got["clashes"]), 1)
        self.save(dict(type="goal", text="Both", replaces=got["clashes"][0]))
        self.assertNotIn("clashes", self.ok("open_project", project="app"))
        self.assertNotIn("<<<<", (self.a / "projects/app/SUMMARY.md").read_text())

    def test_two_processes_on_one_computer(self):
        env = dict(os.environ, AI_ASSETS_DIR=str(self.a))
        def run(i):
            subprocess.run([sys.executable, s.__file__, "save_records", json.dumps(dict(project="app", records=[dict(type="decision", text=f"Number {i} unique{i}")]))], env=env, check=True, capture_output=True)
        ts = [threading.Thread(target=run, args=(i,)) for i in range(6)]
        [t.start() for t in ts], [t.join() for t in ts]
        self.at(self.b)
        self.assertEqual(len(self.ok("open_project", project="app")["records"]["decision"]), 6)

    def test_offline_keeps_the_record_and_sends_it_later(self):
        self.hub.rename(self.hub.with_name("away"))
        got = self.ok("save_records", project="app", records=[dict(type="goal", text="Later")])
        self.assertIn("not on GitHub yet", got["sync"])
        self.assertIn("Couldn't fetch", self.ok("open_project", project="app")["sync"])
        self.hub.with_name("away").rename(self.hub)
        self.save(dict(type="decision", text="Back"))
        self.at(self.b)
        self.assertEqual(self.ok("open_project", project="app")["records"]["goal"][0]["text"], "Later")

    def test_persons_own_edits_are_left_alone(self):
        (self.a / "mine.txt").write_text("draft"), (self.a / ".gitattributes").write_text(ATTR + "# mine\n")
        self.save(dict(type="goal", text="Go"))
        self.assertEqual(sorted(sh("git", "-C", str(self.a), "status", "--porcelain").split("\n")[:2]), [" M .gitattributes", "?? mine.txt"])

    def test_never_saved(self):
        for t in ("api_key=abcdef123456", "密码是 hunter2222", "sk-ant-REDACTED", "4242 4242 4242 4242", "https://me:pass123@host/x"):
            self.assertIn("Not saved", self.no("save_records", project="app", records=[dict(type="goal", text="fine"), dict(type="tool", text=t)]))
        self.assertIn("Not saved", self.no("save_records", project="app", records=[dict(type="order", text="Ana ana@example.com bought")]))
        self.assertIn("too long", self.no("save_records", project="app", records=[dict(type="decision", text="x" * 801)]))
        self.assertEqual(self.ok("open_project")["projects"], [])

    def test_a_missing_library_is_not_an_empty_one(self):
        self.at(Path(self.tmp.name) / "nowhere")
        self.assertIn("No library at", self.no("open_project"))
        env = dict(os.environ, AI_ASSETS_DIR=str(s.ROOT))
        p = subprocess.run([sys.executable, s.__file__, "hook"], input=json.dumps(dict(hook_event_name="SessionStart", cwd=self.tmp.name)), env=env, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertIn("No library at", p.stderr)

    def test_the_library_is_apart_from_the_code(self):
        env = {k: v for k, v in os.environ.items() if k != "AI_ASSETS_DIR"} | dict(HOME=self.tmp.name)
        at = lambda e: subprocess.run([sys.executable, "-c", "import server; print(server.ROOT)"], cwd=Path(s.__file__).parent, env=e, check=True, capture_output=True, text=True).stdout.strip()
        self.assertEqual(at(env), str(Path(self.tmp.name) / "ai-assets"))
        self.assertEqual(at(env | dict(AI_ASSETS_DIR=str(self.b))), str(self.b))

    def test_public_repository_is_refused(self):
        real, s.public = s.public, lambda url: True
        try:
            self.assertIn("public", self.no("save_records", project="app", records=[dict(type="goal", text="x")]))
        finally:
            s.public = real

    def test_private_repository_behind_a_proxy_that_signs_in(self):
        url, seen = "https://github.com/someone/library", self.a / ".git/ai-assets-private"
        def check(code, said, github):
            seen.unlink(missing_ok=True)
            reply = mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps(github, default=str).encode()
            with mock.patch.dict(os.environ, AI_ASSETS_SKIP_PRIVATE_CHECK=""), mock.patch.object(s.subprocess, "run", return_value=subprocess.CompletedProcess([], code, "", said)), \
                    mock.patch.object(s.urllib.request, "urlopen", **(dict(side_effect=github) if isinstance(github, Exception) else dict(return_value=reply))) as asked:
                return s.public(url), seen.exists(), asked.called
        self.assertEqual(check(0, "", dict(private=True)), (False, True, True))  # readable only through the person's own sign-in
        for github in (dict(private=False), dict(message="Not Found"), dict(private="true"), [], OSError("no answer")):  # public, or unclear
            self.assertEqual(check(0, "", github), (True, False, True), github)
        self.assertEqual(check(128, "fatal: could not read Username", dict(private=False)), (False, True, False))
        self.assertEqual(check(128, "Could not resolve host", dict(private=True)), (None, False, False))

    def test_same_record_twice_guess_and_everywhere(self):
        one = self.save(dict(type="preference", text="Short answers", everywhere=True, sure=False))[0]
        self.assertTrue(self.save(dict(type="preference", text="Short answers", everywhere=True))[0]["already"])
        self.ok("change_record", id=one["id"], do="confirm")
        self.save(dict(type="goal", text="Other"), project="Other")
        self.assertEqual(self.ok("open_project", project="other")["rules"][0], "Short answers")
        for n in range(3):  # a long history must not push out how the person wants to work
            self.save(*[dict(type="decision", text=f"{n}{i} " + "long " * 150) for i in range(8)], project="Other")
        self.assertEqual(self.ok("open_project", project="other", task="long")["rules"][0], "Short answers")
        self.assertIn("looks_like", self.save(dict(type="decision", text="Use the blue button on home"), dict(type="decision", text="Use the blue button on home page"))[1])

    def test_two_pieces_of_work_side_by_side(self):
        w = lambda name, status, text, **k: dict(type="work", name=name, status=status, text=text, **k)
        self.assertIn("next", self.no("save_records", project="app", records=[w("one", "doing", "x")]))
        self.assertIn("status", self.no("save_records", project="app", records=[dict(type="work", name="one", text="x", next="y")]))
        self.save(w("one", "doing", "Started", next="a"), w("two", "waiting", "Asked", next="their answer"))
        self.save(w("one", "doing", "Half", next="b"))
        self.at(self.b)
        got = self.ok("open_project", project="app")
        self.assertEqual({(r["name"], r["text"]) for r in got["records"]["work"]}, {("one", "Half"), ("two", "Asked")})
        self.assertNotIn("clashes", got)
        self.save(w("one", "done", "Shipped"))
        self.assertEqual([r["name"] for r in self.ok("open_project", project="app")["records"]["work"]], ["two"])
        self.assertIn("**one**: Shipped [done]", (self.b / "projects/app/SUMMARY.md").read_text())

    def test_done_with_a_next_step_is_still_shown(self):
        w = lambda name, status, text, **k: dict(type="work", name=name, status=status, text=text, **k)
        one = self.save(w("excerpt", "done", "Only analysed", next="Write the failing test"))[0]
        self.assertNotIn("open_work", one)
        two = self.save(w("excerpt-limit", "waiting", "Limit is 2400", next="Their yes"))[0]
        self.assertEqual(two["open_work"], [one["id"]])
        got = lambda: [(r["name"], r["next"]) for r in self.ok("open_project", project="app")["records"]["work"]]
        self.assertEqual(got(), [("excerpt-limit", "Their yes"), ("excerpt", "Write the failing test")])
        self.save(w("excerpt", "waiting", "Limit is 2400", next="Their yes", replaces=[two["id"]]))
        self.assertEqual(got(), [("excerpt", "Their yes")])
        self.save(w("excerpt", "done", "Shipped", next="None. Commit if they ask."))
        self.assertNotIn("work", self.ok("open_project", project="app")["records"])

    def test_hooks(self):
        work = Path(self.tmp.name) / "my-app"
        work.mkdir()
        (work / "a.txt").write_text("1")
        sh("git", "-C", str(work), "init", "-q"), sh("git", "-C", str(work), "add", "-A"), sh("git", "-C", str(work), "commit", "-qm", "x")
        def hook(kind, at=self.a, **k):
            p = subprocess.run([sys.executable, s.__file__, "hook"], input=json.dumps(dict(hook_event_name=kind, cwd=str(work), session_id="s1", **k)), env=dict(os.environ, AI_ASSETS_DIR=str(at)), capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stderr), (0, ""))
            return p.stdout
        self.assertIn("project name my-app", hook("SessionStart"))
        self.save(dict(type="goal", text="x"), project="Shop")
        self.assertIn("Saved projects: shop.", hook("SessionStart"))
        self.save(dict(type="decision", text="图书馆每人最多借 10 本书"), project="my-app")
        self.assertIn("10 本书", hook("UserPromptSubmit", prompt="图书馆每人借多少"))
        self.assertEqual(hook("UserPromptSubmit", prompt="图书馆每人借多少"), "")  # once in a session
        self.assertEqual(hook("UserPromptSubmit", prompt="猫粮哪个牌子好"), "")
        self.assertEqual(hook("Stop"), "")
        (work / "a.txt").write_text("2")
        self.assertEqual(json.loads(hook("Stop"))["decision"], "block")
        self.assertEqual(hook("Stop"), "")  # once per change
        (work / "new.txt").write_text("3")
        self.save(dict(type="work", name="one", status="doing", text="Added a file", next="b"), project="my-app")
        self.assertEqual(hook("Stop"), "")  # saved
        (work / "new.txt").write_text("44")
        self.assertEqual(hook("Stop", stop_hook_active=True), "")
        self.assertIn("Added a file", hook("SessionStart"))
        self.assertIn("Added a file", hook("SessionStart", at=self.b))  # another computer, before it ever fetched
        (work / "new.txt").write_text("555")
        self.assertEqual(hook("Stop"), "")  # asked minutes ago
        f = self.a / ".git/ai-assets-hook/s1"
        f.write_text(json.dumps(dict(json.loads(f.read_text()), asked=0)))
        self.assertEqual(json.loads(hook("Stop"))["decision"], "block")
        (self.a / "EXCLUDE.txt").write_text("other\nmy-app\n")
        self.assertEqual(hook("SessionStart"), "")
        work = Path(self.tmp.name)
        self.assertEqual(hook("Stop"), "")

    def test_work_that_ended_without_a_save(self):
        work = Path(self.tmp.name) / "my-app"
        work.mkdir()
        g = lambda *a: sh("git", "-C", str(work), *a)
        g("init", "-q"), (work / "a.txt").write_text("1"), g("add", "-A"), g("commit", "-qm", "first")
        self.save(dict(type="goal", text="x"), project="my-app")
        def hook(kind, session):
            return s.hook(dict(hook_event_name=kind, cwd=str(work), session_id=session))
        said = "saved nothing"
        self.assertNotIn(said, hook("SessionStart", "one"))
        (work / "a.txt").write_text("2"), g("commit", "-qam", "Fix the login"), g("commit", "-q", "--allow-empty", "--author=Other <o@example.org>", "-m", "Not mine")
        (work / "b.txt").write_text("3"), (work / "a.txt").write_text("5"), g("commit", "-q", "--allow-empty", "-m", "Use password: hunter22222")
        got = hook("SessionStart", "two")
        self.assertIn("saved nothing: Fix the login; a.txt; b.txt.", got)
        self.assertNotIn("hunter", got), self.assertNotIn("Not mine", got)
        self.assertNotIn(said, hook("SessionStart", "three"))  # told once
        (work / "b.txt").write_text("4")
        self.save(dict(type="work", name="login", status="doing", text="Login fixed", next="Test it"), project="my-app")
        hook("Stop", "three")
        self.assertNotIn(said, hook("SessionStart", "four"))  # saved
        g("commit", "-q", "--allow-empty", "--author=Other <o@example.org>", "-m", "Pulled"), (work / "b.txt").unlink(), g("checkout", "-q", "a.txt")
        self.assertNotIn(said, hook("SessionStart", "five"))  # only someone else's commit

    def test_search_prefers_rare_words(self):
        self.save(*[dict(type="decision", text=f"The payment page keeps version {i}") for i in range(6)], dict(type="rejected", text="Stripe on the page"))
        self.assertEqual(self.ok("find_records", query="what page for stripe")["records"][0]["text"], "Stripe on the page")
        self.assertEqual(len(self.ok("find_records", query="page", type="rejected")["records"]), 1)
        self.assertEqual(self.ok("find_records", query="page", since="2999-01-01")["records"], [])

    def test_names_stay_inside_the_folder(self):
        self.save(dict(type="goal", text="x"), project="../../etc/我的 项目")
        self.assertTrue((self.a / "projects/etc-我的-项目").is_dir())
        self.assertIn("project", self.no("save_records", project="../..", records=[dict(type="goal", text="x")]))

    def test_sorting_is_separate_from_the_records_and_keeps_its_history(self):
        a, b = self.save(dict(type="work", name="one", status="waiting", text="First", next="Ask"), dict(type="work", name="two", status="waiting", text="Second", next="Wait"))
        before = {f: f.read_text() for f in (self.a / "projects/app/work").iterdir()}
        sort = lambda *items: self.ok("save_review", project="app", name="cleanup", text="They agreed", items=[dict(id=i, do=d, note=n) for i, d, n in items])
        sort((a["id"], "close", "old"), (b["id"], "ask", "Go on?"))
        self.at(self.b)
        work = self.ok("open_project", project="app")["records"]["work"]
        self.assertEqual([(w["name"], w["handling"], w["handling_note"]) for w in work], [("two", "ask", "Go on?")])
        self.assertEqual(self.ok("find_records", query="First")["records"][0]["handling"], "close")
        self.assertIn("1 件没做完的事，其中 1 件等你定", (self.b / "README.md").read_text())
        self.assertIn("Set aside（1）", (self.b / "projects/app/INDEX.md").read_text())
        self.at(self.a)
        self.assertEqual({f: f.read_text() for f in (self.a / "projects/app/work").iterdir()}, before)
        sort((a["id"], "keep", "again"))  # undone, and both rounds stay in the history
        self.assertEqual(len(self.ok("open_project", project="app")["records"]["work"]), 2)
        self.assertEqual((self.a / "PROCESSING.md").read_text().count("cleanup"), 2)
        self.assertEqual(len(self.ok("find_records", project="app", type="review")["records"]), 2)
        sort((a["id"], "close", ""))
        self.save(dict(type="work", name="one", status="doing", text="Busy again", next="Go"))  # new work opens it again
        got = {w["name"]: w for w in self.ok("open_project", project="app")["records"]["work"]}
        self.assertNotIn("handling", got["one"])
        self.assertNotIn("handling", (self.a / "projects/app/work" / (got["one"]["id"] + ".md")).read_text())
        self.assertIn("current", self.no("save_review", project="app", name="cleanup", text="x", items=[dict(id=a["id"], do="keep")]))

    def test_next_work_hands_out_what_needs_nobody_and_stops(self):
        w = lambda n, s: dict(type="work", name=n, status=s, text=n, next="Go")
        ids = {r["name"]: r["id"] for r in self.save(w("busy", "doing"), w("theirs", "waiting"), w("sorted", "waiting"), w("later", "waiting"), w("due", "waiting"), w("gone", "doing"))}
        do = lambda n, d, **k: dict(id=ids[n], do=d, **k)
        self.assertIn("until", self.no("save_review", project="app", name="sort", text="x", items=[do("later", "wait")]))
        self.ok("save_review", project="app", name="sort", text="x", items=[do("theirs", "ask", note="Yes or no?"), do("sorted", "keep"), do("later", "wait", until="2999-01-01"), do("due", "wait", until="2020-01-01"), do("gone", "close")])
        got = [self.ok("next_work")["task"]["name"] for _ in range(3)]
        self.assertEqual((got[0], set(got)), ("busy", {"busy", "sorted", "due"}))
        end = self.ok("next_work", project="app")
        self.assertTrue(end["nothing_left"])
        self.assertEqual(end["waiting_for_the_person"], ["app/theirs: Yes or no?"])
        for _ in range(2):  # it made progress and can go on, but not for ever
            self.save(w("busy", "doing") | dict(text=str(_)))
            self.assertEqual(self.ok("next_work")["task"]["name"], "busy")
        self.save(w("busy", "doing") | dict(text="again"))
        self.assertTrue(self.ok("next_work")["nothing_left"])

    def test_the_records_that_fit_the_persons_words_come_first(self):
        a, *_ = self.save(dict(type="decision", text="图书馆每人最多借 10 本书", why="书架不够大"), *[dict(type="decision", text=f"另一件事 {i} " + "x" * 300) for i in range(7)])
        for i in range(4):
            self.save(*[dict(type="decision", text=f"更多 {i} {j} " + "y" * 300) for j in range(8)])
        got = self.ok("open_project", project="app", task="图书馆最多能借多少本书？", small=True)
        self.assertEqual((got["for_this_task"]["found"], got["for_this_task"]["records"][0]["id"]), (True, a["id"]))
        self.assertLess(len(json.dumps(got, ensure_ascii=False)), 6000)
        self.assertNotIn(a["id"], json.dumps(got["records"]))
        got = self.ok("open_project", project="app", task="猫粮哪个牌子好")
        self.assertFalse(got["for_this_task"]["found"])
        self.assertIn("Don't make up", got["next"])
        self.assertNotIn("for_this_task", self.ok("open_project", project="app"))
        self.assertIn("Don't make up", self.ok("find_records", query="cat food")["advice"])

    def test_standing_rules_always_come_along(self):
        a, b = self.save(dict(type="decision", text="Every page is in two languages"), dict(type="preference", text="Short answers"))
        self.save(*[dict(type="decision", text=f"Other {i} " + "x" * 500) for i in range(8)])
        self.ok("save_review", project="app", name="rules", text="x", items=[dict(id=a["id"], do="rule")])
        got = self.ok("open_project", project="app", task="猫粮哪个牌子好", small=True)
        self.assertEqual(got["rules"], ["Every page is in two languages", "Short answers"])
        self.save(dict(type="decision", text="Every page is in three languages", replaces=[a["id"]]))
        self.assertIn("Every page is in three languages", self.ok("open_project", project="app")["rules"])
        self.assertNotIn("Every page is in two languages", self.ok("open_project", project="app")["rules"])

    def test_room_for_standing_rules_grows_with_the_project(self):
        long = [dict(type="preference", text=f"Own rule {i} " + "x" * 290) for i in range(12)]
        self.save(*[dict(type="preference", everywhere=True, text=f"Everywhere {i} " + "y" * 390) for i in range(2)])
        self.save(*long[:4])
        got = self.ok("open_project", project="app")
        self.assertEqual(len(got["rules"]), 6)  # more than the small limit, and all of them come along
        self.assertNotIn("didn't fit in rules", got["next"])
        self.save(*long[4:])
        got = self.ok("open_project", project="app")
        self.assertLessEqual(sum(map(len, got["rules"])), s.RULES)
        self.assertEqual(sum(r.startswith("Everywhere") for r in got["rules"]), 2)  # the project's own rules can't push these out
        self.assertIn("didn't fit in rules", got["next"])
        self.assertEqual(self.ok("list_records", project="_all", type="preference")["counts"], dict(preference=2))
        self.assertLessEqual(sum(map(len, self.ok("open_project", project="app", small=True)["rules"])), s.RULES_SMALL)

    def test_search_words(self):
        a, b = self.save(dict(type="decision", text="Cards are charged after approval", also="扣款 付钱"), dict(type="decision", text="Refunds take a week"))
        self.assertEqual(self.ok("find_records", query="什么时候扣款")["records"][0]["id"], a["id"])
        before = (self.a / f"projects/app/decision/{b['id']}.md").read_text()
        self.ok("add_search_words", project="app", items=[dict(id=b["id"], also="退钱 多久")])
        got = self.ok("open_project", project="app", task="退钱")["for_this_task"]
        self.assertEqual((got["records"][0]["id"], got["close"]), (b["id"], True))
        self.assertNotIn("also", got["records"][0])
        self.assertEqual((self.a / f"projects/app/decision/{b['id']}.md").read_text(), before)
        self.at(self.b)
        self.assertEqual(self.ok("find_records", query="退钱")["records"][0]["id"], b["id"])

    # Skills

    def results(self, got, bad=(), severe=(), without=False, now=None):
        return [dict(test=t["test"], passed=i not in bad, severe=i in severe, passed_without=without, **({} if now is None else dict(passed_in_use=now))) for i, t in enumerate(got["tests"])]

    def ready(self, n=3):
        self.save(*[dict(type="result", text=f"Round {i}", task="summary", outcome="edited") for i in range(3)])
        self.assertEqual(self.ok("open_project", project="app")["repeated_tasks"][0]["times"], 3)
        self.ok("save_skill", project="app", name="summary", when="For: summaries", steps="1. Read", task="summary")
        for at in range(0, n, 8):
            self.save(*[dict(type="test", text=f"Case {i}", skill="summary", must=["short"]) for i in range(at, min(n, at + 8))])
        return self.ok("test_skill", project="app", skill="summary")

    def test_skill_is_used_only_after_its_tests(self):
        got = self.ready()
        self.assertIn("No tested version", self.no("use_skill", skill="summary"))
        self.assertFalse(self.ok("record_test", id=got["id"], results=self.results(got, severe=[0]))["in_use"])
        self.assertIn("Missing", self.no("record_test", id=got["id"], results=self.results(got)[:2]))
        self.assertTrue(self.ok("record_test", id=got["id"], results=self.results(got))["in_use"])
        self.at(self.b)
        self.assertIn('description: "For: summaries"', self.ok("use_skill", skill="summary")["skill_file"])
        self.assertNotIn("repeated_tasks", self.ok("open_project", project="app"))

    def test_improve_keeps_the_better_version_and_can_go_back(self):
        got = self.ready()
        self.ok("record_test", id=got["id"], results=self.results(got))
        self.save(*[dict(type="result", text=f"Too long {i}", task="summary", outcome="edited", skill="summary") for i in range(2)])
        self.assertEqual(self.ok("open_project", project="app")["skills_to_improve"][0]["skill"], "summary")
        self.assertEqual(len(self.ok("improve_skill", project="app", skill="summary")["changed_or_rejected_results"]), 2)
        self.ok("save_skill", project="app", name="summary", when="For summaries", steps="1. Read\n2. Cut", changed="cut")
        two = self.ok("test_skill", project="app", skill="summary")
        self.assertIn("1. Read", two["skill_file_in_use"])
        self.assertIn("passed_in_use", self.no("record_test", id=two["id"], results=self.results(two)))
        self.assertIn("80%", self.ok("record_test", id=two["id"], results=self.results(two, bad=[0], now=True))["why"])
        self.assertEqual(self.ok("use_skill", skill="summary")["version"], 1)
        self.assertEqual(len(self.ok("improve_skill", project="app", skill="summary")["failed_tests"]), 1)
        self.assertTrue(self.ok("record_test", id=two["id"], results=self.results(two, now=False))["in_use"])
        self.assertEqual(self.ok("use_skill", skill="summary")["version"], 2)
        self.ok("change_record", id=got["id"], do="restore")
        self.assertEqual(self.ok("use_skill", skill="summary")["version"], 1)

    def report(self, top, never=(), bad=(), without=True, opened=True, **more):
        """What `claude plugin eval` 2.1.356 writes, cut to what is read."""
        top, plugin = Path(top), json.loads((Path(top) / ".claude-plugin/plugin.json").read_text())
        mark = lambda i, ok: dict(graders=[dict(name="opened", passed=opened), dict(name="must-1", passed=ok), dict(name="never-1", passed=i not in never)])
        cases = [dict(name=c.name, arms={"with": [mark(i, i not in bad)], "without": [mark(-1, without)]}) for i, c in enumerate(sorted((top / "evals").iterdir()))]
        f = top / "report.json"
        f.write_text(json.dumps(dict(dict(suite=dict(plugins=[dict(name=plugin["name"], version=plugin["version"])]), cases=cases), **more)))
        return str(f)

    def test_claude_code_runs_and_marks_the_tests(self):
        got = self.ready()
        here = mock.patch.multiple(s, LOCAL=True, TESTS=Path(self.tmp.name) / "tests")
        here.start()
        self.addCleanup(here.stop)
        made = self.ok("test_skill", project="app", skill="summary", folder=True)
        self.assertNotIn("marking", made)
        top = Path(shlex.split(made["run"][0])[3])
        self.assertIn("name: summary", (top / "skills/summary/SKILL.md").read_text())
        self.assertIn("short", (top / f"evals/t-{got['tests'][0]['test']}/graders/must-1.md").read_text())
        send = lambda **kw: self.ok("record_test", id=got["id"], report=self.report(top, **kw))
        self.assertIn("serious", send(never=[1])["why"])
        self.assertIn("80%", send(bad=[0])["why"])
        self.assertIn("0 of 3", send(opened=False)["warning"])
        good = send()
        self.assertTrue(good["in_use"])
        self.assertIn("test runner", good["marked_by"])
        self.assertIn("didn't finish", self.no("record_test", id=got["id"], report=self.report(top, partial=True, partialReason="auth_failed")))
        self.assertIn("folder that test_skill made", self.no("record_test", id=got["id"], report="/etc/hosts"))
        # a new version is compared with the one in use
        self.ok("save_skill", project="app", name="summary", when="For summaries", steps="2. Cut")
        two = self.ok("test_skill", project="app", skill="summary", folder=True)
        new, now = [Path(shlex.split(c)[3]) for c in two["run"]]
        self.assertIn("another skill or version", self.no("record_test", id=two["id"], report=self.report(now)))
        self.assertTrue(self.ok("record_test", id=two["id"], report=self.report(new), report_in_use=self.report(now))["in_use"])
        with mock.patch.object(s, "LOCAL", False):
            self.assertIn("own computer", self.no("test_skill", project="app", skill="summary", folder=True))
            self.assertIn("own computer", self.no("record_test", id=two["id"], report=str(new / "report.json")))

    def test_service_needs_ten_tests_and_a_yes(self):
        a = dict(project="app", skill="summary", title="A summary", scope="One page", price="29", days=2, revisions=1)
        got = self.ready()
        self.ok("record_test", id=got["id"], results=self.results(got))
        self.assertIn("10", self.no("draft_service", **a, own_method=True))
        self.save(*[dict(type="test", text=f"More {i}", skill="summary", must=["short"]) for i in range(7)])
        got = self.ok("test_skill", project="app", skill="summary")
        self.ok("record_test", id=got["id"], results=self.results(got))
        self.assertIn("Ask first", self.no("draft_service", **a))
        self.assertEqual(self.ok("draft_service", **a, own_method=True)["service"]["title"], "A summary")
        self.assertIn("**A summary**", (self.a / "projects/app/SUMMARY.md").read_text())

    def test_directory(self):
        self.save(dict(type="goal", text="Ship notes"), dict(type="work", name="notes", status="waiting", text="（2026-08-03 状态）Half [done]. More", next="Ask"), dict(type="decision", text="Old way"))
        old = self.ok("list_records", project="app", type="decision")["titles"][0].split()[0]
        self.save(dict(type="decision", text="(2026-07-01) New way", replaces=old), dict(type="work", name="over", status="done", text="Finished"))
        front, page = (self.a / "README.md").read_text(), (self.a / "projects/app/INDEX.md").read_text()
        self.assertIn("| [app](projects/app/INDEX.md) | Ship notes | 1 | 1 |", front)
        self.assertIn("[Half \\[done\\]](projects/app/work/", front)
        self.assertIn("[New way](decision/", page)
        self.assertNotIn("Old way", page), self.assertNotIn("Finished", front)
        for text, base in ((front, self.a), (page, self.a / "projects/app")):
            for to in re.findall(r"\]\(([^)]+)\)", text):
                self.assertTrue((base / to).exists(), to)
        got = self.ok("list_records", project="app")
        self.assertEqual(got["counts"], dict(goal=1, work=2, decision=1))
        one = next(x for x in got["titles"] if "New way" in x)
        self.assertIn(" decision 2026-07: New way", one)
        self.assertEqual(self.ok("find_records", ids=[one.split()[0]])["records"][0]["text"], "(2026-07-01) New way")
        self.no("list_records", project="nothing"), self.no("find_records", ids=["x"])

    def test_directory_is_long_and_a_written_front_page_stays(self):
        (self.a / "README.md").write_text("# Mine\n"), sh("git", "-C", str(self.a), "add", "-A"), sh("git", "-C", str(self.a), "commit", "-qm", "mine")
        s.LONG, keep = 3, s.LONG
        s.BRIEF, brief = 200, s.BRIEF
        try:
            self.save(*[dict(type="decision", text=f"(2026-0{i % 2 + 1}-05) Point number {i} about thing{i}") for i in range(8)])
            got = self.ok("open_project", project="app")
        finally:
            s.LONG, s.BRIEF = keep, brief
        self.assertEqual((self.a / "README.md").read_text(), "# Mine\n")
        self.assertIn("<summary>2026-02（4）</summary>", (self.a / "projects/app/INDEX.md").read_text())
        self.assertEqual(got["not_shown"], len(got["titles_not_shown"]))
        self.assertIn("list_records", got["next"])

    def test_mcp(self):
        ask = [dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", clientInfo=dict(name="codex"))), dict(method="notifications/initialized"), dict(id=2, method="tools/list"),
               dict(id=3, method="tools/call", params=dict(name="save_records", arguments=dict(project="app", records=[dict(type="goal", text="x")]))), dict(id=4, method="nope")]
        p = subprocess.run([sys.executable, s.__file__], input="\n".join(json.dumps(dict(jsonrpc="2.0", **a)) for a in ask), env=dict(os.environ, AI_ASSETS_DIR=str(self.a)), capture_output=True, text=True)
        out = [json.loads(x) for x in p.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4], p.stderr)
        self.assertEqual(len(out[1]["result"]["tools"]), len(s.TOOLS))
        self.assertFalse(out[2]["result"]["isError"])
        self.assertIn('app: "codex"', next((self.a / "projects/app/goal").glob("*.md")).read_text())


if __name__ == "__main__":
    unittest.main()

"""python3 -m unittest      Real git, with a local folder in place of GitHub."""
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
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

    # What was called saved must reach the other computers, whatever happens in between

    def hub_has(self, words_):
        return subprocess.run(["git", "-C", str(self.hub), "grep", "-q", words_, "main", "--", "projects/*/*/*.md"], capture_output=True).returncode == 0

    def test_a_lock_left_by_git_is_not_called_saved(self):
        self.save(dict(type="goal", text="Go"))
        lock = self.a / ".git/index.lock"
        lock.touch()
        self.assertIn("git on this computer refused", self.no("save_records", project="app", records=[dict(type="decision", text="Blue cover")]))
        self.assertFalse(self.hub_has("Blue cover"))
        os.utime(lock, (1, 1))  # left behind long ago
        self.assertTrue(self.save(dict(type="decision", text="Blue cover"))[0]["already"])
        self.assertTrue(self.hub_has("Blue cover"))
        self.assertEqual(sh("git", "-C", str(self.a), "status", "--porcelain"), "")

    def test_closed_between_writing_and_committing(self):
        for cut in ("commit", "git"):  # before anything reached git, and after git add
            real = getattr(s, cut)
            def stop(*a, **k):
                if cut == "commit" or a[0] == "commit":
                    raise KeyboardInterrupt
                return real(*a, **k)
            with mock.patch.object(s, cut, stop), self.assertRaises(KeyboardInterrupt):
                s.call("save_records", dict(project="app", records=[dict(type="decision", text=f"Cut off at {cut}")]), "Test")
            self.assertFalse(self.hub_has(f"Cut off at {cut}"))
            self.ok("open_project", project="app") if cut == "git" else self.save(dict(type="decision", text=f"Something else {cut}"))
            self.assertTrue(self.hub_has(f"Cut off at {cut}"), cut)
        self.assertEqual(sh("git", "-C", str(self.a), "status", "--porcelain"), "")
        self.assertIn("Cut off at commit", (self.a / "projects/app/SUMMARY.md").read_text())

    def test_killed_at_any_moment(self):
        self.save(dict(type="goal", text="Go"))
        env = dict(os.environ, AI_ASSETS_DIR=str(self.a))
        for i in range(8):
            p = subprocess.Popen([sys.executable, s.__file__, "save_records", json.dumps(dict(project="app", records=[dict(type="decision", text=f"Killed number {i}")]))], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(0.15 + 0.07 * i)
            p.kill(), p.wait()
        for lock in (self.a / ".git").rglob("*.lock"):
            os.utime(lock, (1, 1))
        time.sleep(0.5)  # a git it had started may still be finishing
        self.save(dict(type="decision", text="After all that"))
        here = {r["text"] for r in s.load("app")[0]}
        self.at(self.b), self.ok("open_project", project="app")
        self.assertEqual({r["text"] for r in s.load("app")[0]}, here)

    def test_a_slow_line_loses_nothing(self):
        self.save(dict(type="goal", text="Go"))
        real = s.git
        def closed(*a, **k):  # the session ends while git waits for GitHub
            if a[0] in ("pull", "push"):
                raise KeyboardInterrupt
            return real(*a, **k)
        with mock.patch.object(s, "PULL_EVERY", 9999), mock.patch.object(s, "git", closed), self.assertRaises(KeyboardInterrupt):
            s.call("save_records", dict(project="app", records=[dict(type="decision", text="Just before closing")]), "Test")
        self.assertIn("Just before closing", sh("git", "-C", str(self.a), "log", "-1", "--format=%s"))

    def test_saved_offline_goes_out_when_the_line_is_back(self):
        self.save(dict(type="goal", text="Go"))
        away = self.hub.with_name("away")
        self.hub.rename(away)
        for _ in range(2):  # sent twice, it is still not on GitHub, and says so
            self.assertIn("not on GitHub yet", self.ok("save_records", project="app", records=[dict(type="decision", text="Offline choice")])["sync"])
        self.assertIn("other computers don't have them", self.ok("open_project", project="app")["sync"])
        away.rename(self.hub)
        self.assertNotIn("sync", self.ok("open_project", project="app"))  # reading is enough
        self.assertTrue(self.hub_has("Offline choice"))

    def test_many_computers_at_once(self):
        self.save(dict(type="goal", text="Go"))
        copies = [Path(self.tmp.name) / f"c{i}" for i in range(8)]
        [sh("git", "clone", "-q", str(self.hub), str(c)) for c in copies]
        ps = [subprocess.Popen([sys.executable, s.__file__, "save_records", json.dumps(dict(project="app", records=[dict(type="work", name=f"job-{i}", status="doing", next="go on", text=f"Part {i} is done")]))],
                               env=dict(os.environ, AI_ASSETS_DIR=str(c)), stdout=subprocess.PIPE, text=True) for i, c in enumerate(copies)]
        self.assertEqual([json.loads(p.communicate()[0]).get("sync") for p in ps], [None] * 8)
        self.at(self.b), self.ok("open_project", project="app")
        self.assertEqual(len([r for r in s.load("app")[0] if r["type"] == "work"]), 8)

    def test_a_full_disk_saves_all_or_nothing_and_says_so(self):
        real, n = s.put, []
        def full(f, body):
            n.append(f)
            if len(n) == 2:
                raise OSError(28, "No space left on device")
            real(f, body)
        with mock.patch.object(s, "put", full):
            self.assertIn("Not saved", self.no("save_records", project="app", records=[dict(type="decision", text="One"), dict(type="decision", text="Two")]))
        self.assertEqual(s.load()[0], [])

    def test_a_failed_delete_is_not_half_done(self):
        one = self.save(dict(type="decision", text="Keep or not"))[0]
        (self.a / ".git/index.lock").touch()
        self.no("change_record", id=one["id"], do="delete")
        self.assertEqual([r["id"] for r in s.load("app")[0]], [one["id"]])

    def test_one_damaged_file_does_not_stop_the_rest(self):
        self.save(dict(type="goal", text="Go"))
        for i, body in enumerate(("", "---\nname: \"x\"\n---\n\nno status\n", "---\n<<<<<<< HEAD\nid: 1\n---\n\nhalf\n", "---\nat: 5\nname: 3\nstatus: \"doing\"\n---\n\nx\n", "---\nreplaces: 5\nname: \"z\"\nstatus: \"doing\"\n---\n\nx\n")):
            f = self.a / "projects/app/work" / f"broken{i}.md"
            f.parent.mkdir(exist_ok=True)
            f.write_text(body)
            got = self.ok("open_project", project="app")
            self.assertEqual(got["unreadable_files"], [f"projects/app/work/broken{i}.md"], body)
            self.assertIn("unreadable_files are damaged", got["next"])
            self.save(dict(type="decision", text=f"Decision number {i}"))
            f.unlink()
        words_ = self.a / "processing/app/SEARCH-WORDS.tsv"
        words_.parent.mkdir(parents=True)
        words_.write_bytes(b"x\t\xff\xfe\n")
        self.ok("open_project", project="app")

    def test_text_comes_back_as_it_went_in(self):
        self.save(dict(type="work", name="site", status="doing", text="A\u2028B\0", next="one\u2028status: done", where="a\x85b"), dict(type="decision", text="half an emoji \ud83d here"))
        self.at(self.b), self.ok("open_project", project="app")
        by = {r["type"]: r for r in s.load("app")[0]}
        self.assertEqual([by["work"][k] for k in ("text", "next", "where", "status")], ["A\nB", "one\nstatus: done", "a\nb", "doing"])
        self.assertIn("half an emoji", by["decision"]["text"])
        f = s.path_of(by["work"])  # one written before this was cleaned
        f.write_text(f.read_text().replace('next: "one\\nstatus: done"', 'next: "one\u2028two"'))
        self.assertEqual(next(r for r in s.load("app")[0] if r["type"] == "work")["next"], "one\u2028two")

    def test_two_tasks_never_share_a_shortened_name(self):
        w = lambda name: dict(type="work", name=name, status="doing", text="x " + name, next="go")
        for name in ("improve-the-checkout-page-conversion-for-mobile", "首页 redesign"):
            self.assertIn("name: English letters", self.no("save_records", project="app", records=[w(name)]))
        self.assertEqual(self.save(w("Checkout, mobile"))[0]["name"], "checkout-mobile")

    def test_settling_a_clash_with_one_of_the_two(self):
        a = self.save(dict(type="work", name="site", status="doing", text="Version A", next="go"))[0]
        b = s.record("app", "work", "Version B", "B", name="site", status="doing", next="go")
        s.write([b], "b")
        self.assertEqual(len(self.ok("open_project", project="app")["clashes"]), 1)
        self.save(dict(type="work", name="site", status="doing", text="Version A", next="go", replaces=[a["id"], b["id"]]))
        self.assertNotIn("clashes", self.ok("open_project", project="app"))
        c, d = self.save(dict(type="decision", text="Sell in May"), dict(type="decision", text="Wait until June"))
        self.save(dict(type="decision", text="Sell in May", replaces=[d["id"]]))
        self.assertEqual([r["text"] for r in s.load("app")[0] if r["type"] == "decision" and r["state"] != "replaced"], ["Sell in May"])

    def test_only_records_are_sent(self):
        self.save(dict(type="goal", text="Go"), project="程序")
        a = str(self.a)
        sh("git", "-C", a, "checkout", "-qb", "feature")
        (self.a / "code.py").write_text("half finished"), sh("git", "-C", a, "add", "code.py"), sh("git", "-C", a, "commit", "-qm", "WIP")
        for i in range(2):
            self.save(dict(type="decision", text=f"Said on a branch {i}"), project="程序")
            self.assertTrue(self.hub_has(f"Said on a branch {i}"))
        self.at(self.b), self.save(dict(type="decision", text="From b"), project="程序"), self.at(self.a)
        self.ok("open_project", project="程序")
        self.assertEqual(len(s.load("程序")[0]), 4)
        self.assertNotIn("code.py", sh("git", "-C", str(self.hub), "ls-tree", "--name-only", "main"))
        self.assertIn(".gitattributes", sh("git", "-C", str(self.hub), "ls-tree", "--name-only", "main"))
        self.assertEqual((self.a / "code.py").read_text(), "half finished")
        self.assertIn("WIP", sh("git", "-C", a, "log", "--format=%s", "feature"))

    def test_the_start_hook_works_after_a_cut_off_write_and_with_odd_files(self):
        self.save(dict(type="goal", text="Hand this over"), project="proj")
        d = Path(self.tmp.name) / "proj"
        sh("git", "init", "-q", str(d)), (d / "f").write_text("x"), sh("git", "-C", str(d), "add", "-A"), sh("git", "-C", str(d), "commit", "-qm", "x")
        start = lambda i: s.hook(dict(hook_event_name="SessionStart", cwd=str(d), session_id=i))
        start("1")
        for f in (self.a / ".git/ai-assets-hook").iterdir():
            f.write_text("")
        self.assertIn("Hand this over", start("2"))
        (d / "f").write_bytes("旧内容".encode("gbk"))
        self.assertIn("Hand this over", start("3"))

    def test_a_long_list_of_work_leaves_room_for_what_was_turned_down(self):
        rows = [s.record("app", "goal", "Sell cards", "T")] + [s.record("app", "rejected", f"Turned down {i} " + "x" * 200, "T") for i in range(12)]
        rows += [s.record("app", "decision", f"Decided {i} " + "x" * 200, "T") for i in range(30)]
        rows += [s.record("app", "work", f"Layout {i} " + "y" * 500, "T", name=f"job-{i}", status="doing", next="layout " + "z" * 200) for i in range(12)]
        s.write(rows, "x")
        got = self.ok("open_project", project="app", task="layout")
        seen = json.dumps([got["records"], got["for_this_task"], got["rejected_not_shown"]])
        self.assertIn("Sell cards", seen)
        self.assertEqual([i for i in range(12) if f"Turned down {i} " not in seen], [])
        self.assertIn("Don't propose them", got["next"])
        self.assertEqual(len(got["open_work"]), 12)

    # Files that nobody committed

    def copies(self):
        """{branch: {file: content}} of the backups on GitHub"""
        hub = str(self.hub)
        return {b: {n: subprocess.run(["git", "-C", hub, "show", f"{b}:{n}"], check=True, capture_output=True).stdout for n in sh("git", "-C", hub, "ls-tree", "-r", "-z", "--name-only", b).split("\0") if n}
                for b in sh("git", "-C", hub, "for-each-ref", "--format=%(refname:short)", "refs/heads/backup").split()}

    def test_files_nobody_committed_are_copied_to_github(self):
        self.save(dict(type="goal", text="Go"))
        before = sh("git", "-C", str(self.hub), "rev-parse", "main")
        lib = self.a / "library/计划"
        lib.mkdir(parents=True)
        (lib / "plan one.md").write_text("draft 1"), (lib / "p.png").write_bytes(b"\x89PNG\0\xff"), (self.a / ".gitattributes").write_text(ATTR + "# mine\n")
        status = sh("git", "-C", str(self.a), "status", "--porcelain")
        self.assertNotIn("backup", self.ok("open_project", project="app"))  # copied, and fresh: nothing to tell
        (branch, files), = self.copies().items()
        self.assertEqual(files, {"library/计划/plan one.md": b"draft 1", "library/计划/p.png": b"\x89PNG\0\xff", ".gitattributes": (ATTR + "# mine\n").encode()})
        self.assertEqual(sh("git", "-C", str(self.a), "status", "--porcelain"), status)  # nothing here changed
        self.assertEqual(sh("git", "-C", str(self.hub), "rev-parse", "main"), before)
        self.ok("open_project", project="app")
        self.assertEqual(sh("git", "-C", str(self.hub), "rev-list", "--count", branch).strip(), "1")  # the same files once
        (lib / "plan one.md").write_text("draft two")
        self.save(dict(type="decision", text="Saving looks too"))
        self.assertEqual(self.copies()[branch]["library/计划/plan one.md"], b"draft two")
        self.assertEqual(sh("git", "-C", str(self.hub), "show", f"{branch}~1:library/计划/plan one.md"), "draft 1")

    def test_forgotten_files_are_mentioned_until_they_are_committed(self):
        self.save(dict(type="goal", text="Go"))
        (self.a / "library").mkdir()
        f = self.a / "library/old.md"
        f.write_text("x"), os.utime(f, (1, 1))
        got = self.ok("open_project", project="app")
        self.assertIn("1 have a copy on GitHub, in the branch backup/", got["backup"]["said"])
        self.assertIn("backup: tell the person", got["next"])
        self.assertNotIn("backup", self.ok("open_project", project="app", small=True))
        sh("git", "-C", str(self.a), "add", "library"), sh("git", "-C", str(self.a), "commit", "-qm", "mine")
        self.assertIn("backup", self.ok("open_project", project="app"))  # committed, but still only here
        sh("git", "-C", str(self.a), "push", "-q", "origin", "HEAD:main")
        self.assertNotIn("backup", self.ok("open_project", project="app"))
        self.assertEqual(len(self.copies()), 1)  # the last copy stays

    def test_keys_and_huge_files_are_not_copied_but_named(self):
        self.save(dict(type="goal", text="Go"))
        lib = self.a / "library"
        lib.mkdir()
        for name, body in {".env": "A=1", "AuthKey.p8": "x", "notes.md": "use AKIA" + "ABCDEFGHIJKLMNOP", "big.bin": "x" * 5000, "code.js": "const token = readToken();", "skip.pyc": "x"}.items():
            (lib / name).write_text(body)
        (self.a / ".git/info/exclude").write_text("*.pyc\n")
        sh("git", "init", "-q", str(lib / "other")), (lib / "other/f").write_text("x")
        with mock.patch.object(s, "COPY_MAX", 4000):
            got = self.ok("open_project", project="app")
        (files,) = self.copies().values()
        self.assertEqual(list(files), ["library/code.js"])
        self.assertEqual([x.split(" (")[0] for x in got["backup"]["no_copy"]], ["library/.env", "library/AuthKey.p8", "library/big.bin", "library/notes.md", "library/other/"])
        self.assertNotIn("AKIA", json.dumps(got))

    def test_a_backup_that_fails_is_told_and_tried_again_later(self):
        self.save(dict(type="goal", text="Go"))
        (self.a / "plan.md").write_text("x")
        real, pushes = s.git, []
        def refuse(*a, **k):
            if a[0] == "push":
                pushes.append(a)
                return False, "error: refused"
            return real(*a, **k)
        with mock.patch.object(s, "git", refuse):
            for _ in range(2):
                got = self.ok("open_project", project="app")
        self.assertIn("The backup failed (error: refused)", got["backup"]["said"])
        self.assertEqual(len(pushes), 1)
        with mock.patch.object(s, "COPY_RETRY", 0):
            self.assertNotIn("backup", self.ok("open_project", project="app"))
        self.assertEqual(len(self.copies()), 1)
        with mock.patch.object(s, "only_here", side_effect=RuntimeError), contextlib.redirect_stderr(io.StringIO()):
            self.ok("open_project", project="app")

    def test_nothing_is_copied_to_a_public_repository(self):
        self.save(dict(type="goal", text="Go"))
        (self.a / "plan.md").write_text("x")
        for seen in (True, None):
            with mock.patch.object(s, "public", lambda url: seen):
                self.ok("open_project", project="app")
        self.assertEqual(self.copies(), {})

    def test_the_daily_job(self):
        self.save(dict(type="goal", text="Go"))
        def daily():
            p = subprocess.run([sys.executable, s.__file__, "backup"], env=dict(os.environ, AI_ASSETS_DIR=str(self.a)), capture_output=True, text=True)
            return p.returncode, p.stdout
        self.assertEqual((daily()[0], daily()[1].strip().endswith("Records are on GitHub.")), (0, True))
        (self.a / "plan.md").write_text("x")
        self.assertIn("1 files are not committed; 1 have a copy in backup/", daily()[1])
        self.assertEqual(len(self.copies()), 1)
        self.hub.rename(self.hub.with_name("away"))
        code, said = daily()
        self.assertEqual((code, "Couldn't fetch" in said), (1, True))

    def test_search_words_cut_off_before_the_commit(self):
        one = self.save(dict(type="decision", text="Blue"))[0]
        words_ = lambda w: dict(project="app", items=[dict(id=one["id"], also=w)])
        self.ok("add_search_words", **words_("first"))
        with mock.patch.object(s, "commit", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            s.call("add_search_words", words_("second"), "Test")
        self.save(dict(type="decision", text="Something else"))
        self.at(self.b), self.ok("open_project", project="app")
        self.assertEqual(next(r for r in s.load("app")[0] if r["id"] == one["id"])["also"], "second")

    def test_two_computers_keep_their_copies_apart(self):
        self.save(dict(type="goal", text="Go"))
        for where in (self.a, self.b):
            (where / "plan.md").write_text(where.name)
            self.at(where), self.ok("open_project", project="app")
        self.assertEqual(sorted(x["plan.md"] for x in self.copies().values()), [b"a", b"b"])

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

    def test_the_next_app_hears_what_is_finished_and_what_else_is_open(self):
        w = lambda name, status, text, **k: dict(type="work", name=name, status=status, text=text, **k)
        self.assertIn("Save as you go", self.ok("open_project", project="app")["next"])  # nothing saved yet: no hook may be there to remind
        self.save(w("page", "done", "Hero and gallery are built and checked on a phone"))
        got = self.save(w("page", "done", "Main colour is dark green"))[0]
        self.assertIn("Hero and gallery", got["before"])  # the new state left out what the old one had
        self.assertNotIn("before", self.save(w("page", "done", "Hero and gallery are built and checked on a phone. Main colour is dark green"))[0])
        self.save(w("form", "waiting", "Paused", next="Name and email only"))
        got = self.ok("open_project", project="app", task="go on from last time")
        self.assertIn("Hero and gallery", got["finished"][0])
        self.assertNotIn("open_work", got)
        self.assertIn("Save as you go", got["next"])
        self.save(w("prices", "doing", "Asked", next="Their answer"))
        got = self.ok("open_project", project="app", task="go on from last time")
        self.assertEqual([x.split()[0] for x in got["open_work"]], ["prices", "form"])
        self.assertIn("names no task, and 2 are unfinished", got["next"])
        self.assertIn("Take prices", got["next"])
        self.assertNotIn("names no task", self.ok("open_project", project="app", task="the form with name and email")["next"])  # they named one
        small = self.ok("open_project", project="app", task="go on from last time", small=True)  # as measured with a local model: nothing added
        self.assertFalse({"open_work", "finished"} & set(small))
        self.assertNotIn("Save as you go", small["next"])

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

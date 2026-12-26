"""Local cleanup regression tests. No live API or GitHub writes."""

import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

cleanup = runpy.run_path(str(Path(__file__).with_name("cleanup-merged-branch.py")))["cleanup"]
ORIGIN = "https://github.com/example/repo.git"
REF = "refs/heads/feature/topic"
SHA = "a" * 40
REPO = {"full_name": "example/repo", "default_branch": "main"}


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.pr = {"merged": True, "base": {"ref": "main", "repo": REPO},
                   "head": {"ref": "feature/topic", "sha": SHA, "repo": REPO}}
        self.details = {"protected": False, "commit": {"sha": SHA}}
        self.head_prs = []
        self.base_prs = []
        self.tip = SHA + "\t" + REF
        self.after = ""
        self.origin = ORIGIN
        self.pushes = []
        self.error = None
        self.responses = {}
        self.ancestry = []
        self.failed_pair = None

    def read(self, args, **kwargs):
        if args[1] == "--no-replace-objects":
            self.assertEqual(args[2:4], ("merge-base", "--is-ancestor"))
            self.ancestry.append(args[4:])
            if args[4:] == self.failed_pair:
                raise subprocess.CalledProcessError(128, args)
            return ""
        if args[1] == "remote":
            return self.origin
        if args[1] == "check-ref-format":
            return ""
        if args[1] == "ls-remote":
            return self.after if self.pushes else self.tip
        path = args[-1]
        if self.error and self.error in path:
            raise subprocess.CalledProcessError(1, args)
        if path in self.responses:
            return json.dumps(self.responses[path])
        return json.dumps({
            "repos/example/repo": REPO,
            "repos/example/repo/pulls/42": self.pr,
            "repos/example/repo/branches/feature%2Ftopic": self.details,
            "repos/example/repo/pulls?state=open&head=example%3Afeature%2Ftopic&per_page=1": self.head_prs,
            "repos/example/repo/pulls?state=open&base=feature%2Ftopic&per_page=1": self.base_prs,
        }[path])

    def run_cleanup(self, apply=True, code=0, via=None):
        def push(args):
            self.pushes.append(args)
            return subprocess.CompletedProcess(args, code)
        with patch.object(subprocess, "check_output", self.read), patch.object(subprocess, "run", push):
            return cleanup(42, apply, via_release_pr=via)

    def release_route(self):
        self.pr["base"]["ref"] = "release/v00006"
        self.pr["merge_commit_sha"] = "b" * 40
        self.delivery = {"merged": True, "base": {"repo": REPO, "ref": "main"},
                         "head": {"repo": REPO, "ref": "release/v00006", "sha": "c" * 40},
                         "merge_commit_sha": "d" * 40}
        self.task_history = "repos/example/repo/pulls?state=all&head=example%3Afeature%2Ftopic&per_page=2"
        self.release_history = "repos/example/repo/pulls?state=all&head=example%3Arelease%2Fv00006&per_page=2"
        self.events = "repos/example/repo/issues/42/events?per_page=100"
        self.responses = {
            "repos/example/repo/pulls/51": self.delivery,
            "repos/example/repo/branches/main": {"commit": {"sha": "e" * 40}},
            self.task_history: [{"number": 42}],
            self.release_history: [{"number": 51}],
            self.events: [{"event": "merged"}],
        }

    def test_release_requires_explicit_proof_and_only_targets_task(self):
        self.release_route()
        self.assertIn("Keep", self.run_cleanup())
        preview = self.run_cleanup(False, via=51)
        self.assertIn(f"{REF} at {SHA} via release/v00006 PR #51 to main", preview)
        self.assertEqual(self.ancestry, [(a * 40, b * 40) for a, b in zip("abcd", "bcde")])
        self.assertFalse(self.pushes)
        self.assertIn("Verified absent", self.run_cleanup(via=51))
        self.assertEqual(self.pushes, [["git", "push", f"--force-with-lease={REF}:{SHA}", ORIGIN, ":" + REF]])

    def test_release_rejects_unproven_or_reused_routes(self):
        self.release_route()
        for obj, key, value in [
            (self.pr, "merged", False), (self.pr["head"], "ref", "release/v00005"),
            (self.pr["base"], "ref", "release/v6"), (self.pr["base"], "ref", "main"),
            (self.pr, "merge_commit_sha", None), (self.delivery, "merged", False),
            (self.delivery["base"], "ref", "integration"), (self.delivery["head"], "ref", "release/v00007"),
            (self.delivery["head"], "repo", None), (self.delivery["base"], "repo", {"full_name": "fork/repo"}),
            (self.delivery["head"], "sha", "invalid"), (self.delivery, "merge_commit_sha", None),
            (self.responses, self.task_history, [{"number": 42}, {"number": 53}]),
            (self.responses, self.release_history, [{"number": 52}]),
            (self.responses, self.events, [{"event": "head_ref_restored"}]),
            (self.responses, self.events, [{"event": "head_ref_deleted"}]),
            (self.responses, self.events, [{"event": "commented"}] * 100),
            (self.details, "protected", True), (vars(self), "tip", "changed"),
            (vars(self), "head_prs", [{}]), (vars(self), "base_prs", [{}]),
        ]:
            with self.subTest(key=key, value=value), patch.dict(obj, {key: value}):
                self.assertIn("Keep", self.run_cleanup(via=51))
                self.assertFalse(self.pushes)

    def test_release_missing_history_and_read_failures_never_push(self):
        self.release_route()
        for a, b in zip("abcd", "bcde"):
            self.failed_pair = (a * 40, b * 40)
            self.assertIn("Keep", self.run_cleanup(via=51))
        self.failed_pair = None
        for self.error in ("/pulls/51", "/branches/main", "state=all", "/events"):
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_cleanup(via=51)
        self.assertFalse(self.pushes)

    def test_release_rechecks_after_lease_race(self):
        self.release_route()
        self.after = "new"
        self.assertIn("advanced", self.run_cleanup(via=51, code=1))
        self.assertEqual(self.pushes[0][2], f"--force-with-lease={REF}:{SHA}")

    def test_preview_and_apply(self):
        self.assertIn("Dry run", self.run_cleanup(False))
        self.assertFalse(self.pushes)
        self.assertIn("Verified absent", self.run_cleanup())
        self.assertEqual(self.pushes, [["git", "push", f"--force-with-lease={REF}:{SHA}", ORIGIN, ":" + REF]])

    def test_non_default_merge(self):
        self.pr["base"]["ref"] = "integration"
        self.assertIn("Keep", self.run_cleanup())
        self.assertFalse(self.pushes)

    def test_keep(self):
        for obj, key, value in [
            (self.pr, "merged", False), (self.pr["head"], "repo", None),
            (self.pr["head"], "repo", {"full_name": "fork/repo"}),
            (self.pr["head"], "ref", "main"), (self.pr["head"], "ref", ""),
            (self.pr["base"], "ref", "feature/topic"),
            (self.details, "protected", True), (self.details, "protected", None),
            (self.details["commit"], "sha", "b" * 40),
            (vars(self), "tip", ""), (vars(self), "tip", "new"),
            (vars(self), "head_prs", [{}]), (vars(self), "base_prs", [{}]),
        ]:
            with self.subTest(key=key, value=value), patch.dict(obj, {key: value}):
                self.assertIn("Keep", self.run_cleanup())
                self.assertFalse(self.pushes)

    def test_invalid_input_and_failed_reads(self):
        for path in ("/branches/", "&head=", "&base="):
            self.error = path
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_cleanup()
        self.error = None
        self.pr["head"]["sha"] = None
        with self.assertRaises(ValueError):
            self.run_cleanup()
        self.origin += "\n" + ORIGIN
        with self.assertRaises(ValueError):
            self.run_cleanup()
        self.assertFalse(self.pushes)

    def test_recheck(self):
        self.after = self.tip
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_cleanup(code=1)
        self.pushes.clear()
        self.after = "new"
        self.assertIn("advanced", self.run_cleanup(code=1))
        self.pushes.clear()
        self.after = ""
        self.assertIn("Verified absent", self.run_cleanup(code=1))

    def test_git_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=directory, text=True,
                                               stderr=subprocess.PIPE).strip()
            git("init", "-q")
            for i in range(2):
                git("-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                    "commit", "--allow-empty", "-qm", str(i))
            old = git("rev-parse", "HEAD^")
            new = git("rev-parse", "HEAD")
            git("update-ref", REF, new)
            self.run_cleanup()
            lease = self.pushes[0][2].replace(SHA, old)
            with self.assertRaises(subprocess.CalledProcessError):
                git("push", lease, directory, ":" + REF)
            self.assertEqual(git("rev-parse", REF), new)
            git("update-ref", REF, old)
            git("push", lease, directory, ":" + REF)
            self.assertFalse(git("ls-remote", directory, REF))


if __name__ == "__main__":
    unittest.main()

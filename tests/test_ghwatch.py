import json, os, shutil, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-ghwatch-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import ghwatch, registry

CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"], "node": "testnode",
       "gh_watch": [{"repo": "o/r", "watch": ["commits", "issues"], "to": "ghw"}]}

C1 = {"sha": "a" * 40, "html_url": "u1", "author": {"login": "dev"},
      "commit": {"message": "fix the bug\n\nbody line"}}
C2 = {"sha": "b" * 40, "html_url": "u2", "author": {"login": "dev"},
      "commit": {"message": "second commit"}}


class GhWatch(unittest.TestCase):
    def setUp(self):
        # one state dir per module: clear what earlier tests left behind
        root = os.environ["AC_STATE_DIR"]
        for name in ("ghwatch.json", "processed_ids.txt"):
            p = os.path.join(root, name)
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(os.path.join(root, "sessions"), ignore_errors=True)
        registry.label("ghw", "watch target", wake="inbox")
        self.calls = []
        self.responses = {}
        self._real_fetch = ghwatch.fetch

    def tearDown(self):
        ghwatch.fetch = self._real_fetch

    def _fake_fetch(self, path, etag):
        self.calls.append((path, etag))
        return self.responses.get(path, (404, "[]", None))

    def test_new_events_dispatch_and_etag_saved(self):
        ghwatch.fetch = self._fake_fetch
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1, C2]), "E1")
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (200, "[]", "E2")
        self.assertEqual(ghwatch.poll_once(CFG), 2)
        inbox_dir = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        files = sorted(os.listdir(inbox_dir))
        self.assertEqual(len(files), 2)
        with open(os.path.join(inbox_dir, files[0])) as f:
            text = f.read()
        self.assertIn("fix the bug", text)
        self.assertIn("u1", text)

    def test_304_costs_no_dispatch(self):
        ghwatch.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1]), "E1")
        ghwatch.poll_once(CFG)
        self.responses[path] = (304, "", "E1")
        self.assertEqual(ghwatch.poll_once(CFG), 0)

    def test_seen_ids_dedup_across_passes(self):
        ghwatch.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1, C2]), "E1")
        ghwatch.poll_once(CFG)
        self.responses[path] = (200, json.dumps([C1, C2]), "E2")
        self.assertEqual(ghwatch.poll_once(CFG), 0)
        self.responses[path] = (200, json.dumps([C1, C2, C1]), "E3")
        self.assertEqual(ghwatch.poll_once(CFG), 0)

    def test_session_declared_watch_dispatches_to_owner(self):
        ghwatch.fetch = self._fake_fetch
        cfg = dict(CFG, gh_watch=[])
        registry.label("selfw", "self declarer", wake="inbox",
                       gh_watch=[{"repo": "o/r", "watch": ["commits"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1]), "E1")
        self.assertEqual(ghwatch.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "selfw")
        self.assertEqual(len(os.listdir(inbox)), 1)

    def test_two_targets_same_repo_kind_each_delivered(self):
        ghwatch.fetch = self._fake_fetch
        cfg = dict(CFG, gh_watch=[])
        for k in ("tgt1", "tgt2"):
            registry.label(k, "target", wake="inbox",
                           gh_watch=[{"repo": "o/r", "watch": ["commits"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1]), "E1")
        self.assertEqual(ghwatch.poll_once(cfg), 2)

    def test_pr_items_skipped_under_issues_kind(self):
        ghwatch.fetch = self._fake_fetch
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (
            200, json.dumps([
                {"number": 1, "title": "real issue", "state": "open",
                 "user": {"login": "dev"}, "updated_at": "t", "html_url": "u"},
                {"number": 2, "title": "a pr", "state": "open", "pull_request": {"url": "p"},
                 "user": {"login": "dev"}, "updated_at": "t", "html_url": "u2"},
            ]), "E1")
        self.assertEqual(ghwatch.poll_once(CFG), 1)

    def test_etag_sent_back_on_next_pass(self):
        ghwatch.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1]), "E1")
        ghwatch.poll_once(CFG)
        self.calls.clear()
        self.responses[path] = (304, "", "E1")
        ghwatch.poll_once(CFG)
        self.assertEqual(self.calls[0][1], "E1")


if __name__ == "__main__":
    unittest.main()

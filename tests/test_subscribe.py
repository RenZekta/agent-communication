import json, os, shutil, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-subscribe-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import subscribe, registry

CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"], "node": "testnode",
       "subscriptions": [{"repo": "o/r", "kinds": ["commits", "issues"], "to": "ghw"}]}

C1 = {"sha": "a" * 40, "html_url": "u1", "author": {"login": "dev"},
      "commit": {"message": "fix the bug\n\nbody line"}}
C2 = {"sha": "b" * 40, "html_url": "u2", "author": {"login": "dev"},
      "commit": {"message": "second commit"}}
C3 = {"sha": "c" * 40, "html_url": "u7", "author": {"login": "other"},
      "commit": {"message": "work by someone else"}}


ISSUE_ROCM = {"number": 11, "title": "ROCm crash on idle", "body": "",
              "labels": [], "user": {"login": "dev"}, "updated_at": "t",
              "html_url": "u"}
ISSUE_CUDA = {"number": 12, "title": "Vulkan leak", "body": "",
              "labels": [], "user": {"login": "dev"}, "updated_at": "t",
              "html_url": "u2"}
COMMENT_PLAIN = {"id": 100, "body": "please test", "issue_url": "x/issues/11",
                 "created_at": "t", "user": {"login": "dev"}, "html_url": "u3"}
COMMENT_VULKAN = {"id": 101, "body": "path regressed on idle", "issue_url": "x/issues/12",
                  "created_at": "t", "user": {"login": "dev"}, "html_url": "u4"}


class Subscribe(unittest.TestCase):
    def setUp(self):
        # one state dir per module: clear what earlier tests left behind
        root = os.environ["AC_STATE_DIR"]
        for name in ("subscriptions.json", "processed_ids.txt"):
            p = os.path.join(root, name)
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(os.path.join(root, "sessions"), ignore_errors=True)
        shutil.rmtree(os.path.join(root, "inbox"), ignore_errors=True)
        registry.label("ghw", "watch target", wake="inbox")
        self.calls = []
        self.responses = {}
        self._real_fetch = subscribe.fetch

    def tearDown(self):
        subscribe.fetch = self._real_fetch

    def _fake_fetch(self, path, etag):
        self.calls.append((path, etag))
        return self.responses.get(path, (404, "[]", None))

    def test_new_events_dispatch_and_etag_saved(self):
        subscribe.fetch = self._fake_fetch
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1, C2]), "E1")
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (200, "[]", "E2")
        self.assertEqual(subscribe.poll_once(CFG), 2)
        inbox_dir = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        files = sorted(os.listdir(inbox_dir))
        self.assertEqual(len(files), 2)
        text = ""
        for name in files:
            with open(os.path.join(inbox_dir, name)) as f:
                text += f.read()
        self.assertIn("fix the bug", text)
        self.assertIn("u1", text)

    def test_304_costs_no_dispatch(self):
        subscribe.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1]), "E1")
        subscribe.poll_once(CFG)
        self.responses[path] = (304, "", "E1")
        self.assertEqual(subscribe.poll_once(CFG), 0)

    def test_seen_ids_dedup_across_passes(self):
        subscribe.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1, C2]), "E1")
        subscribe.poll_once(CFG)
        self.responses[path] = (200, json.dumps([C1, C2]), "E2")
        self.assertEqual(subscribe.poll_once(CFG), 0)
        self.responses[path] = (200, json.dumps([C1, C2, C1]), "E3")
        self.assertEqual(subscribe.poll_once(CFG), 0)

    def test_session_declared_watch_dispatches_to_owner(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[])
        registry.label("selfw", "self declarer", wake="inbox",
                       subscriptions=[{"repo": "o/r", "kinds": ["commits"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1]), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "selfw")
        self.assertEqual(len(os.listdir(inbox)), 1)

    def test_two_targets_same_repo_kind_each_delivered(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[])
        for k in ("tgt1", "tgt2"):
            registry.label(k, "target", wake="inbox",
                           subscriptions=[{"repo": "o/r", "kinds": ["commits"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (200, json.dumps([C1]), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 2)

    def test_filter_announces_only_matching_issues(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[{"repo": "o/r", "kinds": ["issues"],
                                   "to": "ghw", "filter": ["rocm"]}])
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (
            200, json.dumps([ISSUE_ROCM, ISSUE_CUDA]), "E1")
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        self.assertEqual(subscribe.poll_once(cfg), 1)
        # the non-matching issue still consumed the watermark
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (
            200, json.dumps([ISSUE_ROCM, ISSUE_CUDA]), "E2")
        self.assertEqual(subscribe.poll_once(cfg), 0)

    def test_comment_matches_via_parent_issue(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[{"repo": "o/r", "kinds": ["comments"],
                                   "to": "ghw", "filter": ["vulkan"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues/comments?sort=created&per_page=30"] = (
            200, json.dumps([COMMENT_PLAIN, COMMENT_VULKAN]), "E1")
        self.responses["repos/o/r/issues/12"] = (200, json.dumps(ISSUE_CUDA), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        with open(os.path.join(inbox, os.listdir(inbox)[0])) as f:
            self.assertIn("path regressed on idle", f.read())

    def test_exact_thread_term_pins_one_issue(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[{"repo": "o/r", "kinds": ["issues"],
                                   "to": "ghw", "filter": ["#11"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        issue_111 = {"number": 111, "title": "#11 regression", "body": "",
                     "labels": [], "user": {"login": "dev"}, "updated_at": "t",
                     "html_url": "u5"}
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (
            200, json.dumps([ISSUE_ROCM, issue_111]), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        with open(os.path.join(inbox, os.listdir(inbox)[0])) as f:
            self.assertIn("#11 ROCm crash on idle", f.read())

    def test_exact_thread_term_pins_comments_via_parent(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[{"repo": "o/r", "kinds": ["comments"],
                                   "to": "ghw", "filter": ["#12"]}])
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues/comments?sort=created&per_page=30"] = (
            200, json.dumps([COMMENT_PLAIN, COMMENT_VULKAN]), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        with open(os.path.join(inbox, os.listdir(inbox)[0])) as f:
            self.assertIn("path regressed on idle", f.read())

    def test_exact_term_on_commits_matches_by_reference(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscriptions=[{"repo": "o/r", "kinds": ["commits"],
                                   "to": "ghw", "filter": ["#11"]}])
        c3 = {"sha": "c" * 40, "html_url": "u6", "author": {"login": "dev"},
              "commit": {"message": "closes #11 for real"}}
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (
            200, json.dumps([c3]), "E1")
        self.assertEqual(subscribe.poll_once(cfg), 1)

    def test_pr_items_skipped_under_issues_kind(self):
        subscribe.fetch = self._fake_fetch
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (304, "", None)
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (
            200, json.dumps([
                {"number": 1, "title": "real issue", "state": "open",
                 "user": {"login": "dev"}, "updated_at": "t", "html_url": "u"},
                {"number": 2, "title": "a pr", "state": "open", "pull_request": {"url": "p"},
                 "user": {"login": "dev"}, "updated_at": "t", "html_url": "u2"},
            ]), "E1")
        self.assertEqual(subscribe.poll_once(CFG), 1)

    def test_etag_sent_back_on_next_pass(self):
        subscribe.fetch = self._fake_fetch
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1]), "E1")
        subscribe.poll_once(CFG)
        self.calls.clear()
        self.responses[path] = (304, "", "E1")
        subscribe.poll_once(CFG)
        self.assertEqual(self.calls[0][1], "E1")

    def test_subscribe_ignore_skips_listed_authors(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscribe_ignore=["dev"])
        path = "repos/o/r/commits?sha=master&per_page=20"
        self.responses[path] = (200, json.dumps([C1, C3]), "E1")
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (304, "", None)
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        text = ""
        for name in os.listdir(inbox):
            with open(os.path.join(inbox, name)) as f:
                text += f.read()
        self.assertIn("by other", text)
        self.assertNotIn("by dev", text)
        # the ignored commit still consumed the watermark
        self.responses[path] = (200, json.dumps([C1, C3]), "E2")
        self.assertEqual(subscribe.poll_once(cfg), 0)

    def test_subscribe_ignore_matches_email_case_insensitively(self):
        subscribe.fetch = self._fake_fetch
        cfg = dict(CFG, subscribe_ignore=["DEV@EXAMPLE.COM"])
        c_git = {"sha": "d" * 40, "html_url": "u8", "author": {"login": "other"},
                 "commit": {"message": "git email matches",
                            "author": {"name": "other", "email": "dev@example.com"}}}
        c_plain = {"sha": "e" * 40, "html_url": "u9", "author": {"login": "other"},
                   "commit": {"message": "no email on record"}}
        self.responses["repos/o/r/commits?sha=master&per_page=20"] = (
            200, json.dumps([c_git, c_plain]), "E1")
        self.responses["repos/o/r/issues?state=all&sort=updated&per_page=20"] = (304, "", None)
        self.assertEqual(subscribe.poll_once(cfg), 1)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "ghw")
        text = ""
        for name in os.listdir(inbox):
            with open(os.path.join(inbox, name)) as f:
                text += f.read()
        self.assertIn("no email on record", text)
        self.assertNotIn("git email matches", text)


if __name__ == "__main__":
    unittest.main()

import json, os, shutil, subprocess, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-logplane-")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import gitcarrier, logcarrier, registry, router, threads, util

REMOTE = os.path.join(_tmp, "logremote.git")
CFG = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
       "log_repo": {"remote": REMOTE, "local": os.path.join(_tmp, "logrepo"),
                    "node": "testnode"}}

class LogPlane(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # the runner shares one process across files: pin our own state at
        # runtime so ledger line counts stay deterministic
        os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
        subprocess.run(["git", "init", "--bare", "-b", "main", REMOTE],
                       check=True, capture_output=True)

    def _mk_event(self, mid_body):
        registry.label("lp", "log plane target")
        threads.bind("LP-1", "lp")
        return router.handle_message({"from_addr": "peer@y.com",
            "subject": "", "body": mid_body, "thread_id": "LP-1"},
            {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"]}, quiet=True)

    def test_redaction_shape(self):
        e = logcarrier.reduce_event({"msg_id": "a" * 12, "action": "dispatch",
            "detail": "bound-thread:dev", "from_addr": "friend@y.com",
            "subject": "".ljust(100, "x"), "thread_id": "12345678-9", "from": "friend@y.com",
            "wake": {"ok": True, "out_tail": "SECRET OUTPUT"}}, "dispatch", CFG)
        self.assertEqual(e["detail"], "bound-thread")
        self.assertEqual(e["from"], "f***@y.com")
        self.assertEqual(e["wake"], "ok")
        self.assertNotIn("out_tail", json.dumps(e))
        self.assertNotIn("SECRET", json.dumps(e))
        self.assertEqual(len(e["subject"]), 60)

    def test_mask_addr(self):
        self.assertEqual(logcarrier.mask_addr("nekit@x.com"), "n***@x.com")
        self.assertEqual(logcarrier.mask_addr("garbage"), "***")
        self.assertEqual(logcarrier.mask_addr("Mailbot <hub@x.com>"), "h***@x.com")

    def test_publish_and_remote_view(self):
        rec = self._mk_event("logplane one")
        self.assertEqual(rec["action"], "dispatch")
        r = logcarrier.publish(CFG, quiet=True)
        self.assertEqual(r["published"], 1)
        evs = logcarrier.remote_events(CFG)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["node"], "testnode")
        self.assertEqual(evs[0]["detail"], "bound-thread")

    def test_republish_is_idempotent(self):
        r = logcarrier.publish(CFG, quiet=True)
        self.assertEqual(r["published"], 0)

    def test_second_node_does_not_conflict(self):
        # simulate a peer's clone pushing its own event file
        clone = os.path.join(_tmp, "peerclone")
        subprocess.run(["git", "clone", REMOTE, clone], check=True, capture_output=True)
        rel = "logs/peernode/eeeeeeeeeeee.json"
        util.write_json(os.path.join(clone, rel), {"kind": "quarantine",
            "msg_id": "e" * 12, "action": "quarantine", "detail": "unknown",
            "from": "p***@z.com", "node": "peer"})
        env = os.environ.copy()
        env.update(gitcarrier.BOT_ENV)
        subprocess.run(["git", "-C", clone, "add", "--", rel], check=True, capture_output=True, env=env)
        subprocess.run(["git", "-C", clone, "commit", "-m", "ac log", "--", rel],
                       check=True, capture_output=True, env=env)
        subprocess.run(["git", "-C", clone, "push", "origin", "HEAD"],
                       check=True, capture_output=True, env=env)
        self._mk_event("logplane two")
        r = logcarrier.publish(CFG, quiet=True)
        self.assertEqual(r["published"], 1)
        nodes = sorted(set(e["node"] for e in logcarrier.remote_events(CFG)))
        self.assertEqual(nodes, ["peernode", "testnode"])

if __name__ == "__main__":
    unittest.main()


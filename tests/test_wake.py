import json, os, shutil, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-waketest-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import registry, router, threads, wake

OUT = os.path.join(_tmp, "wake_out.txt")
H_CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"],
         "wake": {"mode": "headless", "command": ["sh", "-c", "cat > " + OUT]}}
P_CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"]}

def msg(from_addr, subject, body, tid=None):
    return {"from_addr": from_addr, "subject": subject, "body": body, "thread_id": tid}

class Wake(unittest.TestCase):
    def setUp(self):
        registry.label("waker", "wake test target", wake="headless")
        threads.bind("WT-1", "waker")

    def tearDown(self):
        if os.path.exists(OUT):
            os.remove(OUT)

    def test_inbox_mode_delivers_file_without_spawning(self):
        registry.label("inboxed", "inbox target", wake="inbox")
        cfg = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
               "wake": {"mode": "paste"}}
        text = "dispatch text AC_TARGET=inboxed"
        r = wake.maybe_wake("inboxed", text, cfg, {"from": "friend@y.com", "msg_id": "m1"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["delivered"], "inbox")
        with open(r["path"]) as f:
            self.assertEqual(f.read(), text)
        r2 = wake.maybe_wake("inboxed", text, cfg, {"from": "friend@y.com", "msg_id": "m2"})
        self.assertTrue(r2["path"].endswith("m2.md") and r2["path"] != r["path"])

    def test_relay_drops_handoff_for_harness_watcher(self):
        registry.label("relayed", "relay target", wake="relay", notes="dsh:sess-123")
        cfg = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"]}
        r = wake.maybe_wake("relayed", "dispatch body", cfg,
                            {"from": "friend@y.com", "msg_id": "r1"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["delivered"], "relay")
        with open(r["path"]) as f:
            text = f.read()
        self.assertIn("watcher", text)
        self.assertIn("key 'relayed'", text)
        self.assertIn("dispatch body", text)
        self.assertIn("relay" + os.sep, r["path"])
        # any harness prefix is accepted; the matching watcher claims it
        registry.label("relayed-oc", "relay target", wake="relay", notes="oc:ses_9")
        r3 = wake.maybe_wake("relayed-oc", "x", cfg, {"msg_id": "r3"})
        self.assertTrue(r3["ok"], r3)
        # target without <harness>:<id> -> explicit failure, never a silent drop
        registry.label("nohost", "no session id", wake="relay")
        r2 = wake.maybe_wake("nohost", "x", cfg, {"msg_id": "r2"})
        self.assertFalse(r2["ok"])

    def test_headless_wake_runs(self):
        rec = router.handle_message(msg("peer@y.com", "wake test", "turn me on", "WT-1"), H_CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertTrue(rec["wake"]["ok"], rec.get("wake"))
        with open(OUT) as f:
            text = f.read()
        self.assertIn("AC dispatch -> session `waker`", text)
        self.assertIn("turn me on", text)

    def test_self_sent_never_wakes(self):
        rec = router.handle_message(msg("me@agentmail.to", "wake loop test", "from our own inbox", "WT-1"), H_CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertFalse(rec["wake"]["ok"])
        self.assertIn("loop guard", rec["wake"]["skipped"])

    def test_session_override_paste_beats_config_headless(self):
        registry.label("waker2", "paste target", wake="paste")
        threads.bind("WT-3", "waker2")
        rec = router.handle_message(msg("peer@y.com", "paste only", "no subprocess", "WT-3"), H_CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertIsNone(rec.get("wake"))

    def test_config_without_wake_section_is_paste(self):
        registry.label("waker3", "plain target")
        threads.bind("WT-4", "waker3")
        rec = router.handle_message(msg("peer@y.com", "no wake cfg", "still no subprocess", "WT-4"), P_CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertIsNone(rec.get("wake"))

if __name__ == "__main__":
    unittest.main()


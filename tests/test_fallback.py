import json, os, shutil, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-fallback-")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import registry, router, threads, util

CFG = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
       "router_fallback": "router"}

class FallbackRouter(unittest.TestCase):
    def setUp(self):
        # runner shares one process across files: pin our own state at runtime
        os.environ["AC_STATE_DIR"] = tempfile.mkdtemp(prefix="ac-fb-state-")
        registry.label("worker", "wake worker", wake="inbox")

    def _msg(self, mid_body, tid="FB-1"):
        return {"from_addr": "friend@y.com", "subject": mid_body, "body": "body text", "thread_id": tid}

    def test_unrouted_mail_lands_in_router_agent_mailbox(self):
        rec = router.handle_message(self._msg("mentioning acme 1031"), CFG, quiet=True)
        self.assertEqual(rec["action"], "quarantine")
        self.assertTrue(rec.get("fallback"))
        text = open(rec["fallback"]).read()
        self.assertIn("body text", text)
        self.assertIn("worker :: wake worker", text)  # registry digest present
        self.assertIn("ac reclassify", text)           # resolution instructions

    def test_bind_then_reclassify_routes_directly(self):
        rec = router.handle_message(self._msg("hello there"), CFG, quiet=True)
        mid = rec["msg_id"]
        threads.bind("FB-1", "worker")
        rec2 = router.handle_message(self._msg("hello there"), CFG, quiet=True, force=True)
        self.assertEqual(rec2["action"], "dispatch")
        self.assertEqual(rec2["detail"], "bound-thread:worker")
        self.assertEqual(rec2["wake"]["delivered"], "inbox")
        # subsequent traffic on the bound thread needs no reclassify at all
        rec3 = router.handle_message({"from_addr": "friend@y.com", "subject": "follow-up",
                                      "body": "b", "thread_id": "FB-1"}, CFG, quiet=True)
        self.assertEqual(rec3["detail"], "bound-thread:worker")

    def test_no_fallback_config_means_quarantine_only(self):
        rec = router.handle_message(self._msg("lonely"), {"owner_address": "hub@example.com",
            "inboxes": ["hub@example.com"]}, quiet=True)
        self.assertEqual(rec["action"], "quarantine")
        self.assertIsNone(rec.get("fallback"))

    def test_self_sent_never_bothers_the_router_agent(self):
        rec = router.handle_message({"from_addr": "hub@example.com", "subject": "reply",
                                     "body": "b", "thread_id": "FB-2"}, CFG, quiet=True)
        self.assertEqual(rec["action"], "quarantine")
        self.assertIsNone(rec.get("fallback"))

if __name__ == "__main__":
    unittest.main()


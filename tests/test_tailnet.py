import os, shutil, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-tailnet-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import endpoint, registry, threads

CFG = {"owner_address": "hub@x.com", "inboxes": ["hub@x.com"],
       "tailnet": {"peers": {"friend-box": "friend@y.com"}}}

class Tailnet(unittest.TestCase):
    def setUp(self):
        registry.label("tln", "tailnet target")
        threads.bind("T-1", "tln")

    def test_verified_address_wins_over_claim(self):
        registry.label("tln2", "tailnet target 2")
        threads.bind("T-2", "tln2")
        r = endpoint.handle_envelope(
            {"from": "forged@evil.z", "subject": "", "body": "b1", "thread": "T-2"},
            "friend-box", CFG)
        self.assertEqual(r["action"], "dispatch")
        self.assertEqual(r["detail"], "bound-thread:tln2")

    def test_bound_thread_dispatches(self):
        r = endpoint.handle_envelope(
            {"from": "friend@y.com", "subject": "", "body": "b2", "thread": "T-1"},
            "friend-box", CFG)
        self.assertEqual(r["action"], "dispatch")
        self.assertEqual(r["detail"], "bound-thread:tln")

    def test_unknown_peer_is_unverified_edge(self):
        r = endpoint.handle_envelope(
            {"from": "stranger@z.com", "subject": "[r:tln] hi", "body": "b3"},
            "random-node", CFG)
        self.assertEqual(r["action"], "quarantine")

    def test_duplicate_reports_dedupe(self):
        endpoint.handle_envelope(
            {"from": "friend@y.com", "subject": "dup", "body": "b4"},
            "friend-box", CFG)
        r = endpoint.handle_envelope(
            {"from": "friend@y.com", "subject": "dup", "body": "b4"},
            "friend-box", CFG)
        self.assertTrue(r.get("duplicate"))

if __name__ == "__main__":
    unittest.main()


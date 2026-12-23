import json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import addr, registry, router, threads

CFG = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
       "wake": {"mode": "inbox"}}

class Addr(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(addr.parse("ares@box-l"), ("ares", "box-l"))
        self.assertEqual(addr.parse("ares"), ("ares", None))
        self.assertFalse(addr.is_session_addr("friend@y.com"))
        self.assertTrue(addr.is_session_addr("friend@y"))

class Fanout(unittest.TestCase):
    def setUp(self):
        os.environ["AC_STATE_DIR"] = tempfile.mkdtemp(prefix="ac-fan-state-")
        registry.label("w1", "worker one", wake="inbox")
        registry.label("w2", "worker two", wake="inbox")
        registry.label("devs", "dev group", members=["w1", "w2"])

    def tearDown(self):
        shutil.rmtree(os.environ["AC_STATE_DIR"], ignore_errors=True)

    def _msg(self, body="hi", tid="FN-1"):
        return {"from_addr": "friend@y.com", "subject": body, "body": "b",
                "thread_id": tid}

    def test_group_delivers_to_every_member(self):
        threads.bind("FN-1", "devs")
        rec = router.handle_message(self._msg("group ping"), CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox")
        for w in ("w1", "w2"):
            files = os.listdir(os.path.join(inbox, w))
            self.assertEqual(len(files), 1, "%s got %r" % (w, files))
        rows = [json.loads(x) for x in open(os.path.join(os.environ["AC_STATE_DIR"], "dispatch_log.jsonl"))]
        self.assertEqual(sorted(r["key"] for r in rows), ["w1", "w2"])

    def test_repoll_does_not_double_deliver_to_members(self):
        threads.bind("FN-1", "devs")
        router.handle_message(self._msg("group ping"), CFG, quiet=True)
        # same email resurfaces (poller hiccup): force bypasses the whole-message
        # gate, per-member gates must still hold
        router.handle_message(self._msg("group ping"), CFG, quiet=True, force=True)
        rows = [json.loads(x) for x in open(os.path.join(os.environ["AC_STATE_DIR"], "dispatch_log.jsonl"))]
        self.assertEqual(len(rows), 2)

    def test_share_with_cc_mirrors_delivery(self):
        registry.label("w1", "primary", share_with=["w2"])
        threads.bind("FN-CC", "w1")
        router.handle_message(self._msg("cc test", "FN-CC"), CFG, quiet=True)
        inbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox")
        for w in ("w1", "w2"):
            files = os.listdir(os.path.join(inbox, w))
            self.assertEqual(len(files), 1, "%s got %r" % (w, files))
        # mirror is per-recipient deduped too: repoll must not double-CC
        router.handle_message(self._msg("cc test", "FN-CC"), CFG, quiet=True, force=True)
        rows = [json.loads(x) for x in open(os.path.join(os.environ["AC_STATE_DIR"], "dispatch_log.jsonl"))]
        self.assertEqual(len(rows), 2)

    def test_group_cycles_terminate(self):
        registry.label("g1", "cyclic one", members=["g2"])
        registry.label("g2", "cyclic two", members=["g1", "w1"])
        self.assertEqual(router.resolve_targets("g1"), ["w1"])

    def test_remote_member_addresses_pass_through(self):
        registry.label("crew", "mixed crew", members=["w1", "peer-box/ares@peer-l"])
        self.assertEqual(router.resolve_targets("crew"), ["w1", "peer-box/ares@peer-l"])

    def test_participants_tracked_on_bound_thread(self):
        threads.bind("FN-9", "devs")
        router.handle_message(self._msg("hey", "FN-9"), CFG, quiet=True)
        router.handle_message({"from_addr": "other@z.com", "subject": "hey",
                              "body": "b", "thread_id": "FN-9"}, CFG, quiet=True)
        self.assertEqual(threads.participants("FN-9"), ["friend@y.com", "other@z.com"])

if __name__ == "__main__":
    unittest.main()

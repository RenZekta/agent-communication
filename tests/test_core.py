import os, shutil, sys, tempfile, types
_tmp = tempfile.mkdtemp(prefix="ac-test-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest

from ac import cli, envelope, registry, router, threads, trust

CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"]}

def wipe():
    shutil.rmtree(os.environ["AC_STATE_DIR"], ignore_errors=True)

def msg(frm="stranger@y.com", subject="", body="", thread_id=None):
    return {"from_addr": frm, "subject": subject, "body": body, "thread_id": thread_id}

class Core(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_msg_id_content_addressed(self):
        a = envelope.msg_id("Hi", "body text", "A@X.com")
        self.assertEqual(a, envelope.msg_id("hi", "BODY TEXT", "a@x.com"))  # normalized
        self.assertNotEqual(a, envelope.msg_id("hi", "body textx", "a@x.com"))  # words change id; case is normalized for dedup
        self.assertEqual(len(a), 12)

    def test_tags_parse_and_strip(self):
        c = envelope.parse("[r:dev] [h:test] review", "plain")
        self.assertEqual(c["r"], ["dev"]); self.assertEqual(c["h"], ["test"])
        self.assertNotIn("[r:", envelope.dispatch_text({
            "key": "dev", "reason": "bound-thread", "msg_id": "x", "thread_id": "t",
            "from_addr": "f", "subject": "s", "body": "[r:dev] hello"}))

    def test_registry_lifecycle(self):
        registry.label("dev", "build router", watch="invoice.*pdf")
        self.assertEqual(registry.get("dev")["label"], "build router")
        self.assertTrue(registry.find(match="router"))
        self.assertFalse(registry.find(match="nothingxyz"))
        self.assertIsNone(registry.get("../evil"))  # key validation
        old = os.path.join(os.environ["AC_STATE_DIR"], "sessions", "dev.json")
        os.utime(old, (0, 0))
        self.assertIn("dev", registry.prune(days=30))

    def test_thread_binding(self):
        threads.bind("T1", "dev")
        self.assertEqual(threads.lookup("T1"), "dev")
        self.assertIsNone(threads.lookup("T2"))

    def test_forget_clears_address_threads_and_mailbox(self):
        registry.label("forgone", "gone soon", wake="inbox")
        threads.bind("TF-1", "forgone")
        mailbox = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "forgone")
        os.makedirs(mailbox)
        with open(os.path.join(mailbox, "m1.md"), "w") as f:
            f.write("x")
        cli.cmd_forget(types.SimpleNamespace(key="forgone"))
        self.assertIsNone(registry.get("forgone"))
        self.assertIsNone(threads.lookup("TF-1"))
        self.assertFalse(os.path.exists(mailbox))

    def test_trust_matrix(self):
        registry.label("dev", "d")
        registry.label("tester", "t", share_with=["peer@x.com"])
        threads.bind("T1", "dev")
        # bound thread wins over everything
        self.assertEqual(trust.classify(msg(thread_id="T1"), CFG)[0], "dispatch")
        self.assertEqual(trust.classify(msg(thread_id="T1"), CFG)[1], "bound-thread:dev")
        # owner r-claim ok; non-owner r-claim ignored
        self.assertEqual(trust.classify(msg(frm="owner@x.com", subject="[r:dev] hi"), CFG)[1], "owner-key:dev")
        self.assertEqual(trust.classify(msg(subject="[r:dev] hi"), CFG)[0], "quarantine")
        # unknown key from owner still quarantines (no silent drop)
        self.assertEqual(trust.classify(msg(frm="owner@x.com", subject="[r:ghost] hi"), CFG)[0], "quarantine")
        # a self-asserted name in mail is data, not identity; CC flows from routing (share_with), not claims
        self.assertEqual(trust.classify(msg(frm="bob@evil.com", subject="[h:tester] hi"), CFG)[0], "quarantine")
        # watching_for
        registry.label("fin", "finance", watch="invoice\\.pdf;statement")
        self.assertEqual(trust.classify(msg(body="here is invoice.PDF"), CFG)[1], "watch:fin")
        # malformed pattern must not crash routing
        registry.label("bad", "b", watch="[unclosed")
        self.assertEqual(trust.classify(msg(body="anything"), CFG)[0], "quarantine")

    def test_router_single_pass(self):
        registry.label("dev", "d")
        threads.bind("T1", "dev")
        m = msg(subject="ping", body="hello", thread_id="T1")
        rec = router.handle_message(m, CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertIsNone(router.handle_message(m, CFG, quiet=True))  # dedup
        rec = router.handle_message(msg(body="random stuff"), CFG, quiet=True)
        self.assertEqual(rec["action"], "quarantine")

    def test_subsession_registry_fields(self):
        registry.label("lead2", "the lead", wake="inbox")
        registry.label("sub-x1", "worker", owner="lead2", model="caldera", wake="inbox")
        e = registry.get("sub-x1")
        self.assertEqual(e["owner"], "lead2")
        self.assertEqual(e["model"], "caldera")
        self.assertEqual([s["key"] for s in registry.subsessions("lead2")], ["sub-x1"])
        self.assertEqual(registry.subsessions(""), [])
        self.assertEqual(registry.subsessions("nobody"), [])

    def test_subsession_private_to_owner(self):
        registry.label("lead", "the lead", wake="inbox")
        registry.label("sub-abc123", "worker", owner="lead", wake="inbox")
        rec = router.handle_message({"from_addr": "lead@box", "to": "sub-abc123",
                                     "subject": "task", "body": "do it"}, CFG, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertEqual(rec["detail"], "dm:sub-abc123")
        # a stranger's DM to the subsession is dropped, never delivered
        rec = router.handle_message({"from_addr": "stranger@box", "to": "sub-abc123",
                                     "subject": "hi", "body": "let me in"}, CFG, quiet=True)
        self.assertEqual(rec["action"], "quarantine")
        self.assertIn("subsession-private", rec["detail"])

if __name__ == "__main__":
    unittest.main()

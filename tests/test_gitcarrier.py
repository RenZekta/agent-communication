import os, shutil, subprocess, sys, tempfile, unittest

_tmp = tempfile.mkdtemp(prefix="ac-gittest-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import gitcarrier, registry, router, threads

CFG = {"owner_address": "owner@x.com", "inboxes": []}

class GitCarrier(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ac-chan-")
        self.remote = os.path.join(self.root, "chan.git")
        subprocess.check_call(["git", "init", "--bare", "-q", self.remote])
        self.a = gitcarrier.GitChannel(self.remote, os.path.join(self.root, "A"))
        self.b = gitcarrier.GitChannel(self.remote, os.path.join(self.root, "B"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_send_receive(self):
        self.a.send("hello", "body via git", "spaceA@x", thread_id="T1")
        msgs = self.b.new_messages()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["subject"], "hello")
        self.assertEqual(msgs[0]["thread_id"], "T1")

    def test_double_writer_no_conflict(self):
        # A and B write independently; B advances the remote between A's sends,
        # forcing push-rejection + rebase. Disjoint adds => both land.
        self.a.send("m1", "b1", "spaceA@x")
        self.b.send("m2", "b2", "spaceB@x")
        self.a.send("m3", "b3", "spaceA@x")
        got = sorted(m["subject"] for m in self.b.new_messages())
        self.assertEqual(got, ["m1", "m2", "m3"])

    def test_end_to_end_routing(self):
        registry.label("dev", "d")
        threads.bind("T1", "dev")
        self.a.send("ping", "hello", "peer@y.com", thread_id="T1")
        recs = [r for r in (router.handle_message(m, CFG, quiet=True)
                            for m in self.b.new_messages()) if r]
        self.assertEqual(recs[0]["action"], "dispatch")
        self.assertEqual(recs[0]["detail"], "bound-thread:dev")
        # second poll: content-hash dedup => nothing new
        recs = [r for r in (router.handle_message(m, CFG, quiet=True)
                            for m in self.b.new_messages()) if r]
        self.assertEqual(recs, [])

if __name__ == "__main__":
    unittest.main()


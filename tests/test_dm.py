import http.server, json, os, shutil, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import endpoint, peers, registry, router, threads

class _Stub(http.server.BaseHTTPRequestHandler):
    received = []
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        _Stub.received.append(json.loads(self.rfile.read(n) or b"{}"))
        self._send(200, {"ok": True, "action": "dispatch", "detail": "dm:ares"})
    def do_GET(self):
        self._send(200, {"node": "stub-l", "sessions":
                         [{"key": "ares", "label": "inference engine"}]})
    def log_message(self, *a):
        pass

class DM(unittest.TestCase):
    def setUp(self):
        os.environ["AC_STATE_DIR"] = tempfile.mkdtemp(prefix="ac-dm-state-")
        _Stub.received = []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.cfg = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
                    "node": "me",
                    "tailnet": {"peers": {"peer-l": "friend@peer.com",
                    "stub-l": {"address": "friend@y.com",
                                                     "endpoint": "127.0.0.1:%d" % self.port}}},
                    "wake": {"mode": "inbox"}}
        registry.label("worker", "wake worker", wake="inbox")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(os.environ["AC_STATE_DIR"], ignore_errors=True)

    def test_dm_routes_to_named_session_key_at_node_identity(self):
        rec = endpoint.handle_envelope(
            {"from": "dev", "to": "worker", "subject": "allocator race",
             "body": "see repro", "thread": "DM-1"}, "peer-l", self.cfg, "100.0.0.2")
        self.assertEqual(rec["action"], "dispatch")
        self.assertEqual(rec["detail"], "dm:worker")
        d = os.path.join(os.environ["AC_STATE_DIR"], "inbox", "worker")
        self.assertEqual(len(os.listdir(d)), 1)
        with open(os.path.join(d, os.listdir(d)[0])) as f:
            self.assertIn("from: dev@peer-l", f.read())

    def test_unknown_dm_recipient_quarantines(self):
        rec = endpoint.handle_envelope(
            {"from": "dev", "to": "ghost", "subject": "s", "body": "b"},
            "peer-l", self.cfg, "100.0.0.2")
        self.assertEqual(rec["action"], "quarantine")
        self.assertEqual(rec["detail"], "unknown-dm-recipient:ghost")

    def test_unverified_channel_drops_explicit_to(self):
        # node=None (dev) carries no verified peer identity: "to" is not set,
        # so an unverified post cannot DM arbitrary sessions - rules fall through
        rec = endpoint.handle_envelope(
            {"from": "dev", "to": "worker", "subject": "s", "body": "b"},
            None, self.cfg, "127.0.0.1")
        self.assertEqual(rec["action"], "quarantine")
        self.assertEqual(rec["detail"], "no-match")

    def test_send_to_posts_key_thread_identity(self):
        ok, receipt = peers.send_to("ares@stub-l", "dev@me", "hi", "body", self.cfg)
        self.assertTrue(ok, receipt)
        self.assertEqual(receipt["action"], "dispatch")
        self.assertEqual(len(_Stub.received), 1)
        p = _Stub.received[0]
        self.assertEqual((p["to"], p["from"]), ("ares", "dev@me"))

    def test_group_remote_member_goes_over_the_wire(self):
        registry.label("crew", "mixed crew", members=["ares@stub-l"])
        threads.bind("G-1", "crew")
        rec = router.handle_message({"from_addr": "friend@y.com", "subject": "ping",
                                     "body": "original text", "thread_id": "G-1"},
                                    self.cfg, quiet=True)
        self.assertEqual(rec["action"], "dispatch")
        self.assertEqual(len(_Stub.received), 1)
        p = _Stub.received[0]
        self.assertEqual((p["to"], p["from"]), ("ares", "friend@y.com"))
        self.assertIn("original text", p["body"])
        with open(os.path.join(os.environ["AC_STATE_DIR"], "dispatch_log.jsonl")) as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual(rows[0]["key"], "ares@stub-l")
        self.assertTrue(rows[0]["peer"]["ok"])

    def test_roster_reads_published_sessions(self):
        rows, err = peers.roster("stub-l", self.cfg)
        self.assertIsNone(err)
        self.assertEqual(rows[0]["key"], "ares")

if __name__ == "__main__":
    unittest.main()

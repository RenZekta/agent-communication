import http.server, os, shutil, sys, tempfile, threading, unittest

_tmp = tempfile.mkdtemp(prefix="ac-tailnet-")
os.environ["AC_STATE_DIR"] = os.path.join(_tmp, "state")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import endpoint, peers, registry, threads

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

    def test_public_roster_hides_subsessions(self):
        registry.label("roster-pub", "public session")
        registry.label("roster-sub", "private worker", owner="roster-pub")
        keys = [r["key"] for r in endpoint.public_roster()]
        self.assertIn("roster-pub", keys)
        self.assertNotIn("roster-sub", keys)

class SendSecret(unittest.TestCase):
    def setUp(self):
        self.saved_secret = os.environ.pop("AC_TAILNET_SECRET", None)
        seen = self.seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                self.rfile.read(n)
                self.server.seen.append(
                    {k.lower(): v for k, v in self.headers.items()})
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.seen = seen
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.url = self.base + "/ac"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        os.environ.pop("AC_TAILNET_SECRET", None)
        if self.saved_secret is not None:
            os.environ["AC_TAILNET_SECRET"] = self.saved_secret

    def test_send_attaches_cfg_secret(self):
        endpoint.send({"tailnet": {"secret": "s3cret"}}, self.url,
                      "me@x.com", "hi", "b")
        self.assertEqual(self.seen[0].get("x-ac-secret"), "s3cret")

    def test_send_env_secret_wins_over_cfg(self):
        os.environ["AC_TAILNET_SECRET"] = "env-secret"
        endpoint.send({"tailnet": {"secret": "cfg-secret"}}, self.url,
                      "me@x.com", "hi", "b")
        self.assertEqual(self.seen[0].get("x-ac-secret"), "env-secret")

    def test_send_omits_header_without_secret(self):
        endpoint.send({}, self.url, "me@x.com", "hi", "b")
        self.assertNotIn("x-ac-secret", self.seen[0])

    def test_peers_send_to_attaches_secret(self):
        cfg = {"tailnet": {"secret": "cfg-secret",
                           "peers": {"friend-box": {"endpoint": self.base}}}}
        ok, _ = peers.send_to("tln@friend-box", "me@x.com", "hi", "b", cfg)
        self.assertTrue(ok)
        self.assertEqual(self.seen[0].get("x-ac-secret"), "cfg-secret")
        os.environ["AC_TAILNET_SECRET"] = "env-secret"
        ok, _ = peers.send_to("tln@friend-box", "me@x.com", "hi", "b", cfg)
        self.assertTrue(ok)
        self.assertEqual(self.seen[1].get("x-ac-secret"), "env-secret")

if __name__ == "__main__":
    unittest.main()

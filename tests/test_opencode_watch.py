import base64, http.server, importlib.util, json, os, shutil, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import registry, wake

_spec = importlib.util.spec_from_file_location(
    "oc_watch", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                             "harness", "opencode-ac", "watch.py"))
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"]}


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    seen = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).seen.append((self.path, self.headers.get("Authorization"), body))
        payload = json.dumps({"data": {"id": "item_1"}}).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class OcWatch(unittest.TestCase):
    def setUp(self):
        self._state = tempfile.mkdtemp(prefix="ac-ocwatch-")
        self._prev = os.environ.get("AC_STATE_DIR")
        os.environ["AC_STATE_DIR"] = self._state
        _Handler.seen = []
        _Handler.status = 200
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self._state, ignore_errors=True)
        if self._prev is None:
            os.environ.pop("AC_STATE_DIR", None)
        else:
            os.environ["AC_STATE_DIR"] = self._prev

    def _relay(self, key, notes, msg_id="m-oc"):
        registry.label(key, "relay target", wake="relay", notes=notes)
        return wake.maybe_wake(key, "dispatch body", CFG,
                               {"from": "friend@y.com", "msg_id": msg_id})

    def test_post_delivers_and_moves_to_sent(self):
        r = self._relay("ocw", "oc:ses_1")
        self.assertTrue(r["ok"], r)
        self.assertEqual(watch.tick(self.base, "pw"), 1)
        path, auth, body = _Handler.seen[0]
        self.assertEqual(path, "/api/session/ses_1/synthetic")
        self.assertEqual(auth, "Basic " + base64.b64encode(b"opencode:pw").decode())
        self.assertEqual(body["text"], "dispatch body")
        self.assertEqual(body["id"], "m-oc")
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "sent", "m-oc.md")))

    def test_foreign_harness_handoff_stays(self):
        r = self._relay("ocw-dsh", "dsh:sess-1")
        self.assertTrue(r["ok"], r)
        self.assertEqual(watch.tick(self.base, "pw"), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "m-oc.md")))

    def test_unknown_session_fails_to_failed(self):
        _Handler.status = 404
        self._relay("ocw404", "oc:gone")
        self.assertEqual(watch.tick(self.base, "pw"), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "failed", "m-oc.md")))

    def test_unreachable_server_retries(self):
        self._relay("ocwdown", "oc:ses_1")
        self.assertEqual(watch.tick("http://127.0.0.1:1", "pw"), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "m-oc.md")))


if __name__ == "__main__":
    unittest.main()
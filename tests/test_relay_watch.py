import base64, http.server, importlib.util, json, os, shutil, sys, tempfile, threading, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import registry, wake

_spec = importlib.util.spec_from_file_location(
    "relay_watch", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                "harness", "relay-watch", "watch.py"))
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

CFG = {"owner_address": "owner@x.com", "inboxes": ["me@agentmail.to"]}


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    reply = {"data": {}}
    html = False
    seen = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).seen.append((self.path, self.headers.get("Authorization"), body))
        if type(self).html:  # a harness build without the route: SPA fallback
            payload = b"<html>opencode web</html>"
            ctype = "text/html"
        else:
            payload = json.dumps(type(self).reply).encode()
            ctype = "application/json"
        self.send_response(type(self).status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class RelayWatch(unittest.TestCase):
    def setUp(self):
        self._state = tempfile.mkdtemp(prefix="ac-relaywatch-")
        self._prev = {k: os.environ.get(k) for k in
                      ("AC_STATE_DIR", "AC_OC_BASE", "AC_OC_PASSWORD",
                       "AC_KIMI_BASE", "AC_KIMI_TOKEN")}
        os.environ["AC_STATE_DIR"] = self._state
        os.environ["AC_OC_PASSWORD"] = "pw"
        os.environ["AC_KIMI_TOKEN"] = "ktok"
        _Handler.seen = []
        _Handler.status = 200
        _Handler.reply = {"data": {}}
        _Handler.html = False
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        os.environ["AC_OC_BASE"] = base
        os.environ["AC_KIMI_BASE"] = base
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self._state, ignore_errors=True)
        for k, v in self._prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _relay(self, key, notes, msg_id="m-w"):
        registry.label(key, "relay target", wake="relay", notes=notes)
        return wake.maybe_wake(key, "dispatch body", CFG,
                               {"from": "friend@y.com", "msg_id": msg_id})

    def test_oc_door_posts_prompt(self):
        r = self._relay("ocw", "oc:ses_1")
        self.assertTrue(r["ok"], r)
        self.assertEqual(watch.tick(), 1)
        path, auth, body = _Handler.seen[0]
        self.assertEqual(path, "/api/session/ses_1/prompt")
        self.assertEqual(auth, "Basic " + base64.b64encode(b"opencode:pw").decode())
        self.assertEqual(body, {"prompt": {"text": "dispatch body"}})
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "sent", "m-w.md")))

    def test_oc_html_fallback_is_not_delivery(self):
        _Handler.html = True
        self._relay("ocwhtml", "oc:ses_1")
        self.assertEqual(watch.tick(), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "failed", "m-w.md")))

    def test_kimi_door_posts_steer(self):
        r = self._relay("kw", "kimi:ses_k")
        self.assertTrue(r["ok"], r)
        self.assertEqual(watch.tick(), 1)
        path, auth, body = _Handler.seen[0]
        self.assertEqual(path, "/api/v1/sessions/ses_k/steer")
        self.assertEqual(auth, "Bearer ktok")
        self.assertEqual(body, {"content": [{"type": "text", "text": "dispatch body"}]})
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "sent", "m-w.md")))

    def test_kimi_body_code_nonzero_fails(self):
        _Handler.reply = {"code": 40401, "msg": "session does not exist"}
        self._relay("kw404", "kimi:gone")
        self.assertEqual(watch.tick(), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "failed", "m-w.md")))

    def test_foreign_harness_handoff_stays(self):
        r = self._relay("rw-dsh", "dsh:sess-1")
        self.assertTrue(r["ok"], r)
        self.assertEqual(watch.tick(), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "m-w.md")))

    def test_oc_404_fails(self):
        _Handler.status = 404
        self._relay("ocw404", "oc:gone")
        self.assertEqual(watch.tick(), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "failed", "m-w.md")))

    def test_unreachable_server_retries(self):
        self._relay("ocwdown", "oc:ses_1")
        os.environ["AC_OC_BASE"] = "http://127.0.0.1:1"
        self.assertEqual(watch.tick(), 0)
        self.assertTrue(os.path.exists(
            os.path.join(self._state, "relay", "m-w.md")))


if __name__ == "__main__":
    unittest.main()
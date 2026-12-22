import io, json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import config, mcpd, registry, threads

class MCP(unittest.TestCase):
    def setUp(self):
        os.environ["AC_STATE_DIR"] = tempfile.mkdtemp(prefix="ac-mcp-state-")
        cfg = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
               "node": "mynode", "tailnet": {"peers": {}},
               "wake": {"mode": "inbox"}}
        os.environ["AC_CONFIG"] = os.path.join(os.environ["AC_STATE_DIR"], "config.json")
        with open(os.environ["AC_CONFIG"], "w") as f:
            json.dump(cfg, f)
        self.cfg = config.load(None)
        registry.label("w1", "worker one", wake="inbox")

    def tearDown(self):
        shutil.rmtree(os.environ["AC_STATE_DIR"], ignore_errors=True)

    def call(self, method, params=None, rid=1):
        return mcpd.handle({"jsonrpc": "2.0", "id": rid, "method": method,
                            "params": params or {}}, "w1", self.cfg)

    def tool(self, name, args=None, rid=1):
        r = self.call("tools/call", {"name": name, "arguments": args or {}}, rid)
        return r["result"]["content"][0]["text"], r["result"].get("isError", False)

    def test_initialize_echoes_version(self):
        r = self.call("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["result"]["capabilities"])

    def test_tools_listed(self):
        names = {t["name"] for t in self.call("tools/list")["result"]["tools"]}
        self.assertEqual(names, {"ac_inbox", "ac_send", "ac_roster", "ac_label",
                                 "ac_threads", "ac_bind", "ac_reclassify"})

    def test_send_dm_then_inbox_drain(self):
        text, err = self.tool("ac_send", {"to": "w1", "subject": "ping", "body": "work item"})
        self.assertFalse(err)
        self.assertIn("via dm", text)
        with open(os.path.join(os.environ["AC_STATE_DIR"], "outbox_paste.jsonl")) as f:
            self.assertIn("w1@", f.read())
        text, err = self.tool("ac_inbox")
        self.assertFalse(err)
        self.assertIn("AC dispatch", text)
        self.assertIn("from: w1@mynode", text)
        text, _ = self.tool("ac_inbox")
        self.assertEqual(text, "inbox empty")

    def test_send_unknown_key_is_tool_error(self):
        text, err = self.tool("ac_send", {"to": "ghost", "session": True, "subject": "x", "body": "y"})
        self.assertTrue(err)
        self.assertIn("refused", text)

    def test_bind_threads_roster(self):
        text, err = self.tool("ac_bind", {"thread": "T-1", "key": "w1"})
        self.assertFalse(err)
        self.assertIn("T-1 -> w1", self.tool("ac_threads")[0])
        text, err = self.tool("ac_roster")
        self.assertEqual(text, "no peers configured")

    def test_notification_gets_no_response(self):
        self.assertIsNone(mcpd.handle({"jsonrpc": "2.0", "method":
                                       "notifications/initialized"}, "w1", self.cfg))

    def test_unknown_method_error(self):
        r = self.call("bogus/method")
        self.assertEqual(r["error"]["code"], -32601)

    def test_serve_pipes_stdout_lines(self):
        inp = "\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]) + "\n"
        out = io.StringIO()
        mcpd.serve(stdin=io.StringIO(inp), stdout=out, key="w1", cfg=self.cfg)
        resp = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in resp], [1, 2])
        self.assertEqual(len(resp[1]["result"]["tools"]), 7)

if __name__ == "__main__":
    unittest.main()

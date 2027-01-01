import io, json, os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ac import config, mcpd, registry, threads

class MCP(unittest.TestCase):
    def setUp(self):
        os.environ["AC_STATE_DIR"] = tempfile.mkdtemp(prefix="ac-mcp-state-")
        cfg = {"owner_address": "hub@example.com", "inboxes": ["hub@example.com"],
               "node": "mynode", "tailnet": {"peers": {}},
               "router_fallback": "w1",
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
        self.assertEqual(names, {"ac_inbox", "ac_send", "ac_roster", "ac_describe",
                                 "ac_watch", "ac_forget", "ac_subsession", "ac_threads",
                                 "ac_bind", "ac_reclassify"})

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

    def test_describe_own_only(self):
        text, err = self.tool("ac_describe", {"text": "now working on sampler"})
        self.assertFalse(err)
        self.assertIn("w1: now working", text)
        # describe is own-key only: there is no way to pass another key at all
        import json as _json
        body = _json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                            "params": {"name": "ac_describe",
                                       "arguments": {"text": "x", "key": "victim"}}})
        import io as _io
        out = _io.StringIO()
        mcpd.serve(stdin=_io.StringIO(body + "\n"), stdout=out, key="nosuch", cfg=self.cfg)
        r = [json.loads(x) for x in out.getvalue().splitlines()][0]
        self.assertTrue(r["result"].get("isError"))
        self.assertIn("assigned by the operator", r["result"]["content"][0]["text"])

    def test_watch_updates_own_entry(self):
        text, err = self.tool("ac_watch", {"label": "now working", "watch": "beta;gamma"})
        self.assertFalse(err)
        e = registry.get("w1")
        self.assertEqual(e["label"], "now working")
        self.assertEqual(e["watching_for"], "beta;gamma")
        self.assertEqual(e.get("wake"), "inbox")  # field not given stays untouched
        self.assertIn("w1", text)

    def test_watch_field_merge_semantics(self):
        registry.label("w1", "worker one", share_with=["old@x.com"])
        args = {"share_with": ["mirror@x.com"], "members": [], "watch": ""}
        text, err = self.tool("ac_watch", args)
        self.assertFalse(err)
        e = registry.get("w1")
        self.assertEqual(e["share_with"], ["old@x.com", "mirror@x.com"])  # appends
        self.assertEqual(e["members"], [])                                # [] clears
        self.assertEqual(e["watching_for"], "")                           # "" clears

    def test_watch_missing_key_refused(self):
        r = mcpd.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                         "params": {"name": "ac_watch", "arguments": {"label": "x"}}},
                        "nosuch", self.cfg)
        self.assertTrue(r["result"].get("isError"))
        self.assertIn("assigned by the operator", r["result"]["content"][0]["text"])

    def test_watch_no_fields_returns_note(self):
        text, err = self.tool("ac_watch")
        self.assertFalse(err)
        self.assertEqual(registry.get("w1")["label"], "worker one")
        self.assertIn("worker one", text)

    def test_forget_removes_own_entry(self):
        threads.bind("T-9", "w1")
        text, err = self.tool("ac_forget")
        self.assertFalse(err)
        self.assertIn("forgot w1: entry=True", text)
        self.assertIsNone(registry.get("w1"))
        self.assertNotIn("T-9", threads.all_binds())

    def test_ac_subsession_creates_owned_entry(self):
        text, err = self.tool("ac_subsession", {"label": "worker", "model": "caldera"})
        self.assertFalse(err)
        self.assertIn("owner w1", text)
        subs = registry.subsessions("w1")
        self.assertEqual(len(subs), 1)
        self.assertTrue(subs[0]["key"].startswith("sub-"))
        self.assertEqual(subs[0]["label"], "worker")
        self.assertEqual(subs[0]["model"], "caldera")
        self.assertEqual(subs[0]["owner"], "w1")

    def test_router_duty_gated_to_router(self):
        # this server speaks as w1; make cfg point the router role elsewhere
        cfg = dict(self.cfg)
        cfg["router_fallback"] = "someone-else"
        r = mcpd.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": "ac_bind",
                                   "arguments": {"thread": "T-X", "key": "w1"}}},
                        "w1", cfg)
        self.assertTrue(r["result"].get("isError"))
        self.assertIn("router duty", r["result"]["content"][0]["text"])
        # no router configured at all -> duty denied too
        cfg.pop("router_fallback")
        r = mcpd.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                        "params": {"name": "ac_reclassify",
                                   "arguments": {"msg_id": "deadbeef"}}}, "w1", cfg)
        self.assertTrue(r["result"].get("isError"))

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
        self.assertEqual(len(resp[1]["result"]["tools"]), 10)

if __name__ == "__main__":
    unittest.main()

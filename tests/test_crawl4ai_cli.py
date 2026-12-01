"""Unit tests for skills/web-scrape/scripts/crawl4ai_cli.py."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "skills" / "web-scrape" / "scripts"),
)
import crawl4ai_cli  # noqa: E402


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "application/json", session_id: str = "sid-1"):
        self._body = body
        self.headers = {"Content-Type": content_type, "Mcp-Session-Id": session_id}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, responders):
        self.responders = list(responders)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append((request, timeout))
        return self.responders.pop(0)(request)


class Crawl4AICliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ("crawl4ai-cli-test-" + str(uuid.uuid4()))
        self.root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_parse_sse_and_json_responses(self):
        sse = (
            b"event: message\n"
            b'data: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"ok"}]}}\n\n'
        )
        parsed_sse = crawl4ai_cli.parse_mcp_response(sse, "text/event-stream; charset=utf-8")
        self.assertEqual(parsed_sse["result"]["content"][0]["text"], "ok")

        parsed_json = crawl4ai_cli.parse_mcp_response(
            b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}',
            "application/json",
        )
        self.assertTrue(parsed_json["result"]["ok"])

    def test_no_redirect_blocks_redirects(self):
        handler = crawl4ai_cli.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example"))

    def test_missing_or_invalid_key_errors_without_leaking_secret(self):
        secret = "invalid_secret_value_123"
        with patch.dict(os.environ, {"CRAWL4AI_KEY": secret}, clear=False):
            with self.assertRaises(crawl4ai_cli.Crawl4AIError) as ctx:
                crawl4ai_cli.get_api_key()
        self.assertNotIn(secret, str(ctx.exception))

    def test_scrape_markdown_and_stderr_cost_reporting(self):
        init_resp = FakeResponse(
            b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}',
            session_id="sess-42",
        )
        scrape_payload = {
            "cost": "0.100",
            "balance": "999.700",
            "data": {"cache": "miss", "md": "# Clean Heading\n\nBody text"},
        }
        sse_body = (
            "data: "
            + json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {"content": [{"type": "text", "text": json.dumps(scrape_payload)}]},
                }
            )
            + "\n\n"
        ).encode("utf-8")
        opener = FakeOpener([lambda _req: init_resp, lambda _req: FakeResponse(sse_body, "text/event-stream")])
        client = crawl4ai_cli.Crawl4AIClient("sk_live_test_key", opener=opener)

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            code = crawl4ai_cli.run_cli(["scrape", "https://example.com/post"], client=client)

        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue().strip(), "# Clean Heading\n\nBody text")
        self.assertEqual(stderr.getvalue().strip(), "cost=0.100 balance=999.700 cache=miss")
        call_req = opener.requests[1][0]
        self.assertEqual(call_req.headers["Mcp-session-id"], "sess-42")
        sent = json.loads(call_req.data.decode("utf-8"))
        self.assertEqual(sent["params"]["name"], "scrape")
        self.assertEqual(sent["params"]["arguments"]["format"], "md")

    def test_scrape_json_and_stdout_ceiling_and_output_file(self):
        big_md = "x" * (crawl4ai_cli.MAX_STDOUT_CHARS + 50)
        payload = {"cost": "0.100", "balance": "999.600", "data": {"cache": "hit", "md": big_md}}
        opener = FakeOpener(
            [
                lambda _r: FakeResponse(b'{"jsonrpc":"2.0","id":1,"result":{}}'),
                lambda _r: FakeResponse(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
                    ).encode("utf-8")
                ),
            ]
        )
        client = crawl4ai_cli.Crawl4AIClient("sk_live_test_key", opener=opener)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            crawl4ai_cli.run_cli(["scrape", "https://example.com", "--json"], client=client)
        self.assertIn("truncated at", stderr.getvalue())
        self.assertLess(len(stdout.getvalue()), len(json.dumps(payload)))

        out_file = self.root / "out.md"
        opener2 = FakeOpener(
            [
                lambda _r: FakeResponse(b'{"jsonrpc":"2.0","id":1,"result":{}}'),
                lambda _r: FakeResponse(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
                    ).encode("utf-8")
                ),
            ]
        )
        client2 = crawl4ai_cli.Crawl4AIClient("sk_live_test_key", opener=opener2)
        with patch("sys.stdout", io.StringIO()), patch("sys.stderr", io.StringIO()):
            crawl4ai_cli.run_cli(["scrape", "https://example.com", "--output", str(out_file)], client=client2)
        self.assertEqual(out_file.read_text(encoding="utf-8"), big_md)

    def test_balance_extract_find_tool_run_tool_and_estimate_args(self):
        calls = []

        def make_opener(reply_text="ok"):
            def on_init(_req):
                return FakeResponse(b'{"jsonrpc":"2.0","id":1,"result":{}}')

            def on_call(req):
                calls.append(json.loads(req.data.decode("utf-8"))["params"])
                return FakeResponse(
                    json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": reply_text}]}}).encode()
                )

            return FakeOpener([on_init, on_call])

        schema_path = self.root / "schema.json"
        schema_path.write_text('{"type":"object","properties":{"title":{"type":"string"}}}', encoding="utf-8")

        with patch("sys.stdout", io.StringIO()):
            crawl4ai_cli.run_cli(["balance"], client=crawl4ai_cli.Crawl4AIClient("sk_live_test", opener=make_opener("Credits: 999.80")))
            crawl4ai_cli.run_cli(
                ["extract", "https://example.com", "--instruction", "Get title", "--schema", f"@{schema_path}"],
                client=crawl4ai_cli.Crawl4AIClient("sk_live_test", opener=make_opener("{}")),
            )
            crawl4ai_cli.run_cli(["find-tool", "x.com"], client=crawl4ai_cli.Crawl4AIClient("sk_live_test", opener=make_opener("x-tweet-replies")))
            crawl4ai_cli.run_cli(
                ["run-tool", "x-tweet-replies", "--input", '{"url":"https://x.com/jack/status/20"}'],
                client=crawl4ai_cli.Crawl4AIClient("sk_live_test", opener=make_opener("[]")),
            )
            crawl4ai_cli.run_cli(["estimate", "https://example.com"], client=crawl4ai_cli.Crawl4AIClient("sk_live_test", opener=make_opener("0.1")))

        self.assertEqual(calls[0], {"name": "balance", "arguments": {}})
        self.assertEqual(
            calls[1],
            {
                "name": "extract",
                "arguments": {
                    "url": "https://example.com",
                    "instruction": "Get title",
                    "schema": {"type": "object", "properties": {"title": {"type": "string"}}},
                },
            },
        )
        self.assertEqual(calls[2], {"name": "find_tool", "arguments": {"query": "x.com"}})
        self.assertEqual(
            calls[3],
            {"name": "run_tool", "arguments": {"tool": "x-tweet-replies", "input": {"url": "https://x.com/jack/status/20"}}},
        )
        self.assertEqual(calls[4], {"name": "estimate", "arguments": {"tool": "scrape", "url": "https://example.com"}})


if __name__ == "__main__":
    unittest.main()

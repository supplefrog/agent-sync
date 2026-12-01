"""Zero-dependency CLI client for Crawl4AI Cloud MCP (https://api.crawl4ai.com/mcp)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request


ENDPOINT = "https://api.crawl4ai.com/mcp"
MAX_STDOUT_CHARS = 200_000


class Crawl4AIError(RuntimeError):
    """Sanitized CLI error without exposing credentials or headers."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_api_key() -> str:
    """Resolve CRAWL4AI_KEY from environment or Windows HKCU\\Environment."""
    key = os.environ.get("CRAWL4AI_KEY", "").strip()
    if not key and os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as registry:
                val, _ = winreg.QueryValueEx(registry, "CRAWL4AI_KEY")
                if isinstance(val, str):
                    key = val.strip()
        except OSError:
            pass
    if not isinstance(key, str) or not key.startswith("sk_live_") or key == "sk_live_YOUR_KEY":
        raise Crawl4AIError("CRAWL4AI_KEY is missing or invalid; configure it in your user environment.")
    return key


def parse_mcp_response(raw: bytes, content_type: str) -> dict:
    """Parse either JSON or text/event-stream Streamable HTTP MCP responses."""
    text = raw.decode("utf-8", errors="replace")
    if "text/event-stream" in content_type.lower():
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if not chunk or chunk == "[DONE]":
                continue
            try:
                obj = json.loads(chunk)
            except ValueError:
                continue
            if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                return obj
        raise Crawl4AIError("Streamable HTTP response contained no JSON-RPC result.")
    try:
        obj = json.loads(text)
    except ValueError as exc:
        raise Crawl4AIError("Upstream returned invalid JSON.") from exc
    if not isinstance(obj, dict):
        raise Crawl4AIError("Upstream JSON-RPC payload was not an object.")
    return obj


class Crawl4AIClient:
    """Minimal Streamable HTTP MCP client over stdlib urllib."""

    def __init__(self, api_key: str, endpoint: str = ENDPOINT, opener=None):
        self.api_key = api_key
        self.endpoint = endpoint
        self.opener = opener or urllib.request.build_opener(NoRedirect)
        self.session_id: str | None = None
        self._seq = 0

    def _post(self, payload: dict, timeout: float = 90.0) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "crawl4ai-cli/1.0",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                sid = response.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                ctype = response.headers.get("Content-Type", "")
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise Crawl4AIError(f"Crawl4AI API returned HTTP {exc.code}.") from None
        except urllib.error.URLError as exc:
            raise Crawl4AIError(f"Network error contacting Crawl4AI API: {exc.reason}.") from None
        return parse_mcp_response(raw, ctype)

    def initialize(self) -> None:
        self._seq += 1
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._seq,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "crawl4ai-cli", "version": "1.0"},
                },
            },
            timeout=30.0,
        )
        if "error" in resp:
            raise Crawl4AIError(f"MCP initialize failed: {resp['error'].get('message', 'unknown error')}")

    def call_tool(self, name: str, arguments: dict, timeout: float = 90.0) -> str:
        if self.session_id is None and self._seq == 0:
            self.initialize()
        self._seq += 1
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._seq,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            timeout=timeout,
        )
        if "error" in resp:
            raise Crawl4AIError(f"Tool {name} failed: {resp['error'].get('message', 'RPC error')}")
        result = resp.get("result", {})
        content = result.get("content", [])
        text = "\n".join(
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
        if result.get("isError"):
            raise Crawl4AIError(text or f"Tool {name} returned an error.")
        return text


def _load_json_or_file(raw: str) -> object:
    if raw.startswith("@"):
        path = Path(raw[1:])
        raw = path.read_text(encoding="utf-8")
    return json.loads(raw)


def _emit_output(text: str, *, full: bool = False, output_path: Path | None = None) -> None:
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text, encoding="utf-8")
        print(f"Wrote {len(text)} chars to {output_path}", file=sys.stderr)
        return
    if not full and len(text) > MAX_STDOUT_CHARS:
        truncated = text[:MAX_STDOUT_CHARS]
        print(truncated)
        print(
            f"[truncated at {MAX_STDOUT_CHARS} of {len(text)} chars; pass --full or --output PATH]",
            file=sys.stderr,
        )
        return
    print(text)


def run_cli(argv: list[str] | None = None, client: Crawl4AIClient | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("balance", help="Show current Crawl4AI Cloud credit balance.")

    p_scrape = sub.add_parser("scrape", help="Scrape one URL via Crawl4AI Cloud.")
    p_scrape.add_argument("url")
    p_scrape.add_argument("--format", choices=["md", "html", "both"], default="md")
    p_scrape.add_argument("--engine", choices=["auto", "browser-light", "browser"])
    p_scrape.add_argument("--proxy", choices=["standard", "extra"])
    p_scrape.add_argument("--bypass-cache", action="store_true")
    p_scrape.add_argument("--timeout", type=float, default=60.0)
    p_scrape.add_argument("--json", action="store_true", dest="as_json")
    p_scrape.add_argument("--full", action="store_true")
    p_scrape.add_argument("--output", type=Path)

    p_extract = sub.add_parser("extract", help="Run structured extraction on a URL.")
    p_extract.add_argument("url")
    p_extract.add_argument("--instruction", required=True)
    p_extract.add_argument("--schema", help="JSON schema string or @path/to/schema.json")
    p_extract.add_argument("--timeout", type=float, default=90.0)
    p_extract.add_argument("--full", action="store_true")
    p_extract.add_argument("--output", type=Path)

    p_find = sub.add_parser("find-tool", help="Find site-specific Crawl4AI Cloud tools.")
    p_find.add_argument("query")

    p_run = sub.add_parser("run-tool", help="Run a site-specific Crawl4AI Cloud tool.")
    p_run.add_argument("tool_id")
    p_run.add_argument("--input", required=True, help="JSON object string or @path/to/input.json")
    p_run.add_argument("--timeout", type=float, default=90.0)
    p_run.add_argument("--full", action="store_true")
    p_run.add_argument("--output", type=Path)

    p_est = sub.add_parser("estimate", help="Estimate credit cost for scraping a URL.")
    p_est.add_argument("url")
    p_est.add_argument("--tool", default="scrape")

    args = parser.parse_args(argv)
    if client is None:
        client = Crawl4AIClient(get_api_key())

    if args.cmd == "balance":
        print(client.call_tool("balance", {}))
        return 0

    if args.cmd == "scrape":
        req_args: dict = {"url": args.url, "format": args.format, "timeout": args.timeout}
        if args.engine:
            req_args["engine"] = args.engine
        if args.proxy:
            req_args["proxy"] = args.proxy
        if args.bypass_cache:
            req_args["bypass_cache"] = True
        raw_text = client.call_tool("scrape", req_args, timeout=max(90.0, args.timeout + 15.0))
        if args.as_json:
            _emit_output(raw_text, full=args.full, output_path=args.output)
            return 0
        try:
            payload = json.loads(raw_text)
        except ValueError:
            _emit_output(raw_text, full=args.full, output_path=args.output)
            return 0
        if not isinstance(payload, dict):
            _emit_output(raw_text, full=args.full, output_path=args.output)
            return 0
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        cost = payload.get("cost")
        balance = payload.get("balance")
        cache = data.get("cache") if isinstance(data, dict) else None
        if cost is not None or balance is not None or cache is not None:
            print(f"cost={cost} balance={balance} cache={cache}", file=sys.stderr)
        if args.format == "html":
            out = data.get("html") or ""
        elif args.format == "both":
            out = json.dumps(payload, ensure_ascii=False, indent=2)
        else:
            out = data.get("md") or data.get("markdown") or data.get("html") or raw_text
        _emit_output(str(out), full=args.full, output_path=args.output)
        return 0

    if args.cmd == "extract":
        req_args = {"url": args.url, "instruction": args.instruction}
        if args.schema:
            req_args["schema"] = _load_json_or_file(args.schema)
        out = client.call_tool("extract", req_args, timeout=max(90.0, args.timeout + 15.0))
        _emit_output(out, full=args.full, output_path=args.output)
        return 0

    if args.cmd == "find-tool":
        print(client.call_tool("find_tool", {"query": args.query}))
        return 0

    if args.cmd == "run-tool":
        tool_input = _load_json_or_file(args.input)
        out = client.call_tool(
            "run_tool",
            {"tool": args.tool_id, "input": tool_input},
            timeout=max(90.0, args.timeout + 15.0),
        )
        _emit_output(out, full=args.full, output_path=args.output)
        return 0

    if args.cmd == "estimate":
        print(client.call_tool("estimate", {"tool": args.tool, "url": args.url}))
        return 0

    return 1


def main() -> int:
    try:
        return run_cli()
    except Crawl4AIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

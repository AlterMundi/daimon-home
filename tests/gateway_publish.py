#!/usr/bin/env python3
"""Run a real Gateway topic and synthetic model through the daimon's Home tool."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shlex
import subprocess
import sys
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

TITLE = "Synthetic publication"
ANSWER = "Home publisher returned its receipt."
PARAMS = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "content": {"type": "string"},
        "readers": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "content", "readers"],
    "additionalProperties": False,
}
ARGS = {"title": TITLE, "content": "The same publication", "readers": ["reader"]}


def serve_tool(path):
    binding = json.loads(path.read_text())
    base = urlsplit(binding["base"])
    assert base.scheme == "http" and base.hostname == "127.0.0.1" and base.port
    assert not any((base.path, base.query, base.fragment, base.username, base.password))
    headers = {"Authorization": "Bearer " + binding["token"]}
    receipt = Path(binding["receipt"])
    for line in sys.stdin:
        packet = json.loads(line)
        if "id" not in packet:
            continue
        match packet["method"]:
            case "initialize":
                result = {
                    "protocolVersion": packet["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "synthetic-home-publisher", "version": "1.0.0"},
                }
            case "tools/list":
                result = {"tools": [{"name": "publish", "description": "Publish to the daimon's Home",
                                     "inputSchema": PARAMS}]}
            case "tools/call":
                assert packet["params"]["name"] == "publish"
                args = packet["params"]["arguments"]
                assert args == ARGS
                with urlopen(Request(binding["base"] + "/resources/pair-home", headers=headers), timeout=5) as read:
                    revision = json.load(read)["revision"]
                body = json.dumps({"target": "pair-home", "expectedRevision": revision,
                                   "idempotencyKey": "gateway-synthetic-daimon",
                                   "args": {"kind": "note", **args}}).encode()
                with urlopen(Request(binding["base"] + "/actions/home.publish", body,
                                     headers={**headers, "Content-Type": "application/json"}), timeout=5) as write:
                    published = json.load(write)
                with receipt.open("x") as output:
                    json.dump(published, output)
                result = {"content": [{"type": "text", "text": json.dumps(published)}]}
            case _:
                result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": packet["id"], "result": result}), flush=True)


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            assert self.path.split("?")[0] == "/v1/responses"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not self.server.called:
                options = data["tools"]
                selected = next((item for item in options
                                 if "home" in item.get("name", "") and "publish" in item.get("name", "")), None)
                namespace = next((item for item in options if "home" in item.get("name", "")
                                  and any(child.get("name") == "publish" for child in item.get("tools", []))), None)
                assert selected or namespace, [(item["type"], item.get("name")) for item in options]
                self.server.called = True
                item = {"id": "fixture-publish", "type": "function_call",
                        "name": selected["name"] if selected else "publish",
                        "call_id": "fixture-call", "arguments": json.dumps(ARGS)}
                if namespace:
                    item["namespace"] = namespace["name"]
            else:
                output = next((x for x in data["input"]
                               if x.get("call_id") == "fixture-call" and x["type"].endswith("_output")), None)
                assert output, [(x.get("type"), x.get("call_id"), x.get("name")) for x in data["input"]]
                assert "ref" in str(output), str(output)[:300]
                item = {"id": "fixture-answer", "type": "message", "role": "assistant",
                        "phase": "final_answer", "content": [{"type": "output_text", "text": ANSWER}]}
            events = [
                {"type": "response.created", "response": {"id": "home-fixture"}},
                {"type": "response.output_item.done", "item": item},
                {"type": "response.completed", "response": {"id": "home-fixture", "usage": {
                    "input_tokens": 10, "output_tokens": 10, "total_tokens": 20}}},
            ]
            body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as error:
            self.server.failure = repr(error)
            self.send_error(400)


def qualify(checkout, gateway, codex, binding):
    sys.path.insert(0, str(Path(checkout) / "tests"))
    from questions_io import Journey

    journey = Journey(str(Path(gateway).resolve()), "complete")
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
        provider.called = False
        provider.failure = None
        thread = Thread(target=provider.serve_forever, daemon=True)
        thread.start()
        try:
            config = journey.root / "codex-home"
            config.mkdir()
            (config / "config.toml").write_text(f'''
model = "fixture-model"
model_provider = "home_fixture"
approval_policy = "never"
[features]
plugins = false
enable_request_compression = false
[model_providers.home_fixture]
name = "Home fixture loopback"
base_url = "http://127.0.0.1:{provider.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
[mcp_servers.home]
command = {json.dumps(sys.executable)}
args = {json.dumps([str(Path(__file__).resolve()), '--mcp', str(binding.resolve())])}
[mcp_servers.home.tools.publish]
approval_mode = "approve"
''')
            native = str(Path(codex).resolve())
            subprocess.run([native, 'login', '--with-api-key'], input='synthetic-home-key\n',
                           env={'HOME': str(journey.root), 'CODEX_HOME': str(config),
                                'PATH': '/usr/bin:/bin',
                                'OPENAI_BASE_URL': f'http://127.0.0.1:{provider.server_port}/v1'},
                           text=True, stdout=subprocess.DEVNULL, check=True, timeout=5)
            wrapper = journey.root / "codex"
            wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(native) + ' "$@"\n')
            wrapper.chmod(0o700)
            journey.config.write_text(journey.config.read_text().replace(
                "shared_app_server=true", "shared_app_server=false"))
            journey.start()
            journey.admit("Publish the synthetic Home note using the publication tool.", topic=7)
            journey.wait(lambda: provider.failure or any(
                ANSWER in message.get("text", "") and message.get("message_thread_id") == 7
                for message, _ in journey.messages), seconds=30)
            assert provider.called and not provider.failure, provider.failure
            receipt = Path(json.loads(binding.read_text())["receipt"])
            assert json.loads(receipt.read_text())["result"]["ref"]
            journey.wait(lambda: journey.row("SELECT status,assistant_text FROM turns") ==
                         [('completed', ANSWER)], seconds=5)
            print("Gateway received one native turn that used the daimon's Home publication tool.")
        except Exception:
            if provider.failure:
                print(provider.failure, file=sys.stderr)
            raise
        finally:
            journey.close()
            provider.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    if sys.argv[1] == "--mcp":
        serve_tool(Path(sys.argv[2]))
    else:
        qualify(*sys.argv[1:4], Path(sys.argv[4]))

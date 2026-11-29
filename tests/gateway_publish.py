#!/usr/bin/env python3
"""Run a real Gateway topic and synthetic model through the daimon's Home tool."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shlex
import subprocess
import sys
from threading import Thread
from urllib.request import Request, urlopen

TITLE = "Synthetic publication"
ANSWER = "Home publisher returned its receipt."
ARGS = {"kind": "note", "title": TITLE, "content": "The same publication", "readers": ["reader"]}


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
                        "call_id": "fixture-call", "arguments": json.dumps(self.server.publish_args)}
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


def qualify(checkout, gateway, codex, binding, receipt):
    sys.path.insert(0, str(Path(checkout) / "tests"))
    from questions_io import Journey

    journey = Journey(str(Path(gateway).resolve()), "complete")
    selected = json.loads(binding.read_text())
    request = Request(selected["base"] + "/resources/" + selected["home"],
                      headers={"Authorization": "Bearer " + selected["token"]})
    with urlopen(request, timeout=5) as response:
        revision = json.load(response)["revision"]
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
        provider.called = False
        provider.failure = None
        provider.publish_args = {"expectedRevision": revision, "idempotencyKey": "gateway-synthetic-daimon",
                                 "args": ARGS}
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
args = {json.dumps(["-m", "daimon_home.publisher", str(binding.resolve())])}
[mcp_servers.home.env]
PYTHONPATH = {json.dumps(str(Path(__file__).resolve().parents[1]))}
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
            with urlopen(request, timeout=5) as response:
                publications = json.load(response)["data"]["publications"]
            saved, = [entry for entry in publications if entry["title"] == TITLE]
            assert saved["author"] == selected["actor"]
            with receipt.open("x") as output:
                json.dump({"result": {"ref": saved["ref"], "edition": saved["edition"]}}, output)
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
    qualify(*sys.argv[1:4], Path(sys.argv[4]), Path(sys.argv[5]))

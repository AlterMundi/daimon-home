"""The native harness uses Home's DAC actions as the pair's bound daimon."""
import argparse
import json
from pathlib import Path
import sys
from urllib.parse import quote
from uuid import uuid4

from .onboarding import LIMIT, Refusal, check, http, loopback, read_private
from .registry import encoded
from .server import PUBLISH, SCHEMAS, TEXT, object_schema

TOOLS = [
    {"name": "read", "description": "Read the current Home revision and publications.",
     "inputSchema": object_schema({}, ())},
    {"name": "publish", "description": "Publish or revise a note or HTTPS link using the observed revision "
                                      "and a stable key. Reuse the exact inputs for the same retry.",
     "inputSchema": object_schema({"expectedRevision": TEXT, "idempotencyKey": TEXT, "args": PUBLISH},
                                  ("expectedRevision", "idempotencyKey", "args"))},
    {"name": "set-visibility",
     "description": "Hide a publication on selected projection surfaces (web, holodeck); [] shows it on every "
                    "surface. A filter only hides what Home already allows: change readers to grant or revoke.",
     "inputSchema": object_schema({"expectedRevision": TEXT, "idempotencyKey": TEXT,
                                   "args": SCHEMAS["/schemas/visibility"]},
                                  ("expectedRevision", "idempotencyKey", "args"))},
]
ACTIONS = {"publish": "home.publish", "set-visibility": "home.set-visibility"}


def call(binding, name, inputs):
    base, token = binding["base"], binding["token"]
    identity = http(base, "/access/self", token)
    check(identity == {"home": binding["home"], "actor": binding["actor"], "role": "daimon"},
          "publisher_binding_mismatch")
    if name == "read":
        check(inputs == {}, "invalid_tool_input")
        return http(base, "/resources/" + quote(binding["home"], safe=""), token)
    check(name in ACTIONS and isinstance(inputs, dict)
          and set(inputs) == {"expectedRevision", "idempotencyKey", "args"}, "invalid_tool_input")
    check(isinstance(inputs["expectedRevision"], str) and isinstance(inputs["idempotencyKey"], str)
          and isinstance(inputs["args"], dict), "invalid_tool_input")
    return http(base, "/actions/" + ACTIONS[name], token, {"target": binding["home"], **inputs})


def load_binding(path):
    binding = read_private(path)
    check(set(binding) == {"schema", "base", "home", "actor", "token"}
          and binding["schema"] == "dm.home-dac-publisher/v1", "invalid_gateway_binding")
    loopback(binding["base"])
    return binding


def set_visibility(argv):
    """Owner CLI: daimon-home-dac-publisher set-visibility BINDING PUBLICATION [--hidden-on SURFACE]..."""
    parser = argparse.ArgumentParser(prog="daimon-home-dac-publisher set-visibility",
                                     description="Hide one publication on selected projection surfaces.")
    parser.add_argument("binding", type=Path)
    parser.add_argument("publication")
    parser.add_argument("--hidden-on", action="append", default=[], choices=("web", "holodeck"),
                        help="repeat for each surface; omit to show it on every surface Home allows")
    parser.add_argument("--idempotency-key", help="reuse the same key to retry the same change")
    args = parser.parse_args(argv)
    try:
        binding = load_binding(args.binding)
        revision = call(binding, "read", {})["revision"]
        result = call(binding, "set-visibility", {
            "expectedRevision": revision, "idempotencyKey": args.idempotency_key or uuid4().hex,
            "args": {"publication": args.publication, "hiddenOn": sorted(set(args.hidden_on))}})
    except (Refusal, OSError, TypeError, ValueError, KeyError) as error:
        parser.exit(1, (str(error) if isinstance(error, Refusal) else "home_unavailable") + "\n")
    print(encoded(result))


def dispatch(binding, packet):
    method = packet.get("method")
    params = packet.get("params", {})
    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        supported = ("2025-03-26", "2025-06-18", "2025-11-25")
        return {"protocolVersion": requested if requested in supported else supported[-1],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "daimon-home", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method != "tools/call":
        return None
    try:
        check(isinstance(params, dict), "invalid_tool_input")
        result = call(binding, params.get("name"), params.get("arguments", {}))
        return {"content": [{"type": "text", "text": encoded(result)}]}
    except (Refusal, OSError, ValueError, TypeError, KeyError) as error:
        reason = str(error) if isinstance(error, Refusal) else "home_unavailable"
        return {"isError": True, "content": [{"type": "text", "text": reason}]}


def main():
    if sys.argv[1:2] == ["set-visibility"]:
        return set_visibility(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binding", type=Path)
    args = parser.parse_args()
    try:
        binding = load_binding(args.binding)
    except (Refusal, OSError, TypeError, ValueError):
        parser.exit(2, "Invalid or unavailable Home publisher binding\n")
    while raw := sys.stdin.buffer.readline(LIMIT + 1):
        if len(raw) > LIMIT:
            raise SystemExit("Home publisher MCP message exceeds its bound")
        try:
            packet = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(packet, dict) or "id" not in packet:
            continue
        result = dispatch(binding, packet)
        output = {"jsonrpc": "2.0", "id": packet["id"]}
        if result is None:
            output["error"] = {"code": -32601, "message": "Method not found"}
        else:
            output["result"] = result
        print(encoded(output), flush=True)


if __name__ == "__main__":
    main()

"""What the real SDK puts on the wire, against a server on this machine."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import anthropic
import pytest

from copilot.idp import model

from conftest import fields


@pytest.fixture
def bedrock():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = json.dumps({
                "id": "m", "type": "message", "role": "assistant", "model": "x",
                "stop_reason": "tool_use", "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
                "content": [{"type": "tool_use", "id": "t", "name": model.TOOL_NAME,
                             "input": fields()}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = anthropic.AnthropicBedrock(aws_region="us-east-1", aws_access_key="x", aws_secret_key="y",
                                        base_url=f"http://127.0.0.1:{server.server_port}", max_retries=0)
    yield client, seen
    server.shutdown()


def test_the_request_bedrock_receives(bedrock):
    client, seen = bedrock
    assert model.propose(client, "a database called orders") == fields()
    # SDK 2 sends 2026-10-21, which Bedrock refuses for the default model.
    assert seen["body"]["anthropic_version"] == "bedrock-2023-05-31"
    assert [t["strict"] for t in seen["body"]["tools"]] == [True]
    assert "claude" in seen["path"]

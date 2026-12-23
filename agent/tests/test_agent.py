import json

import httpx

from xcmdb_agent import signing
from xcmdb_agent.__main__ import Agent, Credentials, main


def test_signature_vector():
    # Same vector as backend/tests/test_agents.py::test_backend_and_agent_sign_the_same_way
    sig = signing.signature("s3cret", "post", "/api/v1/agent/report", "1700000000", "n" * 32, b'{"a":1}')
    assert sig == signing.signature("s3cret", "POST", "/api/v1/agent/report", "1700000000", "n" * 32, b'{"a":1}')
    assert len(sig) == 64


def test_report_shape_has_no_command_lines():
    agent = Agent(Credentials("http://x", "agt_1", "s"), 60, client=httpx.Client())
    report = agent.build()
    assert {"load", "processes", "listening", "hardware"} <= set(report)
    assert len(report["processes"]) <= 20
    assert all("cmdline" not in p for p in report["processes"])
    assert 0 <= report["load"]["cpu_percent"] <= 100
    assert report["load"]["mem_used"] <= report["load"]["mem_total"]


def test_signed_request_reaches_the_path_it_signed():
    seen = {}

    def handler(request: httpx.Request):
        seen["path"] = request.url.path
        seen["headers"] = dict(request.headers)
        body = request.content
        h = request.headers
        expected = signing.signature("s", "POST", request.url.path, h["x-xcmdb-timestamp"], h["x-xcmdb-nonce"], body)
        assert expected == h["x-xcmdb-signature"]
        return httpx.Response(200, json={"state": "managed", "interval": 60})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    agent = Agent(Credentials("http://cmdb.example/", "agt_1", "s"), 60, client=client)
    agent.creds.server = agent.creds.server.rstrip("/")
    assert agent.send({"load": {}}).status_code == 200
    assert seen["path"] == "/api/v1/agent/report"


def test_missing_credentials_exit_2(tmp_path, monkeypatch):
    for k in ("XCMDB_SERVER", "XCMDB_KEY_ID", "XCMDB_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert main(["--credentials", str(tmp_path / "nope.json"), "--once"]) == 2
    (tmp_path / "c.json").write_text(json.dumps({"server": "http://127.0.0.1:9", "key_id": "k", "secret": "s"}))
    assert main(["--credentials", str(tmp_path / "c.json"), "--once"]) == 1  # nothing listens on :9


def test_bad_credentials_files_are_treated_as_missing(tmp_path, monkeypatch):
    for k in ("XCMDB_SERVER", "XCMDB_KEY_ID", "XCMDB_SECRET"):
        monkeypatch.delenv(k, raising=False)
    from xcmdb_agent.__main__ import load_credentials

    (tmp_path / "half.json").write_text('{"server": "http://x", "key')
    (tmp_path / "list.json").write_text("[1, 2]")
    assert load_credentials(str(tmp_path / "half.json")) is None
    assert load_credentials(str(tmp_path / "list.json")) is None
    assert main(["--credentials", str(tmp_path / "half.json"), "--once"]) == 2

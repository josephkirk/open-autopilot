from typesafe_sdk import Choice, Noul, Score

from autopilot.imajev import ImajevClient


def test_translates_typed_decisions(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"model": "imajev-4b", "answers": {
                "pick": {"type": "choice", "choice": "left", "confidence": .8,
                         "probabilities": {"left": .8, "right": .2}},
                "safe": {"type": "noul", "noul": .7},
                "risk": {"type": "score", "score": .2, "confidence": .8,
                         "legend": {"0": "low", "1": "high"}, "probabilities": {"0": .8, "1": .2}},
            }}

    def post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return Response()

    monkeypatch.setattr("autopilot.imajev.requests.post", post)
    result = ImajevClient().system_one({"speed": 3}, {
        "pick": Choice(instructions="Choose", criteria={"left": "Left", "right": "Right"}),
        "safe": Noul(instructions="Safe?"),
        "risk": Score(instructions="Risk?", criteria=["low", "high"]),
    })
    assert captured["url"] == "http://127.0.0.1:18765/v1/systemone"
    assert captured["json"]["questions"]["pick"]["criteria"]["left"] == "Left"
    assert result.choices["pick"].choice == "left"
    assert result.nouls["safe"].noul == .7
    assert result.scores["risk"].score == .2


def test_runtime_uses_local_decision_client(monkeypatch):
    from autopilot import runtime

    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("AUTOPILOT_IMAJEV_URL", "http://127.0.0.1:9000")
    client = runtime.jev_client(warm=False)
    assert isinstance(client, ImajevClient)
    assert client.url == "http://127.0.0.1:9000"


def test_imajev_encodes_images_in_state(monkeypatch):
    from typesafe_sdk import Image

    sent = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"model": "imajev-4b", "answers": {"safe": {"type": "noul", "noul": .7}}}

    def post(url, **kwargs):
        sent.update(kwargs)
        return Response()

    monkeypatch.setattr("autopilot.imajev.requests.post", post)
    ImajevClient().system_one({"frame": Image(b"picture")}, {"safe": Noul(instructions="Safe?")})
    assert sent["json"]["state"]["frame"] == "data:image/jpeg;base64,cGljdHVyZQ=="


def test_existing_aura_settings_do_not_enable_aura(monkeypatch):
    from autopilot import account, aura

    monkeypatch.setenv("AUTOPILOT_AURA_URL", "https://example.invalid")
    monkeypatch.setattr(account, "preferences", lambda: {"access": "aura"})
    account.fix_at_start()
    account.follow_preferences()
    assert not aura.enabled()
    assert not account.through_aura()
    assert account.state()["mode"] == "own_keys"


def test_local_mode_never_queries_the_aura_client():
    from autopilot import aura

    class Http:
        def get(self, *args, **kwargs):
            raise AssertionError("local mode must not request an Aura session")

    assert aura.client_session(http=Http()) == (None, None)


def test_mcp_does_not_discover_aura_service(tmp_path, monkeypatch):
    import json
    from autopilot import aura, bridge, mcp

    monkeypatch.delenv("AUTOPILOT_MCP_BRAIN", raising=False)
    monkeypatch.setattr(bridge, "brain_file", lambda name=bridge.BRAIN_FILE: str(tmp_path / name))
    (tmp_path / aura.BRAIN_FILE).write_text(json.dumps({"url": "ws://localhost", "control": "http://localhost"}))
    urls, reason = mcp.control_urls()
    assert urls == []
    assert reason == mcp.NOT_RUNNING


def test_decision_availability_uses_local_server(monkeypatch):
    from autopilot import cli

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"loaded": True, "model": "imajev-4b"}

    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr("autopilot.imajev.requests.get", lambda *args, **kwargs: Response())
    assert cli.decision_key_missing() is None


def test_login_commands_and_aura_setup_are_unavailable():
    import pytest
    from autopilot import account, cli

    with pytest.raises(SystemExit):
        cli.parser().parse_args(["login"])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["serve", "--aura"])
    assert account.save_setup({"access": "aura"})[0] is False


def test_runtime_talks_to_local_http_server(monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from autopilot import runtime

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps({"model": "imajev-4b", "answers": {
                "pick": {"type": "choice", "choice": "turn", "confidence": .7,
                         "probabilities": {"turn": .85, "stop": .15}}}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("AUTOPILOT_IMAJEV_URL", f"http://127.0.0.1:{server.server_port}")
        result = runtime.jev_client().system_one({"speed": 20}, {
            "pick": Choice(instructions="Pick an action", criteria={"turn": "Turn", "stop": "Stop"})})
        assert result.choices["pick"].choice == "turn"
        assert received[0][0] == "/v1/systemone"
        assert received[0][1]["state"] == {"speed": 20}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_local_runs_do_not_enable_aura_uploads(monkeypatch):
    from autopilot import account, telemetry, uninstall

    monkeypatch.delenv("AUTOPILOT_SHARE", raising=False)
    assert telemetry.sharing({"share": True, "engine": "unreal"}) is False
    monkeypatch.setattr(account, "preferences", lambda: {"share_data": True})
    assert account.state()["share_data"] is False
    assert uninstall.sharing() is False


def test_setup_does_not_save_an_obsolete_decision_key(monkeypatch, tmp_path):
    from autopilot import account

    env = tmp_path / "settings.env"
    monkeypatch.setattr(account, "_user_env_path", lambda: str(env))
    ok, _ = account.save_setup({"access": "own_keys", "coding_agent": "claude",
                                 "keys": {"decision": "ts-obsolete"}})
    assert ok
    assert "TYPESAFE_API_KEY" not in env.read_text()

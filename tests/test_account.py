"""How this Autopilot runs and the Aura sign-in the plugins ask for (autopilot/account.py): the account frame, a sign-in
the agent service does for the plugin (the plugin never holds Aura's tokens), cancelling it, signing out."""

import json
import os
import threading
import time
import types

from autopilot import account, aura

FETCH_BILL = account.fetch_bill  # (the real one: conftest's no_aura_bill stands in for it in every test)
FETCH_CREDITS = account.fetch_credits  # (the same)


class Link:
    def __init__(self):
        self.sent = []
        self.event = threading.Event()

    def send(self, frame):
        self.sent.append(frame)
        self.event.set()

    def frames(self, kind):
        return [f for f in self.sent if f.get("type") == kind]


def wait_for(link, kind, state=None, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if any(f for f in link.frames(kind) if state is None or f.get("state") == state):
            return
        time.sleep(0.02)
    raise AssertionError(f"no {kind} {state}: {link.sent}")
























def test_the_setups_keys_are_the_next_runs_as_saved_now(monkeypatch, tmp_path):
    """BYOK keys changed in the setup after a run (or kept in the editor's environment) once stayed in the agent
    service until it restarted: the run used the old key, and every decision call got a 401."""
    user_env = tmp_path / "autopilot.env"
    monkeypatch.setenv("TYPESAFE_API_KEY", "ts-from-the-editors-environment")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an-from-the-editors-environment")
    user_env.write_text("TYPESAFE_API_KEY=ts-first-key-0001\nAUTOPILOT_AURA_SERVER=https://aura.test\n")
    monkeypatch.setenv("AUTOPILOT_AURA_SERVER", "")
    account.load_user_settings()
    assert os.environ["TYPESAFE_API_KEY"] == "ts-first-key-0001"
    assert os.environ["ANTHROPIC_API_KEY"] == "an-from-the-editors-environment"
    user_env.write_text("TYPESAFE_API_KEY=ts-fixed-key-0002\nANTHROPIC_API_KEY=an-key-0003\n")  # (setup again)
    assert account.state()["keys"] == {"decision": None, "llm": "••••0003"}  # (before the run, as it'll be)
    account.load_user_settings()
    assert os.environ["TYPESAFE_API_KEY"] == "ts-fixed-key-0002" and os.environ["ANTHROPIC_API_KEY"] == "an-key-0003"
    assert "AUTOPILOT_AURA_SERVER" not in os.environ  # (taken out of autopilot.env: gone)
    user_env.write_text("")
    account.load_user_settings()
    assert "TYPESAFE_API_KEY" not in os.environ


def test_a_downloads_settings_replace_what_an_earlier_download_wrote(tmp_path):
    """The downloads' installer (account.apply_download_settings): a download built for one Aura server once kept the
    server an earlier download had written in autopilot.env, so its sign-in opened the old server's page."""
    user_env, carried, none = tmp_path / "autopilot.env", tmp_path / "settings.env", str(tmp_path / "none.env")
    user_env.write_text("AUTOPILOT_AURA_SERVER=https://feature.aura.test\nTYPESAFE_API_KEY=ts-key-0001\n")
    carried.write_text("AUTOPILOT_AURA_SERVER=https://main.aura.test\n")
    account.apply_download_settings(str(carried))
    assert user_env.read_text() == "TYPESAFE_API_KEY=ts-key-0001\nAUTOPILOT_AURA_SERVER=https://main.aura.test\n"
    account.apply_download_settings(str(carried))  # (installed again: the same)
    assert user_env.read_text() == "TYPESAFE_API_KEY=ts-key-0001\nAUTOPILOT_AURA_SERVER=https://main.aura.test\n"
    account.apply_download_settings(none)  # (a download for Aura's own server carries none: the old one goes)
    assert user_env.read_text() == "TYPESAFE_API_KEY=ts-key-0001\n"
    assert not (tmp_path / account.DOWNLOAD_SETTINGS).exists()
    account.apply_download_settings(str(carried))
    user_env.write_text("AUTOPILOT_AURA_SERVER=https://mine.aura.test\n")  # (changed by hand since: kept)
    account.apply_download_settings(none)
    assert user_env.read_text() == "AUTOPILOT_AURA_SERVER=https://mine.aura.test\n"


def test_the_llm_key_told_is_the_picked_providers(monkeypatch, tmp_path):
    user_env = tmp_path / "autopilot.env"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an-from-the-editors-environment")
    user_env.write_text("TYPESAFE_API_KEY=ts-key-0001\nANTHROPIC_API_KEY=an-key-0002\n")
    s = account.state()
    assert s["llm_provider"] == "anthropic" and s["keys"] == {"decision": None, "llm": "••••0002"}
    user_env.write_text("TYPESAFE_API_KEY=ts-key-0001\nANTHROPIC_API_KEY=an-key-0002\n"
                        "AUTOPILOT_OPENCODE_PROVIDER=openai\nOPENAI_API_KEY=sk-proj-key-0003\n")
    s = account.state()
    assert s["llm_provider"] == "openai" and s["keys"] == {"decision": None, "llm": "••••0003"}
    user_env.write_text("AUTOPILOT_OPENCODE_PROVIDER=openai\n")  # (no OpenAI key: none told, not Anthropic's)
    assert account.state()["keys"]["llm"] is None


def test_the_coding_agent_decides_the_llm_provider(tmp_path):
    """Claude Code runs on Anthropic's keys and Codex on OpenAI's, whatever OpenCode's provider says; OpenCode on the
    one picked for it. The frame tells both, and the key of that provider."""
    user_env = tmp_path / "autopilot.env"
    keys = "ANTHROPIC_API_KEY=an-key-0001\nOPENAI_API_KEY=sk-key-0002\nOPENROUTER_API_KEY=or-key-0003\n"
    for agent, provider, llm in (("claude", "anthropic", "••••0001"), ("codex", "openai", "••••0002"),
                                 ("opencode", "openrouter", "••••0003")):
        user_env.write_text(f"AUTOPILOT_AGENT={agent}\nAUTOPILOT_OPENCODE_PROVIDER=openrouter\n" + keys)
        s = account.state()
        assert (s["coding_agent"], s["llm_provider"], s["keys"]["llm"]) == (agent, provider, llm)
    user_env.write_text("AUTOPILOT_AGENT=nonsense\n")  # (an agent there is no such: the default's)
    assert account.state()["coding_agent"] == "opencode"


def test_other_frames_are_left_to_the_serve_loop():
    assert not account.handle(Link(), {"type": "start"})


def test_a_plugin_without_files_saves_the_setup_through_the_agent_service(monkeypatch, own_preferences, tmp_path):
    """Roblox Studio's plugin can't write Autopilot/'s files: its first-run setup sends them (save_setup), and they are
    saved as the other plugins save them: preferences.json merged, autopilot.env's lines replaced, the rest kept."""
    env = tmp_path / "autopilot.env"
    env.write_text("AUTOPILOT_AURA_SERVER=https://staging.test\nAUTOPILOT_AGENT=codex\nTYPESAFE_API_KEY=old\n")
    own_preferences.write_text(json.dumps({"share_data": True, "other": 1}))
    monkeypatch.setattr(account, "_user_env_path", lambda: str(env))
    monkeypatch.setattr(account, "_from_user_env", {})
    for name in ("TYPESAFE_API_KEY", "AUTOPILOT_AGENT", "AUTOPILOT_OPENCODE_PROVIDER", "OPENROUTER_API_KEY",
                 "AUTOPILOT_AURA_URL", "AUTOPILOT_AURA_SERVER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(aura, "client_session", lambda *a, **k: (None, None))
    link = Link()
    link.loopback = True
    assert account.handle(link, {"type": "save_setup", "access": "own_keys", "share": False, "coding_agent": "opencode",
                                 "llm_provider": "openrouter", "keys": {"decision": "ts-1234567890ab",
                                                                        "llm": "or-abcdefgh9876"}}, None)
    assert link.frames("setup_saved") == [{"type": "setup_saved", "ok": True}]
    lines = env.read_text().splitlines()
    assert "AUTOPILOT_AURA_SERVER=https://staging.test" in lines
    assert {"AUTOPILOT_AGENT=opencode", "AUTOPILOT_OPENCODE_PROVIDER=openrouter", "TYPESAFE_API_KEY=old",
            "OPENROUTER_API_KEY=or-abcdefgh9876"} <= set(lines)
    assert "AUTOPILOT_AGENT=codex" not in lines
    prefs = json.loads(own_preferences.read_text())
    assert prefs == {"share_data": False, "other": 1, "version": 1, "onboarded": True, "access": "own_keys"}
    state = link.frames("account")[-1]
    assert state["mode"] == "own_keys" and state["keys"] == {"decision": None, "llm": "••••9876"}
    assert state["coding_agent"] == "opencode" and state["llm_provider"] == "openrouter"
    # A key left out keeps its line; a bad one is refused and nothing changes; another machine's editor can't save
    assert account.save_setup({"access": "own_keys", "coding_agent": "claude", "keys": {}}) == (True, None)
    assert "TYPESAFE_API_KEY=old" in env.read_text() and "AUTOPILOT_AGENT=claude" in env.read_text()
    assert account.save_setup({"access": "own_keys", "keys": {"llm": "has space"}})[0] is False
    assert account.save_setup({"access": "maybe"})[0] is False
    far = Link()
    far.loopback = False
    account.handle(far, {"type": "save_setup", "access": "aura"}, None)
    assert far.frames("setup_saved")[0]["ok"] is False
    assert json.loads(own_preferences.read_text())["access"] == "own_keys"






FETCH_MODELS = account.fetch_models  # (the real one: conftest's no_aura_bill stands in for it in every test)


def test_a_start_frame_without_an_agent_or_model_plays_as_before(monkeypatch, own_preferences, tmp_path):
    """Nothing remembered and no agent or model in the start frame: the setup's agent (AUTOPILOT_AGENT) and serve's
    --model, as before."""
    from autopilot import cli

    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "ts-123456789a91f")
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path / "memory"))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    played = []

    def select(name=None):
        return types.SimpleNamespace(implement=lambda *a, model=None, **k: played.append((name, model)) or {
            "outcome": "achieved", "summary": "", "evidence": []})

    monkeypatch.setattr(cli.agents, "select", select)
    link = Link()
    link.hello, link.mode = {"project": "Farm", "share": False}, None
    link.status = lambda text: None
    for choice in ({}, None):  # (the serve loop's start frame, and every other caller of run_prompt)
        assert cli.run_prompt(link, "Sell three crops", model="the-model-flag", choice=choice) == 0
    assert played == [(None, "the-model-flag")] * 2

"""Runs through Aura (autopilot/aura.py): the run started with Aura, the model settings pointed at its relay for the run
only, the run finished; refusals in Aura's words; the connection's token and mode; OpenCode given the relay's URL."""

import json
import os
import time
import types

import pytest

from autopilot import aura, bridge, cli, vision
from autopilot.agents import opencode


class Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


class FakeAura:
    """Aura's API as requests.Session sees it: /api/autopilot/runs and /api/autopilot/runs/finish."""

    def __init__(self, start=None):
        self.calls = []
        self.start = start or Answer(200, {
            "run_id": "r_1", "token": "grt1.run-token", "expires_at": "",
            "relay": {"anthropic": "https://aura.test/api/autopilot/llm/anthropic",
                      "typesafe": "https://aura.test/api/autopilot/llm/typesafe"},
            "finish": "https://aura.test/api/autopilot/runs/finish"})

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        if url.endswith("/api/autopilot/runs"):
            return self.start
        return Answer(200, {"billed": True, "usd": 0.5, "charged_usd": 0.6})


@pytest.fixture
def through_aura(monkeypatch):
    monkeypatch.setenv("AUTOPILOT_AURA_URL", "https://aura.test/")
    for k in aura.RUN_ENV:
        monkeypatch.delenv(k, raising=False)


def test_opencode_is_given_a_moved_providers_url_as_it_wants_it(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    assert opencode.base_url("anthropic") is None
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://aura.test/api/autopilot/llm/anthropic/")
    assert opencode.base_url("anthropic") == "https://aura.test/api/autopilot/llm/anthropic/v1"
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.test/v1")
    assert opencode.base_url("openai") == "https://proxy.test/v1"


class Plugin:
    """Enough of a link for run_prompt: what it was sent."""

    def __init__(self):
        self.hello = {"project": "Farm"}
        self.auth_token, self.mode = "aura-session", None
        self.sent = []

    def send(self, frame):
        self.sent.append(frame)

    def status(self, text):
        self.sent.append({"type": "status", "text": text})


def test_without_aura_a_run_starts_none(monkeypatch):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    assert not aura.enabled()
    assert cli.kind_of("Verify that x") == "verify" and cli.kind_of("Explore the game for bugs") == "explore"
    assert cli.kind_of("Sell three crops") == "goal"


def test_without_aura_a_run_never_asks_aura_and_plays_on_the_users_own_keys(monkeypatch, tmp_path):
    # (the open-source release, or anyone with their own model keys: Aura never sees the run, so never bills it)
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "the-users-own")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "the-users-anthropic")
    for name in ("TYPESAFE_BASE_URL", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)

    def no_aura(*a, **k):
        raise AssertionError("a run without Aura called Aura")

    monkeypatch.setattr(cli.aura.requests, "Session", no_aura)
    monkeypatch.setattr(cli.aura.requests, "get", no_aura)
    monkeypatch.setattr(cli.aura.requests, "post", no_aura)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    keys = []

    def implement(*a, **k):
        keys.append((os.environ.get("TYPESAFE_API_KEY"), os.environ.get("ANTHROPIC_API_KEY"),
                     os.environ.get("TYPESAFE_BASE_URL"), os.environ.get("ANTHROPIC_BASE_URL")))
        return {"outcome": "achieved", "summary": "", "evidence": []}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))
    for prompt in ("Verify that the gate opens", "Explore the game for bugs", "Sell three crops"):
        cli.run_prompt(Plugin(), prompt)
    assert keys == [("the-users-own", "the-users-anthropic", None, None)] * 3


def test_an_exploration_gets_its_minutes_and_the_game_closes_before_the_result(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    asked = []

    def implement(game, project, prompt, **k):
        asked.append((prompt, k.get("play_seconds"), k.get("timeout")))
        return {"outcome": "explored", "summary": "", "evidence": []}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))

    class Editor(Plugin):
        def request(self, op, args=None, timeout=None):
            self.sent.append({"type": "request", "op": op, "args": args})
            return {"running": False}

    run = {"kind": "explore", "minutes": 2, "brief": "the farm"}
    assert cli.play_minutes(run) == 2 and cli.play_minutes({"kind": "explore"}) == 10
    assert cli.play_minutes({"kind": "goal", "minutes": 2}) is None
    prompt = cli.prompt_of(run)
    assert prompt == "Explore the game for bugs: the farm (2 minutes of play)"
    link = Editor()
    link.hello = {"project": "Farm", "share": False, "host": "editor"}
    cli.run_prompt(link, prompt, kind="explore", play_minutes=cli.play_minutes(run))
    assert asked == [(prompt, 120, cli.default_timeout())]
    # Every harness has run: the game closes (the editor's play session ends), then the result is sent
    kinds = [(f["type"], f.get("op"), f.get("args")) for f in link.sent if f["type"] in ("request", "result")]
    assert kinds == [("request", "session", {"action": "stop"}), ("result", None, None)]
    # A long exploration's budget leaves time to read the game before and report after
    cli.run_prompt(Editor(), prompt, kind="explore", play_minutes=60)
    assert asked[-1][1:] == (3600, 3600 + cli.PAST_PLAY_SECONDS)
    # Other runs have no minutes of play; a game run on its own (no editor) stays open
    link = Editor()
    link.hello = {"project": "Farm", "share": False, "host": "game"}
    cli.run_prompt(link, "Sell three crops")
    assert asked[-1][1:] == (None, None) and not [f for f in link.sent if f["type"] == "request"]


def test_a_run_gets_the_time_limit_its_start_frame_asks_for(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.delenv("AUTOPILOT_TIMEOUT", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    asked = []

    def implement(game, project, prompt, **k):
        asked.append((k.get("play_seconds"), k.get("timeout")))
        return {"outcome": "achieved", "summary": "", "evidence": []}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))
    # The Settings page's time limit, in minutes (none, or one that isn't a number: the agent service's own)
    assert cli.time_limit({"kind": "verify", "time_limit_minutes": 45}) == 45 * 60
    assert cli.time_limit({"kind": "goal", "time_limit_minutes": "90"}) == 90 * 60
    assert cli.time_limit({"kind": "goal"}) is None and cli.time_limit(None) is None
    assert cli.time_limit({"time_limit_minutes": "soon"}) is None and cli.time_limit({"time_limit_minutes": 0}) is None
    # (kept to what a run may ask for)
    assert cli.time_limit({"time_limit_minutes": 0.2}) == 60
    assert cli.time_limit({"time_limit_minutes": 10 ** 6}) == 36000
    link = Plugin()
    link.hello = {"project": "Farm", "share": False, "host": "game"}
    cli.run_prompt(link, "Sell three crops", timeout=cli.time_limit({"time_limit_minutes": 45}))
    assert asked[-1] == (None, 45 * 60)
    # An exploration gets its minutes of play and 15 more, or the time limit when that is longer
    cli.run_prompt(link, "Explore the game", kind="explore", play_minutes=10, timeout=5 * 60)
    assert asked[-1] == (600, 600 + cli.PAST_PLAY_SECONDS)
    cli.run_prompt(link, "Explore the game", kind="explore", play_minutes=10, timeout=120 * 60)
    assert asked[-1] == (600, 120 * 60)


def test_a_run_of_the_users_own_words_plays_the_kind_jev_reads(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.delenv("AUTOPILOT_TIMEOUT", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    read = {}
    monkeypatch.setattr(cli, "classify", lambda prompt, client=None: read[prompt])
    asked = []

    def implement(game, project, prompt, **k):
        asked.append((prompt, k.get("play_seconds"), k.get("timeout")))
        return {"outcome": "explored", "summary": "", "evidence": []}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))
    words = "Lvl_HordeArea test this game and find all the bugs with animation"
    read[words] = ("explore", True)
    # The composer's words, kind and all (docs/protocol.md, Runs): its Time limit is an exploration's minutes of play
    run = {"kind": "auto", "prompt": words, "time_limit_minutes": 20, "design_brief": "Hordes come every 2 minutes"}
    assert cli.prompt_of(run) == words and cli.explore_minutes(run) == 20 and cli.play_minutes(run) is None
    assert cli.explore_minutes({"kind": "goal", "time_limit_minutes": 20}) is None
    link = Plugin()
    link.hello = {"project": "Farm", "share": False, "host": "game"}
    cli.run_prompt(link, words, timeout=cli.time_limit(run), explore_minutes=cli.explore_minutes(run),
                   design_brief=run["design_brief"])
    assert asked[-1] == (f"Test the game: {words} (20 minutes of play)\nDesign brief: Hordes come every 2 minutes",
                         1200, 1200 + cli.PAST_PLAY_SECONDS)
    # The plugin is told the kind Jev read before the run plays, and the result is a test's
    told = [f for f in link.sent if f["type"] == "run_kind"]
    assert told == [{"type": "run_kind", "kind": "explore", "tested": True}]
    assert link.sent[-1]["result"]["tested"] is True
    # The same Time limit is a goal's whole budget
    read["Reach the test chamber"] = ("goal", False)
    link = Plugin()
    link.hello = {"project": "Farm", "share": False, "host": "game"}
    cli.run_prompt(link, "Reach the test chamber", timeout=cli.time_limit(run),
                   explore_minutes=cli.explore_minutes(run))
    assert asked[-1] == ("Reach the test chamber", None, 1200)
    assert [f for f in link.sent if f["type"] == "run_kind"] == [{"type": "run_kind", "kind": "goal", "tested": False}]
    assert "tested" not in link.sent[-1]["result"]


def test_the_default_time_limit_is_read_at_each_run(monkeypatch):
    from autopilot.agents import session

    monkeypatch.delenv("AUTOPILOT_TIMEOUT", raising=False)
    assert session.default_timeout() == session.TIMEOUT == 30 * 60
    # autopilot.env is loaded before every run, after the agent service started: what it says now counts
    monkeypatch.setenv("AUTOPILOT_TIMEOUT", "3600")
    assert session.default_timeout() == 3600
    for wrong in ("an hour", "-5", "0"):
        monkeypatch.setenv("AUTOPILOT_TIMEOUT", wrong)
        assert session.default_timeout() == session.TIMEOUT


def test_a_run_ends_saying_what_it_added_to_the_memory(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    asked = []

    def implement(game, project, prompt, **k):
        asked.append(prompt)
        os.makedirs(cli.codexmod.project_dir("Farm"), exist_ok=True)
        with open(os.path.join(cli.codexmod.project_dir("Farm"), "notes.md"), "w") as f:
            f.write("The gate opens with E")
        return {"outcome": "CONFIRMED", "summary": "", "evidence": []}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))
    link = Plugin()
    link.hello = {"project": "Farm", "share": False}
    cli.run_prompt(link, "Can the gate be opened?", kind="verify")
    assert asked == ["Verify: Can the gate be opened?"]  # (the agent reads it as a claim)
    statuses = [f.get("text") for f in link.sent if f["type"] == "status"]
    result = link.sent[-1]["result"]
    assert statuses[-1] == cli.SAVING_MEMORY and link.sent[-1]["type"] == "result"
    assert result["memory"] == {"updated": True, "notes": True, "lib": False}
    assert result["claim"] == "Can the gate be opened?" and "recording" not in result  # (the plugin can't capture)
    assert result["no_recording"].startswith("the game can't be recorded here")  # (and the report says why)
    # Nothing new learned: no status, and the result says so
    link = Plugin()
    link.hello = {"project": "Farm", "share": False}
    cli.run_prompt(link, "Can the gate be opened?", kind="verify")
    assert cli.SAVING_MEMORY not in [f.get("text") for f in link.sent if f["type"] == "status"]
    assert link.sent[-1]["result"]["memory"]["updated"] is False


def test_a_goal_worded_as_a_claim_gets_a_goals_result(monkeypatch, tmp_path):
    # Aura's run_playtest asks for a goal ("start" frame kind "goal") in words a claim would use; the agent may report
    # a verdict, and the result is still a goal's (Aura reads `reached` and `notes` from a goal run's result)
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    report = {"outcome": "CONFIRMED", "summary": "Jev walked and jumped as the stock character.", "evidence": ["e"]}
    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=lambda *a, **k: report))
    link = Plugin()
    link.hello = {"project": "Farm", "share": False}
    goal = "Confirm the player spawns as the stock character and can jump"
    assert cli.run_prompt(link, goal, kind="goal") == 0
    result = link.sent[-1]["result"]
    assert result["kind"] == "goal" and result["reached"] and result["goal"] == goal
    assert result["notes"] == ["The agent walked and jumped as the stock character.", "e"]
    # a goal run that fails is a goal not reached, with why
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the game closed")))
    link = Plugin()
    link.hello = {"project": "Farm", "run": {"kind": "goal", "goal": goal}}
    link.current = link
    link.next_message = lambda timeout=None: (_ for _ in ()).throw(KeyboardInterrupt)
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
    for _ in range(100):  # (the run goes in its own thread)
        if any(f["type"] == "result" for f in link.sent):
            break
        time.sleep(0.02)
    result = next(f["result"] for f in link.sent if f["type"] == "result")
    assert result["kind"] == "goal" and not result["reached"] and result["notes"] == ["The run failed: the game closed"]


def test_aura_flag_uses_auras_own_server_unless_another_is_set(monkeypatch):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    aura.use_default()
    assert aura.api_url() == aura.DEFAULT_URL
    monkeypatch.setenv("AUTOPILOT_AURA_URL", "https://staging.aura.test")
    aura.use_default()
    assert aura.api_url() == "https://staging.aura.test"


def test_a_chosen_aura_server_is_used_without_choosing_aura(monkeypatch):
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setenv("AUTOPILOT_AURA_SERVER", "https://preview.aura.test/")
    assert not aura.enabled() and aura.default_url() == "https://preview.aura.test"
    aura.use_default()
    assert aura.api_url() == "https://preview.aura.test"
    from autopilot import training

    monkeypatch.delenv("AUTOPILOT_TRAINING_URL", raising=False)
    assert training.endpoint() == "https://preview.aura.test/api/autopilot/training"


def test_the_serve_loop_takes_the_trace_from_the_start_frames_run(monkeypatch):
    asked = []
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: asked.append(k))
    link = Plugin()
    trace = {"thread_id": "t1", "tool_call_id": "c1", "tool": "run_playtest"}
    link.hello = {"project": "Farm", "run": {"kind": "goal", "goal": "Open the gate", "trace": trace}}
    link.current = link
    link.next_message = lambda timeout=None: (_ for _ in ()).throw(KeyboardInterrupt)
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
    for _ in range(100):  # (the run goes in its own thread)
        if asked:
            break
        time.sleep(0.02)
    assert asked and asked[0]["trace"] == trace and asked[0]["kind"] == "goal"


def test_the_serve_loop_passes_a_steers_mode_on_and_a_frame_without_one_is_a_hint(monkeypatch):
    steerings = []
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: steerings.append(k["steering"]) or time.sleep(2))
    link = Plugin()
    link.hello = {"project": "Farm", "run": {"kind": "goal", "goal": "Open the gate"}}
    link.current = link
    frames = [{"type": "steer", "text": "the gate's lever is behind the barn"},  # (an older plugin: no mode)
              {"type": "steer", "text": "stop, try the barn door", "mode": "redirect"},
              {"type": "steer", "text": "look up", "mode": "nonsense"}]

    def next_message(timeout=None):
        for _ in range(100):  # (the run goes in its own thread)
            if steerings:
                break
            time.sleep(0.02)
        if frames:
            return frames.pop(0)
        raise KeyboardInterrupt

    link.next_message = next_message
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
    assert steerings[0].take() == [("the gate's lever is behind the barn", "hint"),
                                   ("stop, try the barn door", "redirect"), ("look up", "hint")]
    said = [f["text"] for f in link.sent if f.get("type") == "status"]
    assert "Hint: the gate's lever is behind the barn" in said and "Redirecting: stop, try the barn door" in said
    assert "steer_mode" in bridge.BRAIN_FEATURES


def picked_model_aura(agent):
    """Aura answering a run that asked for a model with the agent that plays it (`agent`), and an OpenRouter and an
    OpenAI relay beside its own two."""
    return FakeAura(Answer(200, {
        "run_id": "r_1", "token": "grt1.run-token", "expires_at": "",
        "relay": {"anthropic": "https://aura.test/api/autopilot/llm/anthropic",
                  "typesafe": "https://aura.test/api/autopilot/llm/typesafe",
                  "openai": "https://aura.test/api/autopilot/llm/openai/v1",
                  "openrouter": "https://aura.test/api/autopilot/llm/openrouter/v1"},
        "finish": "https://aura.test/api/autopilot/runs/finish",
        **({"agent": agent} if agent else {})}))


def test_only_an_agent_this_brain_can_play_through_auras_relay_is_taken():
    relay = {"anthropic": "a", "typesafe": "t", "openrouter": "o"}
    assert aura.agent_of({"name": "opencode", "provider": "openrouter", "model": " x/y "}, relay) == {
        "name": "opencode", "provider": "openrouter", "model": "x/y"}
    assert aura.agent_of({"name": "opencode", "provider": "openai", "model": "gpt"}, relay) is None  # (no relay)
    assert aura.agent_of({"name": "opencode", "provider": "google", "model": "g"}, {**relay, "google": "g"})
    assert aura.agent_of({"name": "opencode", "provider": "mistral", "model": "m"}, {**relay, "mistral": "m"}) is None
    assert aura.agent_of({"name": "claude", "provider": "openrouter", "model": "x"}, relay) is None
    assert aura.agent_of({"name": "codex", "provider": "openai", "model": "gpt"}, {**relay, "openai": "o"})
    assert aura.agent_of({"name": "aider", "provider": "openai", "model": "gpt"}, {**relay, "openai": "o"}) is None
    assert aura.agent_of({"name": "claude", "provider": "anthropic", "model": ""}, relay) is None
    assert aura.agent_of("opencode", relay) is None and aura.agent_of(None, relay) is None
    assert aura.model_of("x" * 300) == "x" * aura.MAX_MODEL and aura.model_of(7) is None


class GoingOnAura(FakeAura):
    """Aura with POST /api/autopilot/runs/free: `free` answers it (the free part's token and agent by default)."""

    def __init__(self, free=None, start=None):
        super().__init__(start or picked_model_aura(None).start)
        self.free = free or Answer(200, {"token": "grt1.free-token", "cap_usd": 2, "agent": {
            "name": "opencode", "provider": "openrouter", "model": "deepseek/deepseek-v4-pro", "required": True}})

    def post(self, url, json=None, headers=None, timeout=None):
        if url.endswith("/api/autopilot/runs/free"):
            self.calls.append((url, json, headers))
            return self.free
        return super().post(url, json=json, headers=headers, timeout=timeout)


def run_going_on(monkeypatch, tmp_path, http, first):
    """run_prompt through `http`, its first agent ending with `first`, the next one achieving; what each agent saw."""
    monkeypatch.setattr(aura, "bun_ready", lambda: True)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli.aura.requests, "Session", lambda: http)
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    seen = []

    def implement(game, project, asked, run_id=None, describer=None, timeout=None, **k):
        run_dir = tmp_path / project / "runs" / run_id
        seen.append({"agent": os.environ.get("AUTOPILOT_OPENCODE_PROVIDER") and "opencode" or "claude",
                     "key": os.environ.get("TYPESAFE_API_KEY"), "asked": asked, "timeout": timeout,
                     "describer": describer.provider, "proxied": os.environ.get("OPENROUTER_BASE_URL"),
                     "seen_by": describer.route and {"root": describer.route[1], "key": describer.route[2],
                                                     "model": describer.route[3], "named": describer.named},
                     "going_on": (run_dir / "going_on.json").exists()})
        run_dir.mkdir(parents=True, exist_ok=True)
        if len(seen) == 1:
            time.sleep(0.05)  # (the first agent takes some of the run's time: Windows' clock would see none go by)
        return dict(first) if len(seen) == 1 else {"outcome": "achieved", "summary": "The gate is open.",
                                                   "evidence": [], "episodes": 3, "seconds": 40}

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(
        implement=implement, current_provider=opencode.current_provider))
    link = Plugin()
    cli.run_prompt(link, "Open the gate", kind="goal")
    return seen, link


CUT_OFF = {"outcome": "not_achieved", "summary": "No report (the agent ended without one). Last words: API Error: 402",
           "evidence": [], "episodes": 2, "seconds": 120, "stopped": None}


def test_a_run_goes_on_only_when_its_agent_stopped_by_itself(through_aura, monkeypatch, tmp_path):
    for first in ({"outcome": "achieved", "summary": "Done.", "evidence": []},  # (it reported)
                  dict(CUT_OFF, stopped="stopped"),  # (the user stopped it)
                  dict(CUT_OFF, stopped="timed out"),  # (out of its time)
                  dict(CUT_OFF, outcome="explored")):  # (its minutes of play were up)
        http = GoingOnAura()
        seen, _ = run_going_on(monkeypatch, tmp_path, http, first)
        assert len(seen) == 1 and not any(c[0].endswith("/runs/free") for c in http.calls)
    http = GoingOnAura(Answer(409, {"code": "NOT_AT_LIMIT"}))  # (Aura says it wasn't its credits)
    seen, link = run_going_on(monkeypatch, tmp_path, http, CUT_OFF)
    assert len(seen) == 1 and [f for f in link.sent if f["type"] == "result"][-1]["result"]["reached"] is False


def test_the_serve_loop_takes_the_model_from_the_start_frames_run(monkeypatch):
    asked = []
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: asked.append(k))
    link = Plugin()
    link.hello = {"project": "Farm", "run": {"kind": "goal", "goal": "Open the gate", "model": "auto",
                                             "disable_premium_models": True}}
    link.current = link
    link.next_message = lambda timeout=None: (_ for _ in ()).throw(KeyboardInterrupt)
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
    for _ in range(100):  # (the run goes in its own thread)
        if asked:
            break
        time.sleep(0.02)
    assert asked and asked[0]["aura_model"] == "auto" and asked[0]["disable_premium_models"] is True


def test_the_serve_loop_takes_the_thinking_level_from_the_start_frames_run(monkeypatch):
    asked = []
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: asked.append(k))
    link = Plugin()
    link.hello = {"project": "Farm", "run": {"kind": "goal", "goal": "Open the gate", "model": "opus-5.5",
                                             "thinking_level": "xhigh"}}
    link.current = link
    link.next_message = lambda timeout=None: (_ for _ in ()).throw(KeyboardInterrupt)
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
    for _ in range(100):  # (the run goes in its own thread)
        if asked:
            break
        time.sleep(0.02)
    assert asked and asked[0]["thinking_level"] == "xhigh"


def test_the_start_frames_research_choice_reaches_the_runs_reading(monkeypatch):
    """The run's `research` (the Research agent switch) goes from the start frame to run_prompt (a bool only)."""
    asked = []
    monkeypatch.setattr(cli, "run_prompt", lambda *a, **k: asked.append(k))
    monkeypatch.setattr(cli, "send_memory_state", lambda *a, **k: None)
    monkeypatch.setattr(cli.account, "send_state", lambda *a, **k: None)
    for chosen, passed in ((False, False), (True, True), ("yes", None), (None, None)):
        link = Plugin()
        run = {"kind": "goal", "goal": "Open the gate"}
        if chosen is not None:
            run["research"] = chosen
        link.hello = {"project": "Farm", "research": True, "run": run}
        link.current = link
        link.next_message = lambda timeout=None: (_ for _ in ()).throw(KeyboardInterrupt)
        asked.clear()
        with pytest.raises(KeyboardInterrupt):
            cli.cmd_serve(link, types.SimpleNamespace(path=None, model=None))
        for _ in range(100):  # (the run goes in its own thread)
            if asked:
                break
            time.sleep(0.02)
        assert asked and asked[0]["research"] is passed


# -- the model that describes the run's frames (its answer's `vision`) ------------------------------------------------

def test_only_a_vision_model_auras_relay_has_is_taken():
    relay = {"anthropic": "a", "typesafe": "t", "openrouter": "o", "google": "g"}
    assert aura.vision_of({"provider": "google", "model": " gemini-3.1-flash-lite "}, relay) == {
        "provider": "google", "model": "gemini-3.1-flash-lite"}
    assert aura.vision_of({"provider": "anthropic", "model": "claude-sonnet-5-5"}, relay)["model"] == \
        "claude-sonnet-5-5"
    assert aura.vision_of({"provider": "openai", "model": "gpt-6-mini"}, relay) is None  # (no relay for it)
    assert aura.vision_of({"provider": "deepseek", "model": "d"}, {**relay, "deepseek": "d"}) is None
    for bad in (None, "google", [], {}, {"provider": "google"}, {"provider": "google", "model": "  "},
                {"provider": "google", "model": 7}, {"provider": 3, "model": "m"}, {"model": "gemini"}):
        assert aura.vision_of(bad, relay) is None
    assert aura.vision_of({"provider": "google", "model": "g"}, None) is None


# -- report.json gets the run's recordings ---------------------------------------------------------------------------

AGENTS_REPORT = {"outcome": "achieved", "summary": "Reached the gate", "evidence": ["at the gate"], "episode": 1,
                 "run": "set by the run", "seconds": 12.5}


def run_with_recordings(monkeypatch, tmp_path, recording, others=(), missing=None, no_recording=None, write=True,
                        written=None, hello=None):
    """run_prompt with an agent that writes report.json where the real one does (session.finish: the run's folder),
    and a recording as RunTelemetry gives it once stopped: recording(run_dir) is player 1's (None: no video),
    others(run_dir) the other players', missing {player: why}. written: report.json's text instead of the agent's
    report. (report.json as the run left it, or None when there is none; the result frame; the run's folder)"""
    monkeypatch.delenv("AUTOPILOT_AURA_URL", raising=False)
    monkeypatch.setattr(cli.codexmod, "MEMORY", str(tmp_path))
    monkeypatch.setattr(cli, "prepare", lambda link, *a, **k: ("Farm", object()))
    monkeypatch.setattr(cli.runtime, "jev_client", lambda: None)
    box = {}

    def implement(game, project, prompt, run_id=None, **k):
        box["run_dir"] = run_dir = os.path.join(cli.codexmod.project_dir(project), "runs", run_id)
        if write:
            os.makedirs(run_dir, exist_ok=True)
            with open(os.path.join(run_dir, "report.json"), "w", encoding="utf-8") as f:
                f.write(written if written is not None else json.dumps(AGENTS_REPORT, indent=1))
        return dict(AGENTS_REPORT)

    monkeypatch.setattr(cli.agents, "select", lambda name=None: types.SimpleNamespace(implement=implement))
    tel = cli.telemetry.RunTelemetry
    monkeypatch.setattr(tel, "recording", lambda self, episode=None: recording(self.run_dir) if recording else None)
    monkeypatch.setattr(tel, "players_recordings", lambda self, episode: list(others(self.run_dir)) if others else [])
    monkeypatch.setattr(tel, "players_missing", lambda self, episode: dict(missing or {}))
    monkeypatch.setattr(tel, "no_recording", lambda self: None if recording else no_recording)
    link = Plugin()
    link.hello = hello or {"project": "Farm", "share": False}
    cli.run_prompt(link, "Reach the gate", kind="goal")
    path = os.path.join(box["run_dir"], "report.json")
    kept = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        try:
            kept = json.loads(text)
        except ValueError:
            kept = text
    return kept, link.sent[-1]["result"], box["run_dir"]


def video(n, player=1, folder="media"):
    """A video as media.Recorder.shown gives it: its path is absolute, in the run's folder."""
    suffix = "" if player == 1 else f"-p{player}"
    return lambda run_dir: {"video": os.path.join(run_dir, *folder.split("/"), f"recording-{n}{suffix}.mp4"),
                            "seconds": 9.5, "episode": n}


def test_report_json_lists_every_players_recording(monkeypatch, tmp_path):
    def others(run_dir):
        return [{"player": 2, **video(1, 2, "telemetry/media")(run_dir)},
                {"player": 3, **video(1, 3, "telemetry/media")(run_dir)}]

    kept, result, run_dir = run_with_recordings(monkeypatch, tmp_path, video(1, folder="telemetry/media"), others,
                                                hello={"project": "Farm"})  # (a shared run: telemetry/media/)
    # Paths relative to the run's folder, with "/": report.json is synced and shared, the user's home isn't in it
    assert kept["recording"] == {"video": "telemetry/media/recording-1.mp4", "seconds": 9.5, "episode": 1}
    assert kept["recordings"] == [
        {"player": 1, "video": "telemetry/media/recording-1.mp4", "seconds": 9.5, "episode": 1},
        {"player": 2, "video": "telemetry/media/recording-1-p2.mp4", "seconds": 9.5, "episode": 1},
        {"player": 3, "video": "telemetry/media/recording-1-p3.mp4", "seconds": 9.5, "episode": 1}]
    assert "no_recording" not in kept and "alerts" not in kept
    assert {k: kept[k] for k in AGENTS_REPORT} == AGENTS_REPORT  # (every key it had, as it was)
    # The result the plugin gets keeps its absolute paths: player 1's `recording`, and every player's `recordings`
    assert result["recording"]["video"] == os.path.join(run_dir, "telemetry", "media", "recording-1.mp4")
    assert [r["player"] for r in result["recordings"]] == [1, 2, 3]
    assert result["recordings"][1]["video"] == os.path.join(run_dir, "telemetry", "media", "recording-1-p2.mp4")


def test_report_json_says_which_player_was_not_recorded(monkeypatch, tmp_path):
    why = "the plugin sent no picture of player 2 (a plugin that records player 1 only: an older Unreal plugin)"
    kept, result, _ = run_with_recordings(monkeypatch, tmp_path, video(1), missing={2: why})
    assert kept["recordings"] == [{"player": 1, "video": "media/recording-1.mp4", "seconds": 9.5, "episode": 1}]
    assert kept["alerts"][-1] == f"Player 2's view wasn't recorded: {why}."
    assert kept["alerts"] == result["alerts"]  # (the same alerts the result has)


def test_a_single_player_report_json_gets_only_player_ones_recording(monkeypatch, tmp_path):
    kept, result, _ = run_with_recordings(monkeypatch, tmp_path, video(2))
    assert kept["recording"] == {"video": "media/recording-2.mp4", "seconds": 9.5, "episode": 2}
    assert "recordings" not in kept and "recordings" not in result and "no_recording" not in kept
    # A run with no video says why, as the result does
    kept, result, _ = run_with_recordings(monkeypatch, tmp_path, None, no_recording="no picture came from the game")
    assert kept["no_recording"] == result["no_recording"] == "no picture came from the game"
    assert "recording" not in kept and "recordings" not in kept


def no_absolute_path(value, *roots):
    """Every string in a report.json value, checked: none names one of these folders or starts at the disk's root."""
    if isinstance(value, dict):
        return all(no_absolute_path(v, *roots) for v in value.values())
    if isinstance(value, list):
        return all(no_absolute_path(v, *roots) for v in value)
    if not isinstance(value, str):
        return True
    return not os.path.isabs(value) and not any(r in value for r in roots)


def test_report_json_has_no_absolute_path_when_the_video_could_not_be_made(monkeypatch, tmp_path):
    """A run whose encoder fails says where its pictures are (media.Clip.problem): the result frame (the plugin, on
    this machine) with the full path, report.json (synced to Aura) relative to the run's folder."""
    import base64

    from test_telemetry import CaptureLink, jpeg

    from autopilot import media

    def no_encoder(*a, **k):
        raise RuntimeError("no H.264 encoder")

    monkeypatch.setattr(media, "Encoder", no_encoder)
    run_dir = str(tmp_path / "runs" / "r1")
    link = CaptureLink({"project": "Farm", "features": ["media"]})
    now = time.time() - 60
    with media.Recorder(link, run_dir) as rec:
        rec.begin(1)
        for n in range(2):
            for listener in list(link.frame_listeners):
                listener({"type": "frame", "n": n, "t": n, "wall": now + n * 0.2, "width": 64, "height": 48,
                          "jpeg": base64.b64encode(jpeg()).decode()})
        rec.end(1)
    missing = rec.missing()
    assert os.path.join(run_dir, "media", "frames-1") in missing  # (the result frame's, as before)
    with open(os.path.join(run_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(AGENTS_REPORT, f)
    cli.keep_in_report(run_dir, None, None, missing, dict(AGENTS_REPORT))
    with open(os.path.join(run_dir, "report.json"), encoding="utf-8") as f:
        kept = json.load(f)
    assert kept["no_recording"].endswith("its pictures are in media/frames-1")
    assert no_absolute_path(kept, run_dir, str(tmp_path))


def test_report_json_alerts_name_no_home_folder(monkeypatch, tmp_path):
    """Another player's alert (media.Recorder.players_missing) carries the same why: in report.json a path in the run's
    folder is made relative to it, and any other path in the home folder starts at ~."""
    home = tmp_path / "Users" / "someone"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # (Windows takes ~ from it, not HOME)
    run_dir = str(home / ".autopilot" / "Farm" / "runs" / "r1")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(AGENTS_REPORT, f)
    pictures = os.path.join(run_dir, "media", "frames-1-p2")
    elsewhere = os.path.join(str(home), "Games", "Farm", "Saved")
    report = dict(AGENTS_REPORT, alerts=[
        f"Player 2's view wasn't recorded: the video couldn't be made (RuntimeError: x): its pictures are in "
        f"{pictures}.", f"The game's log is in {elsewhere}, see there.", "Nothing to change in this one."])
    shown = {"video": os.path.join(run_dir, "media", "recording-1.mp4"), "seconds": 9.5, "episode": 1}
    cli.keep_in_report(run_dir, shown, [{"player": 1, **shown}], None, report)
    with open(os.path.join(run_dir, "report.json"), encoding="utf-8") as f:
        kept = json.load(f)
    # A run-folder path is always written with "/" (portable); the rest keeps the system's separator after ~
    # (~/Games/Farm/Saved here, ~\Games\Farm\Saved on Windows)
    assert kept["alerts"] == [
        "Player 2's view wasn't recorded: the video couldn't be made (RuntimeError: x): its pictures are in "
        "media/frames-1-p2.", f"The game's log is in {os.path.join('~', 'Games', 'Farm', 'Saved')}, see there.",
        "Nothing to change in this one."]
    if os.sep == "/":
        assert "~/Games/Farm/Saved" in kept["alerts"][1]  # (exact on macOS and Linux)
    assert kept["recording"]["video"] == "media/recording-1.mp4"
    assert no_absolute_path(kept, run_dir, str(home))
    assert report["alerts"][0].endswith(f"{pictures}.")  # (the result's own alerts keep the full path)


def test_report_json_is_left_alone_when_it_is_missing_or_broken(monkeypatch, tmp_path):
    kept, result, _ = run_with_recordings(monkeypatch, tmp_path, video(1), write=False)
    assert kept is None  # (none is made)
    assert result["recording"]["episode"] == 1
    kept, broken, _ = run_with_recordings(monkeypatch, tmp_path, video(1), written="{not json")
    assert kept == "{not json"  # (left as it was)
    # (the run's result the same, but for the run's folder in the video's path: each run has its own)
    assert dict(broken, recording=None) == dict(result, recording=None)
    assert broken["recording"]["video"].endswith(os.path.join("media", "recording-1.mp4"))

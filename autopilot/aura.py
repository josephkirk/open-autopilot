"""Compatibility helpers retained for local agent selection; Aura authentication is disabled."""

import json
import os
import time

import requests

DEFAULT_URL = "https://app.tryaura.dev"  # Aura's server, for --aura
# The Aura client's local API, in the order Aura itself tries it: the port it published (AUTOPILOT_AURA_CLIENT_PORT, or
# Aura's plugin's aura_client_port.txt), the installed client's, a development client's
CLIENT_PORTS = (41200, 3002)
CLIENT_TIMEOUT = 3.0  # seconds for one port to answer
START_TIMEOUT = 60.0  # seconds for Aura to start a run (it checks the plan and credits)
FINISH_TRIES = 3
PLAYTEST, AURA_VERIFICATION = "playtest", "aura_verification"
AGENT = "claude"  # a run through Aura's agent (Claude Code) unless Aura names another, whatever AUTOPILOT_AGENT says
# The agents Aura may name for a run (its answer's `agent`), and the providers each plays through Aura's relay for
AGENTS = ("claude", "codex", "opencode")
OPENCODE_PROVIDERS = ("openai", "openrouter", "google")
CODEX_PROVIDERS = ("openai",)
# The providers Aura may name a frame-describing model on (its answer's `vision`)
VISION_PROVIDERS = ("anthropic", "openai", "openrouter", "google")
MAX_MODEL = 128  # characters of the model asked for, at most
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # the levels Aura may name for the agent (its answer's `effort`)
# Where a brain run for Aura says it listens (bridge.brain_file): what the plugins' Use with Aura reads
BRAIN_FILE = "aura-brain.json"
KINDS = ("verify", "explore", "goal")
# The model settings a run replaces while it plays (and puts back after): every key variable OpenCode may read for a
# provider is the run token's (agents/opencode.py PROVIDER_KEYS), so none of the user's own is used instead
RUN_ENV = ("TYPESAFE_BASE_URL", "TYPESAFE_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
           "ANTHROPIC_OAUTH_TOKEN", "AUTOPILOT_MODEL", "AUTOPILOT_EFFORT", "AUTOPILOT_OPENCODE_PROVIDER",
           "OPENAI_BASE_URL", "OPENAI_API_KEY", "CODEX_API_KEY", "OPENROUTER_BASE_URL", "OPENROUTER_API_KEY",
           "GOOGLE_BASE_URL", "GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY", "GOOGLE_API_KEY")


def api_url():
    """Aura's API (AUTOPILOT_AURA_URL) without a trailing slash, or "" when runs aren't through Aura."""
    return (os.environ.get("AUTOPILOT_AURA_URL") or "").strip().rstrip("/")


def enabled():
    # Local decision and coding agents do not use Aura, even with old environment settings.
    return False


_app = False  # this Autopilot is the one the Aura app started (mark_app)


def mark_app(started_by_app):
    """At start: whether this Autopilot is the Aura app's (AUTOPILOT_AURA_URL set for it, not --aura), the one plugins
    set to Use with Aura reach, rather than the user's own agent service (which may run through Aura too)."""
    global _app
    _app = bool(started_by_app)


def from_app():
    """Whether this Autopilot is the Aura app's (mark_app)."""
    return _app


def default_url():
    """The Aura server runs go through when Aura is chosen (--aura, the first-run setup): Aura's own, unless
    AUTOPILOT_AURA_SERVER names another (a staging or preview one). Unlike AUTOPILOT_AURA_URL, it doesn't choose
    Aura."""
    return (os.environ.get("AUTOPILOT_AURA_SERVER") or "").strip().rstrip("/") or DEFAULT_URL


def use_default():
    """--aura: runs go through Aura (default_url()), unless AUTOPILOT_AURA_URL names a server already."""
    if not api_url():
        os.environ["AUTOPILOT_AURA_URL"] = default_url()


class Refused(Exception):
    """Aura won't start the run: its HTTP status, code and message (for the user)."""

    def __init__(self, status, message, code=""):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


# -- the user's Aura session ----------------------------------------------------------------------------------------

def client_urls(project_path=None):
    """Where the Aura client may be listening on this machine."""
    ports = []
    if os.environ.get("AUTOPILOT_AURA_CLIENT_PORT"):
        ports.append(os.environ["AUTOPILOT_AURA_CLIENT_PORT"].strip())
    if project_path:
        folder = project_path if os.path.isdir(project_path) else os.path.dirname(project_path)
        try:
            with open(os.path.join(folder, "Plugins", "Aura", "aura_client_port.txt"), encoding="utf-8") as f:
                ports.append(f.read().strip())
        except OSError:
            pass
    ports += [str(p) for p in CLIENT_PORTS]
    return list(dict.fromkeys(f"http://127.0.0.1:{p}" for p in ports if p.isdigit()))


def client_session(project_path=None, http=requests, timeout=CLIENT_TIMEOUT):
    """Local runs do not query Aura sessions."""
    return None, None


def session_tokens(link, project_path=None, http=requests, server=None):
    """Aura sessions are not used by local runs."""
    return iter(())


def session_token(link, project_path=None, http=requests):
    """The first session session_tokens would try. None: signed out."""
    return next(session_tokens(link, project_path, http), None)


def app_running(project_path=None, http=requests):
    """Whether the Aura app answers on this machine (signed in or not)."""
    return client_session(project_path, http)[0] is not None


# -- a run ----------------------------------------------------------------------------------------------------------

def _message(r):
    try:
        body = r.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return str(body.get("error") or body.get("message") or r.text[:300] or f"HTTP {r.status_code}"), \
        str(body.get("code") or "")


TRACE_FIELDS = ("thread_id", "tool_call_id", "tool")


def trace_of(trace):
    """A start frame's run "trace" as Aura takes it: its non-empty string fields (thread_id, tool_call_id, tool), at
    most 200 characters each; None when it has none. Aura only labels the run's analytics with it."""
    if not isinstance(trace, dict):
        return None
    kept = {k: trace[k].strip()[:200] for k in TRACE_FIELDS if isinstance(trace.get(k), str) and trace[k].strip()}
    return kept or None


def client_of(client):
    """The MCP client whose own agent works on a run (codex, claude-code), as Aura takes it: a plain name of at most 40
    characters, lowercase; None when there is none (an agent of Autopilot's plays the run)."""
    if not isinstance(client, str):
        return None
    client = client.strip().lower()
    return client if client and len(client) <= 40 and all(c.isalnum() or c in "._-" for c in client) else None


def model_of(model):
    """A start frame's run "model" as Aura takes it (the model picked in Aura's chat, as Aura's model picker names it:
    "opus-5.5", "deepseek-v4-pro", "auto"): stripped, at most MAX_MODEL characters; None when there is none."""
    if not isinstance(model, str) or not model.strip():
        return None
    return model.strip()[:MAX_MODEL]


def thinking_level_of(level):
    """A start frame's run "thinking_level" as Aura takes it (the level picked in Aura's chat, for its run "model"): one
    of EFFORTS, else None (Aura decides, as for a chat with none picked). Aura may answer with another: `effort`."""
    return level if level in EFFORTS else None


def agent_of(agent, relay):
    """Aura's answer's `agent` (the agent and model that play the model asked for: {name, provider, model, required?,
    effort?}) when it is one this brain can play through Aura's relay, else None (Claude Code on Autopilot's own model).
    required: no other may play the run (a run on the team's free allowance plays Aura's free-tier model alone);
    effort: how hard the model thinks (one of EFFORTS; absent: as session.effort says without Aura)."""
    if not isinstance(agent, dict):
        return None
    name, provider, model = agent.get("name"), agent.get("provider"), agent.get("model")
    if name not in AGENTS or not isinstance(model, str) or not model.strip() or not isinstance(provider, str):
        return None
    if name == "claude" and provider != "anthropic":
        return None
    if name != "claude" and (provider not in (CODEX_PROVIDERS if name == "codex" else OPENCODE_PROVIDERS)
                             or not (relay or {}).get(provider)):
        return None
    required = {"required": True} if agent.get("required") is True else {}
    effort = {"effort": agent["effort"]} if agent.get("effort") in EFFORTS else {}
    return {"name": name, "provider": provider, "model": model.strip(), **required, **effort}


def vision_of(vision, relay):
    """Aura's answer's `vision` (the model that describes the run's frames: {provider, model}) when Aura's relay has
    that provider, else None (Opus 5.5 through Aura's Anthropic relay, as before Aura named one)."""
    if not isinstance(vision, dict):
        return None
    provider, model = vision.get("provider"), vision.get("model")
    if provider not in VISION_PROVIDERS or not isinstance(model, str) or not model.strip():
        return None
    if not (relay or {}).get(provider):
        return None
    return {"provider": provider, "model": model.strip()}


def bun_ready():
    """Whether OpenCode can run here: it needs Bun (autopilot/agents/opencode.py)."""
    from .agents import opencode

    try:
        opencode.bun()
    except RuntimeError:
        return False
    return True


def codex_ready():
    """Whether Codex can run here: the codex extra (openai-codex and Codex itself) is installed."""
    try:
        import openai_codex  # noqa: F401
    except ImportError:
        return False
    return True


def playable(agent, say):
    """`agent` (agent_of's), or what plays its model on this machine instead: OpenCode for an OpenAI model when Codex
    isn't installed; None (Claude Code on Autopilot's own model, and the user is told why) when OpenCode would play
    and there is no Bun. A required agent that can't play here raises Refused (nothing else may play the run)."""
    if agent and agent["name"] == "codex" and not codex_ready():
        agent = dict(agent, name="opencode")
    if agent and agent["name"] == "opencode" and not bun_ready():
        if agent.get("required"):
            raise Refused(503, "Autopilot can't play this run here: Bun isn't installed on this machine. Run "
                          "Autopilot's installer again (or restart the Aura app), then start the run again.",
                          "AGENT_UNAVAILABLE")
        say(f"Playing with Claude instead of {agent['model']}: that model needs Bun, which isn't installed on this "
            "machine")
        return None
    return agent

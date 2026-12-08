"""Local agent configuration and account frames for editor plugins."""

import hashlib
import json
import os
import re
import threading
import time

import requests

from . import aura, bridge

PREFERENCES = "preferences.json"
USER_ENV = "autopilot.env"  # the BYOK keys (and settings) the first-run setup saved, for the agent service
_from_user_env = {}  # what load_user_settings last set from it
BILL_SECONDS = 60.0  # how long the period's bill is told as last asked before Aura is asked again
BILL_TIMEOUT = 10.0
# (with it, "credits": Aura's out-of-credits words for that server's account, None while it has credits or until known)
_bill = {"value": None, "at": 0.0, "server": None, "asking": False, "credits": None}
_bill_lock = threading.Lock()
# Aura's chat model list for the run box (GET /api/autopilot/models, autopilot/run_choice.py), kept for the account it
# was asked for (account_of) and shown to no other: asked again after MODELS_SECONDS, or MODELS_RETRY_SECONDS after
# Aura gave none (503, a timeout...); a list kept over such a failure is shown at most MODELS_KEEP_SECONDS after Aura
# gave it (a busy deploy rides through; a plan or flag changed since is not shown for long). A server without the route
# (404, an older Aura) is asked again only after MODELS_MISSING_SECONDS (the route may ship while this one runs)
MODELS_SECONDS = 600.0
MODELS_RETRY_SECONDS = 300.0
MODELS_KEEP_SECONDS = 1800.0
MODELS_MISSING_SECONDS = 6 * 3600.0
MODELS_TIMEOUT = 10.0
# Before a kept list is shown in an account frame, the Aura app on this machine is asked who is signed in (account_of):
# briefly, so a hung app never holds the serve loop for long, and once for the frames of a burst (the answer is reused
# APP_CHECK_SECONDS). An app that doesn't answer in time (it asks Supabase on every ask) keeps its last answer for that
# frame; one that is gone (nothing listens) is no one
APP_CHECK_TIMEOUT = 0.25
APP_CHECK_SECONDS = 1.0
_app_seen = {"fingerprint": None, "at": None}
_clock = time.time


def fresh_models():
    """The model list's state before Aura is asked: "value" the list (None: none), "who" the account it is for
    (account_of), "at" when Aura gave it; "asked_for" the account last asked for, again from "next"; "generation"
    raised by forget_models (an answer asked for before is dropped); "missing" the servers without the route, each
    with when Aura said so (_without_route)."""
    return {"value": None, "who": None, "at": 0.0, "asked_for": None, "next": 0.0, "asking": False, "generation": 0,
            "missing": {}}


_models = fresh_models()
_from_preferences = False  # AUTOPILOT_AURA_URL was set here from the setup's choice (so it can be taken back)
# Whether Aura was chosen when Autopilot started (AUTOPILOT_AURA_URL or --aura): kept whatever the setup says
_fixed = None


def _preferences_path():
    return bridge.brain_file(PREFERENCES)


def preferences():
    """The first-run setup's choices ({} when there are none)."""
    try:
        with open(_preferences_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def chose_aura():
    """Whether the user chose, in a plugin's first-run setup, to run Autopilot through Aura."""
    return preferences().get("access") == "aura"


def fix_at_start():
    """Note whether runs go through Aura whatever the setup says (AUTOPILOT_AURA_URL set, or --aura given)."""
    global _fixed
    _fixed = aura.enabled()


def follow_preferences():
    """Legacy Aura preferences no longer change the local runtime."""
    return None


def _user_env_path():
    return bridge.brain_file(USER_ENV)


def user_settings():
    """The keys and settings the plugins' first-run setup saved (Autopilot/autopilot.env; an empty value is none)."""
    from dotenv import dotenv_values

    try:
        return {k: v for k, v in dotenv_values(_user_env_path()).items() if v}
    except (OSError, ValueError):
        return {}


DOWNLOAD_SETTINGS = "download-settings.env"  # what the download installed last carried (its settings.env)
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def apply_download_settings(carried):
    """The downloads' installer, once it has installed the wheel: the settings the download carries (carried: the
    settings.env beside the installer, e.g. the Aura server it was built for; none when it isn't there) go into
    autopilot.env over what it says, and those an earlier download carried that this one doesn't are taken out again,
    unless they were changed since. What it carried is kept (Autopilot/download-settings.env) for the next one."""
    from dotenv import dotenv_values

    new = {k: v for k, v in dotenv_values(carried).items() if v} if os.path.exists(carried) else {}
    path = _user_env_path()
    record = os.path.join(os.path.dirname(path), DOWNLOAD_SETTINGS)
    old = dotenv_values(record) if os.path.exists(record) else {}
    now = dotenv_values(path) if os.path.exists(path) else {}
    drop = set(new) | {k for k, v in old.items() if k not in new and now.get(k) == v}
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = [line.rstrip("\r\n") for line in f]
    kept = [line for line in lines if not ((m := _ENV_LINE.match(line)) and m.group(1) in drop)]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if new or kept != lines:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(f"{line}\n" for line in kept + [f"{k}={v}" for k, v in new.items()])
        if os.name != "nt":
            os.chmod(path, 0o600)
    if new:
        with open(record, "w", encoding="utf-8", newline="\n") as f:
            f.writelines(f"{k}={v}\n" for k, v in new.items())
    elif os.path.exists(record):
        os.remove(record)


def load_user_settings():
    """Before every run (never during one: a run through Aura has its own keys set): autopilot.env's keys and settings,
    over the environment Autopilot was started with (the setup is where the user chose them; an editor's environment
    may hold keys of its own). One changed or removed there since the last run is changed or removed here too."""
    values = user_settings()
    for k, v in _from_user_env.items():
        if k not in values and os.environ.get(k) == v:
            os.environ.pop(k, None)
    os.environ.update(values)
    _from_user_env.clear()
    _from_user_env.update(values)


def server():
    """The Aura server sign-ins are for."""
    return aura.api_url() or aura.default_url()


def masked(value):
    value = (value or "").strip()
    return f"••••{value[-4:]}" if len(value) >= 8 else None


def fetch_bill(link=None, http=requests):
    return None


def fetch_models(link=None, http=requests):
    return "refused", "Aura is unavailable in local mode"


def _fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16] if isinstance(text, str) and text else None


class _TimeoutWatch:
    """`http` as aura.client_session uses it, noting whether an ask timed out (an app that is slow, not gone)."""

    def __init__(self, http):
        self.http, self.timed_out = http, False

    def get(self, *args, **kwargs):
        try:
            return self.http.get(*args, **kwargs)
        except requests.Timeout:
            self.timed_out = True
            raise


def _app_fingerprint(http=requests, quick=False):
    """The Aura app's session on this machine, as a fingerprint. quick (an account frame): asked with
    APP_CHECK_TIMEOUT, and the answer of the last APP_CHECK_SECONDS reused; else asked as a run asks it."""
    with _bill_lock:
        seen = dict(_app_seen)
    if quick and seen["at"] is not None and 0 <= _clock() - seen["at"] <= APP_CHECK_SECONDS:
        return seen["fingerprint"]
    watched = _TimeoutWatch(http)
    url, token = aura.client_session(None, watched, timeout=APP_CHECK_TIMEOUT if quick else aura.CLIENT_TIMEOUT)
    fingerprint = _fingerprint(token)
    if quick and url is None and watched.timed_out and seen["at"] is not None:
        fingerprint = seen["fingerprint"]  # (slow, not gone: its last answer stands)
    with _bill_lock:
        _app_seen.update(fingerprint=fingerprint, at=_clock())
    return fingerprint


def account_of(link=None, http=requests, quick=False):
    """Local runs do not have an Aura account."""
    return None


def aura_models(link=None):
    """Aura's chat model list as last asked (run_choice.aura_list's), for the account `link` is on now; None when Aura
    gave none for it, or gave it more than MODELS_KEEP_SECONDS ago (a run start then asks again: models_for_run)."""
    with _bill_lock:
        value, who, at = _models["value"], _models["who"], _models["at"]
    if value is None or _clock() - at > MODELS_KEEP_SECONDS or who != account_of(link, quick=True):
        return None
    return value


def models_for_run(link=None):
    """A run start whose pick needs Aura's list when none is shown for its account (none yet, or kept too long: an
    editor idle for a while): ask Aura for it now, once, with the fetch's own timeout, unless it was asked for this
    account a moment ago (a failure is asked again after MODELS_RETRY_SECONDS, never in a loop). Returns the list or
    None. A list too old to trust is never used for a run: the pick is checked against what Aura says now."""
    with _bill_lock:
        if _models["asking"] or _without_route():
            busy = _models["asking"]
        else:
            busy = None
            _models["asking"] = True
    if busy is None:
        changed = False
        try:
            changed = _ask_models(link)
        except Exception as e:  # noqa: BLE001 (the run starts all the same, on Autopilot's own model)
            print(f"Aura's model list: couldn't be asked for ({type(e).__name__})")
        finally:
            with _bill_lock:
                _models["asking"] = False
        if changed:  # (the run box shows it now, not after the run)
            try:
                link.send(state(link))
            except Exception:
                pass
    elif busy:  # (the background one is out: wait for it, as long as a fetch may take)
        deadline = time.time() + MODELS_TIMEOUT
        while _models["asking"] and time.time() < deadline:
            time.sleep(0.05)
    return aura_models(link)


def _without_route():
    """Whether this Aura server said it has no model list route (404) less than MODELS_MISSING_SECONDS ago (held under
    _bill_lock)."""
    said = _models["missing"].get(server())
    return said is not None and _clock() - said < MODELS_MISSING_SECONDS


def forget_models():
    """Signed in or out here (maybe another user): the list goes, one being asked for is dropped when it comes, and
    the next account frame asks again (a server without the route is not asked)."""
    with _bill_lock:
        _models.update(value=None, who=None, asked_for=None, next=0.0, generation=_models["generation"] + 1)


def out_of_credits_notice(message):
    """The account frame's "out_of_credits" for Aura's refusal words: {"message", "url"}, url the page they name to add
    credits at (None when they name none)."""
    url = re.search(r"https?://\S+", message or "")
    return {"message": message, "url": url.group(0).rstrip(".,;)") if url else None}


def fetch_credits(link=None, http=requests):
    return False, None


def note_credits(message):
    """What a run Aura started (None: the team has credits) or refused for credits (Aura's words) says, for the next
    account frame: told at once, not a minute later."""
    with _bill_lock:
        if _bill["server"] != server():
            _bill.update(value=None, at=0.0, server=server())
        _bill["credits"] = out_of_credits_notice(message) if message else None


def out_of_credits():
    """Aura's out-of-credits notice as last known (None while the team has credits, or until known)."""
    with _bill_lock:
        return _bill["credits"] if _bill["server"] == server() else None


def bill():
    """The period's bill as last asked (None until asked); stale after BILL_SECONDS or a run (forget_bill)."""
    with _bill_lock:
        return _bill["value"] if _bill["server"] == server() else None


def bill_stale():
    with _bill_lock:
        return _bill["server"] != server() or time.time() - _bill["at"] > BILL_SECONDS


def forget_bill():
    with _bill_lock:
        _bill["at"] = 0.0


def coding_agent(saved=None):
    """The Coding Agent BYOK runs use (autopilot/agents): the setup's AUTOPILOT_AGENT in autopilot.env, else the
    environment's, else the default."""
    from . import agents

    saved = user_settings() if saved is None else saved
    name = (saved.get("AUTOPILOT_AGENT") or os.environ.get("AUTOPILOT_AGENT") or "").strip().lower()
    return name if name in agents.NAMES else agents.DEFAULT


def llm_provider(saved=None):
    """The LLM provider BYOK runs use: Anthropic for Claude Code, OpenAI for Codex, and OpenCode's own
    (AUTOPILOT_OPENCODE_PROVIDER: the setup's in autopilot.env, else the environment's;
    autopilot/agents/opencode.py)."""
    from .agents import opencode

    saved = user_settings() if saved is None else saved
    agent = coding_agent(saved)
    if agent == "claude":
        return "anthropic"  # (Claude Code takes Anthropic's keys only)
    if agent == "codex":
        return "openai"  # (Codex takes OpenAI's keys only)
    name = "AUTOPILOT_OPENCODE_PROVIDER"
    return (saved.get(name) or os.environ.get(name) or "").strip().lower() or opencode.DEFAULT_PROVIDER


def llm_keys(provider):
    """The environment variables the provider's key may be in."""
    from .agents import opencode

    return opencode.PROVIDER_KEYS.get(provider) or (provider.upper().replace("-", "_") + "_API_KEY",)


def through_aura(access=None):
    """Whether runs go through Aura, as the account frame says (access: preferences.json's, read when not given)."""
    return False


def state(link=None):
    """The account frame; for a plugin's link, with the run box's choices when it is offered them."""
    from . import run_choice

    prefs = preferences()
    access = prefs.get("access")
    saved = user_settings()  # (the next run's keys: the setup's, else the environment's)
    setting = lambda name: saved.get(name) or os.environ.get(name)
    provider = llm_provider(saved)
    frame = {"type": "account", "keys": {"decision": None,
                                         "llm": masked(next(filter(None, map(setting, llm_keys(provider))), None))},
             "coding_agent": coding_agent(saved), "llm_provider": provider,
             "share_data": False}
    # A kept sign-in is told whatever the mode: the plugin's first-run setup signs in before it records the choice
    kept = None
    if through_aura(access):
        signed_in = bool(kept) or aura.app_running()
        frame.update(mode="aura", signed_in=signed_in, email=(kept or {}).get("email"),
                     bill=bill() if signed_in else None, out_of_credits=out_of_credits() if signed_in else None)
    else:
        mode = "own_keys"
        frame.update(mode=mode, signed_in=bool(kept), email=(kept or {}).get("email"))
    if run_choice.offered(link):
        frame["run_choices"] = run_choice.frame(run_choice.slot(frame["mode"] == "aura"), link)
    return frame


def send_state(link):
    """Send the account frame; with Aura, the period's bill and whether the team has credits are asked for in the
    background when stale, and the frame sent again once Aura says (the serve loop never waits on Aura)."""
    frame = state(link)
    try:
        link.send(frame)
    except Exception:
        pass
    if frame["mode"] == "aura" and frame["signed_in"] and bill_stale():
        _refresh_bill(link)
    if "run_choices" in frame and frame["mode"] == "aura" and frame["signed_in"]:
        _refresh_models(link)  # (when stale or for another account; never for Aura's own plugin: it has no run box)


def _refresh_bill(link):
    with _bill_lock:
        if _bill["asking"]:
            return
        _bill["asking"] = True

    def ask():
        changed = False
        try:
            asked_of, value = server(), fetch_bill(link)
            known, credits = fetch_credits(link)
            with _bill_lock:
                if _bill["server"] != asked_of:
                    _bill["credits"] = None
                if known:  # (Aura not saying leaves what it said last)
                    changed = _bill["credits"] != credits
                    _bill["credits"] = credits
                changed = changed or _bill["server"] != asked_of or _bill["value"] != value
                _bill.update(value=value, at=time.time(), server=asked_of)
        finally:
            with _bill_lock:
                _bill["asking"] = False
        if changed:
            try:
                link.send(state(link))
            except Exception:
                pass

    threading.Thread(target=ask, name="aura-bill", daemon=True).start()


def _ask_models(link):
    """Ask Aura for its model list when the one kept is stale or for another account (the caller holds "asking"). An
    answer asked for one account and landing when another is on (a sign-out, a sign-in, the Aura app's account changed
    meanwhile) is dropped, and the account now is asked once. Aura giving none is an everyday state (an older server,
    one busy for a moment): the run box keeps its one item, one log line. Returns whether what the account frame shows
    changed."""
    shown = aura_models(link)
    for _ in range(2):  # (asked again once when the account changed while asking)
        who = account_of(link)
        with _bill_lock:
            if who == _models["asked_for"] and _clock() < _models["next"]:
                break  # (asked a moment ago for this account)
            generation = _models["generation"]
        try:
            kind, value = fetch_models(link) if any(who[1:]) else ("refused", "signed out")
        except Exception as e:  # noqa: BLE001 (a quiet "later", never a dead thread asked again each frame)
            kind, value = "later", f"the fetch failed ({type(e).__name__}: {e})"
        if account_of(link) != who:
            continue
        with _bill_lock:
            if generation != _models["generation"]:  # (signed in or out here while asking)
                continue
            _models.update(asked_for=who, next=_clock() + (MODELS_SECONDS if kind == "ok" else MODELS_RETRY_SECONDS))
            if kind == "ok":
                _models.update(value=value, who=who, at=_clock())
            elif kind == "missing":
                _models["value"] = None
                _models["missing"][who[0]] = _clock()
            elif kind == "refused" or _models["who"] != who:  # (a list is kept over a failure for its own account)
                _models.update(value=None, who=None)
        if kind != "ok":
            print(f"Aura's model list: {value}; the run box offers Autopilot's own model"
                  + (f", and asks again in {MODELS_MISSING_SECONDS / 3600:g} hours" if kind == "missing"
                     else f", and asks again in {MODELS_RETRY_SECONDS / 60:g} minutes"))
        break
    else:
        with _bill_lock:
            _models["next"] = 0.0  # (the account kept changing: the next account frame asks again)
    return aura_models(link) != shown


def _refresh_models(link):
    """_ask_models in the background (the serve loop never waits on Aura); the account frame is sent again once what
    it shows changed."""
    with _bill_lock:
        if _models["asking"] or _without_route():
            return
        _models["asking"] = True

    def ask():
        changed = False
        try:
            changed = _ask_models(link)
        except Exception as e:  # noqa: BLE001 (a read that failed: asked again with the next account frame)
            print(f"Aura's model list: couldn't be asked for ({type(e).__name__}: {e})")
        finally:
            with _bill_lock:
                _models["asking"] = False
        if changed:
            try:
                link.send(state(link))
            except Exception:
                pass

    threading.Thread(target=ask, name="aura-models", daemon=True).start()


# The Coding Agents and OpenCode providers the setup offers (the plugins' first-run setup)
SETUP_AGENTS = ("opencode", "claude", "codex")
SETUP_PROVIDERS = ("anthropic", "openai", "opencode", "openrouter", "deepseek", "google")


def _set_env_lines(path, values):
    """Replace these keys' lines in an env file (adding those it lacks), leaving every other line as it is."""
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = [line.rstrip("\r\n") for line in f]
    kept = [line for line in lines if not ((m := _ENV_LINE.match(line)) and m.group(1) in values)]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(f"{line}\n" for line in kept + [f"{k}={v}" for k, v in values.items()])
    if os.name != "nt":
        os.chmod(path, 0o600)


def _save_preferences(changes):
    prefs = {**preferences(), **changes}
    path = _preferences_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(prefs, f, indent=1)
    os.replace(path + ".tmp", path)


def save_setup(frame):
    """Save the first-run setup's choices a plugin sends (save_setup, above): preferences.json (onboarded, share_data,
    access; its other keys kept) and, for BYOK, autopilot.env's AUTOPILOT_AGENT, AUTOPILOT_OPENCODE_PROVIDER (OpenCode
    only) and the keys given (a key not given keeps its line). Returns (ok, why not)."""
    access = frame.get("access")
    if access != "own_keys":
        return False, "only local setup is supported"
    env = {}
    if access == "own_keys":
        agent = str(frame.get("coding_agent") or "opencode").strip().lower()
        if agent not in SETUP_AGENTS:
            return False, f"unknown coding agent {agent}"
        env["AUTOPILOT_AGENT"] = agent
        provider = {"claude": "anthropic", "codex": "openai"}.get(agent)
        if provider is None:
            provider = str(frame.get("llm_provider") or "anthropic").strip().lower()
            if provider not in SETUP_PROVIDERS:
                return False, f"unknown LLM provider {provider}"
            env["AUTOPILOT_OPENCODE_PROVIDER"] = provider
        keys = frame.get("keys") if isinstance(frame.get("keys"), dict) else {}
        for given, name in ((keys.get("llm"), llm_keys(provider)[0]),):
            value = str(given or "").strip()
            if value and not re.search(r"[\s'\"#]", value):
                env[name] = value
            elif value:
                return False, f"{name} has spaces or quotes: paste the key alone"
    try:
        if env:
            _set_env_lines(_user_env_path(), env)
        changes = dict(version=1, onboarded=True, access=access)
        if isinstance(frame.get("share"), bool):
            changes["share_data"] = frame["share"]
        _save_preferences(changes)
    except OSError as e:
        return False, f"couldn't write the settings: {e}"
    return True, None


def save_preferences(link, frame):
    """Save what a plugin's save_preferences sends (above): sharing and the run box's choice, both or neither.
    Returns (ok, why not)."""
    from . import run_choice

    changes = {}
    if "share" in frame or "run_choice" not in frame:
        if not isinstance(frame.get("share"), bool):
            return False, "share must be a boolean"
        changes["share_data"] = frame["share"]
    if "run_choice" in frame:
        if not run_choice.offered(link):
            return False, "the run's agent and model are picked in Aura here"
        chosen, why = run_choice.to_save(frame["run_choice"], run_choice.slot(through_aura()), link)
        if why:
            return False, f"run_choice: {why}"
        changes.update(chosen)
    try:
        _save_preferences(changes)
    except OSError as e:
        return False, f"couldn't write the settings: {e}"
    return True, None


def handle(link, frame, _unused=None):
    """A plugin frame about the account; returns whether it was one."""
    kind = frame.get("type")
    if kind == "account":
        send_state(link)
    elif kind in ("save_setup", "save_preferences"):
        if getattr(link, "loopback", None) is not True:
            ok, why = False, "the setup is saved only for an editor on this computer"
        elif kind == "save_preferences":
            ok, why = save_preferences(link, frame)
        else:
            ok, why = save_setup(frame)
        if ok and isinstance(frame.get("share"), bool) and getattr(link, "hello", None) is not None:
            link.hello["share"] = frame["share"]
        try:
            reply = "setup_saved" if kind == "save_setup" else "preferences_saved"
            link.send({"type": reply, "ok": ok, **({"message": why} if why else {})})
        except Exception:
            pass
        send_state(link)
    else:
        return False
    return True

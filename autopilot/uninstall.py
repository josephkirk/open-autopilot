"""Remove Autopilot settings and local files from this computer."""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

import requests

from . import account, bridge, codex, engines, processes, training

KEPT = 3
WINDOWS = sys.platform == "win32"
TOOLS = ("autopilot",)  # (uv tools: Autopilot's)
AURA_FILE = "aura-brain.json"  # (the Aura app's: it writes it again whenever its agent service starts)
MEMORY = "memory"
# What runs leave in the temporary folder, removed when they end; a run that was killed leaves them
TEMP_PREFIXES = ("autopilot-opencode-", "autopilot-codex-", "autopilot-system-", "autopilot-selftest-",
                 "autopilot-upload-", "autopilot_codex.lock")
ASIDE = "autopilot-previous"  # (install.ps1: where an update moves the installed environment, beside uv's tool folder)
ASIDE_COMMAND = re.compile(r"autopilot\.exe\.\d{8}-\d{6}\.old")  # (and the command, beside it)
WAIT_SECONDS = 120.0  # how long the command's removal waits for the processes running it to end
ERASE_TIMEOUT = 130  # seconds for Aura to erase a game's memory (it stops starting deletes after 90 s)


def settings_folder():
    return os.path.dirname(bridge.brain_file())


# -- shared run data -------------------------------------------------------------------------------------------------

def sharing():
    """Local mode never uploads old runs during uninstall."""
    return False


def projects(memory):
    """The project folders in a memory folder (not .reset-backup and the like)."""
    if not os.path.isdir(memory):
        return []
    return [os.path.join(memory, name) for name in sorted(os.listdir(memory))
            if not name.startswith(".") and os.path.isdir(os.path.join(memory, name))]


def project_key(folder):
    """The key a project's data is stored under with this machine's install token, as a run gives it
    (autopilot/cli.py): its id, else its name."""
    try:
        with open(os.path.join(folder, "project.json"), encoding="utf-8") as f:
            info = json.load(f)
        if isinstance(info, dict) and info.get("project_id"):
            return str(info["project_id"])
    except (OSError, ValueError):
        pass
    return os.path.basename(folder)


def send_unsent(memory, say=print, upload=training.upload):
    """Send each project's shared runs not sent yet, with this machine's install token, while sharing is on (a run
    through Aura goes only with a run through Aura). Returns {project folder: how many shared runs are still unsent}
    for the projects that have some."""
    left = {}
    for folder in projects(memory):
        unsent = training.unsent(folder)
        if not unsent:
            continue
        if sharing() and any(not m.get("through_aura") for _, m in unsent):
            say(f"Sending {os.path.basename(folder)}'s shared runs not sent yet")
            upload(folder, project_key(folder))
            unsent = training.unsent(folder)
        if unsent:
            left[folder] = len(unsent)
    return left


def _project_path(folder):
    """Where a memory folder's project is on this machine (its project.json), or None."""
    try:
        with open(os.path.join(folder, "project.json"), encoding="utf-8") as f:
            info = json.load(f)
        return info.get("project") if isinstance(info, dict) else None
    except (OSError, ValueError):
        return None


def project_data(memory):
    """What the plugins keep about the runs in each project memory/ says where it is (its project.json's project and
    engine, as a run remembers them): [paths that are there]."""
    found = []
    for folder in projects(memory):
        try:
            with open(os.path.join(folder, "project.json"), encoding="utf-8") as f:
                info = json.load(f)
            project = info.get("project") if isinstance(info, dict) else None
        except (OSError, ValueError):
            continue
        if not project or not os.path.exists(project):
            continue
        found += [p for p in engines.get(info.get("engine")).plugin_data(project) if os.path.lexists(p)]
    return found


# -- processes -------------------------------------------------------------------------------------------------------

def listing():
    """{pid: (parent pid, what it runs: its program and command line)} of the processes running (best effort: {} when
    they can't be listed)."""
    found = {}
    try:
        if WINDOWS:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine"
                 " | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).stdout
            rows = json.loads(out or "[]")
            for row in rows if isinstance(rows, list) else [rows]:
                found[int(row["ProcessId"])] = (int(row.get("ParentProcessId") or 0),
                                                f"{row.get('ExecutablePath') or ''} {row.get('CommandLine') or ''}")
        else:
            out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True,
                                 timeout=60).stdout
            for line in out.splitlines():
                parts = line.split(None, 2)
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    found[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass
    return found


def lineage(found, pid=None):
    """This process and those that started it (the `autopilot` command's launcher, a plugin's shell, the editor)."""
    pid = os.getpid() if pid is None else pid
    chain = []
    while pid and pid not in chain:
        chain.append(pid)
        pid = found.get(pid, (0, ""))[0]
    return chain


def announced_pid(folder):
    """The pid of the agent service brain.json in `folder` names, or 0."""
    try:
        with open(os.path.join(folder, bridge.BRAIN_FILE), encoding="utf-8") as f:
            return int(json.load(f).get("pid") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def to_stop(found, folder, places):
    """The pids of the agent services to stop: the one brain.json names (when what runs under its pid is an
    Autopilot: a pid can be reused) and those running from `places` (the installed command's files), but never this
    process or what started it."""
    mine = set(lineage(found))
    places = [os.path.normcase(p) for p in places if p]
    pids = []
    announced = announced_pid(folder)
    if announced in found and "autopilot" in found[announced][1].lower():
        pids.append(announced)
    for pid, (_, text) in found.items():
        text = os.path.normcase(text)
        if pid not in pids and any(p in text for p in places):
            pids.append(pid)
    pids = [pid for pid in pids if pid not in mine]
    # (one started by another of them, e.g. the Python the command's launcher runs, ends with it)
    return [pid for pid in pids if not set(lineage(found, pid)[1:]) & set(pids)]


def end(pid):
    """End a process and what it started."""
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return
    try:
        if os.getpgid(pid) == pid:  # (one a plugin started leads its group: its children end with it)
            os.killpg(pid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.time() + 5
    while processes.alive(pid) and time.time() < deadline:
        time.sleep(0.1)
    if processes.alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


# -- the command -----------------------------------------------------------------------------------------------------

def uv():
    """uv, on PATH or where its installer puts it; None when it isn't on this computer."""
    found = shutil.which("uv")
    if found:
        return found
    exe = os.path.join(os.path.expanduser("~"), ".local", "bin", "uv.exe" if WINDOWS else "uv")
    return exe if os.path.isfile(exe) else None


def _uv(exe, *args):
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=120,
                           creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def installed(exe):
    """{tool: [its environment's folder, its command]} for the uv tools of TOOLS that are installed."""
    listed = _uv(exe, "tool", "list") or ""
    names = [name for name in TOOLS if any(line.startswith(f"{name} ") for line in listed.splitlines())]
    if not names:
        return {}
    envs = (_uv(exe, "tool", "dir") or "").strip()
    bins = (_uv(exe, "tool", "dir", "--bin") or "").strip() or os.path.join(os.path.expanduser("~"), ".local", "bin")
    return {name: [os.path.join(envs, name) if envs else "", os.path.join(bins, name + (".exe" if WINDOWS else ""))]
            for name in names}


def set_aside(exe):
    """What updates moved aside and haven't deleted yet (install.ps1: a file a program still had open stays until the
    next install, and after an uninstall there is none): the folder of earlier environments beside uv's tool folder and
    the earlier commands beside the command. Whether or not Autopilot is still installed."""
    found = []
    envs = (_uv(exe, "tool", "dir") or "").strip()
    if envs and os.path.isdir(os.path.join(os.path.dirname(envs), ASIDE)):
        found.append(os.path.join(os.path.dirname(envs), ASIDE))
    bins = (_uv(exe, "tool", "dir", "--bin") or "").strip() or os.path.join(os.path.expanduser("~"), ".local", "bin")
    if os.path.isdir(bins):
        found += [os.path.join(bins, name) for name in sorted(os.listdir(bins)) if ASIDE_COMMAND.fullmatch(name)]
    return found


# The command's removal once the processes running it have ended (Windows can't remove a program's files while it
# runs): run by the Python Autopilot's environment was made from, which isn't removed with it. argv: uv, the pids to
# wait for, the tools, the log
WAIT = r"""
import ctypes, subprocess, sys, time
uv, pids, tools, log = sys.argv[1], [int(p) for p in sys.argv[2].split(",") if p], sys.argv[3].split(","), sys.argv[4]
def alive(pid):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_uint32()
    ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k.CloseHandle(ctypes.c_void_p(h))
    return bool(ok) and code.value == 259
deadline = time.time() + float(sys.argv[5])
while any(alive(p) for p in pids) and time.time() < deadline:
    time.sleep(0.25)
with open(log, "a", encoding="utf-8") as f:
    for attempt in range(5):
        r = subprocess.run([uv, "tool", "uninstall", *tools], capture_output=True, text=True,
                           creationflags=0x08000000)
        if r.returncode == 0 or "is not installed" in r.stderr:
            f.write("Removed the autopilot command\n")
            break
        time.sleep(2)
    else:
        f.write(f"Couldn't remove the autopilot command: {r.stderr.strip()}"
                f" (run: uv tool uninstall {' '.join(tools)})\n")
"""


def remove_tools(exe, tools, found, log=None, say=print):
    """Uninstall the uv tools `tools` ({name: [environment, command]}). Returns "removed", "later" (Windows, this
    process running from one: removed once it has ended, by a process of its own) or "failed"."""
    names = list(tools)
    envs = [os.path.normcase(env) for env, _ in tools.values() if env]
    if WINDOWS and any(os.path.normcase(sys.prefix).startswith(env) for env in envs):
        running = [pid for pid in lineage(found)
                   if any(os.path.normcase(p) in os.path.normcase(found.get(pid, (0, ""))[1])
                          for p in [e for e, _ in tools.values()] + [c for _, c in tools.values()] if p)]
        python = getattr(sys, "_base_executable", None) or sys.executable
        log = log or os.path.join(tempfile.gettempdir(), "autopilot-uninstall.log")
        argv = [python, "-I", "-c", WAIT, exe, ",".join(map(str, running or [os.getpid()])), ",".join(names), log,
                str(WAIT_SECONDS)]
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        for extra in (0x01000000, 0):  # (CREATE_BREAKAWAY_FROM_JOB: outlive a job what started this is in, if allowed)
            try:
                subprocess.Popen(argv, cwd=tempfile.gettempdir(), creationflags=flags | extra, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                say(f"The autopilot command is removed once this has ended (what happens is in {log})")
                return "later"
            except OSError:
                continue
        return "failed"
    try:
        r = subprocess.run([exe, "tool", "uninstall", *names], capture_output=True, text=True, timeout=300,
                           creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
    except (OSError, subprocess.SubprocessError) as e:
        say(f"Couldn't remove the autopilot command: {e} (run: uv tool uninstall {' '.join(names)})")
        return "failed"
    if r.returncode != 0:
        say(f"Couldn't remove the autopilot command: {r.stderr.strip()} (run: uv tool uninstall {' '.join(names)})")
        return "failed"
    say("Removed the autopilot command")
    return "removed"


# -- files -----------------------------------------------------------------------------------------------------------

def _long(path):
    """The path as Windows takes one longer than 260 characters (\\\\?\\): OpenCode's packages, in the autopilot
    package, go deeper than that, and without it rmtree stopped there wherever long paths aren't turned on."""
    if not WINDOWS or path.startswith("\\\\"):
        return path
    return "\\\\?\\" + os.path.abspath(path)


def _remove(path):
    """Remove a file or folder, read-only files too (on Windows rmtree can't remove those as they are), long paths
    too. Returns whether it is gone."""
    def retry(func, p, _):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(_long(path), onexc=retry)
        else:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)
    except OSError:
        pass
    return not os.path.lexists(path)


def remove_folder(folder, keep=()):
    """Remove what is in `folder` but the names in `keep`, then the folder itself if nothing is left in it. Returns
    the paths that couldn't be removed (in use)."""
    if not os.path.isdir(folder):
        return []
    failed = [os.path.join(folder, name) for name in sorted(os.listdir(folder))
              if name not in keep and not _remove(os.path.join(folder, name))]
    if not os.listdir(folder):
        try:
            os.rmdir(folder)
        except OSError:
            failed.append(folder)
    return failed


def claude_cache():
    """Claude Code's cache folder (the Coding Agent's: it logs each project's tool calls there, in a folder named after
    the project's memory folder)."""
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "claude-cli-nodejs", "Cache")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Caches", "claude-cli-nodejs")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"),
                        "claude-cli-nodejs")


def agent_logs(memory, cache=None):
    """Claude Code's logs of the runs in memory/: its cache's folders named after a project folder in it (the path with
    every character but letters and digits made "-")."""
    cache = cache or claude_cache()
    named = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(memory)) + "-"
    try:
        return [os.path.join(cache, n) for n in sorted(os.listdir(cache)) if n.startswith(named)]
    except OSError:
        return []


def temporary_leftovers(temp=None):
    temp = temp or tempfile.gettempdir()
    try:
        return [os.path.join(temp, name) for name in sorted(os.listdir(temp)) if name.startswith(TEMP_PREFIXES)]
    except OSError:
        return []


# -- uninstall -------------------------------------------------------------------------------------------------------

def plan(folder, exe):
    """What uninstalling would remove, as lines to show (and the tools it would uninstall)."""
    tools = installed(exe) if exe else {}
    lines = []
    if os.path.isdir(folder):
        lines.append(f"{folder}: your keys, Aura sign-in, first-run setup choices and logs, and what Autopilot learned "
                     "about each game")
    if tools:
        lines.append("The autopilot command (" + ", ".join(env for env, _ in tools.values() if env) + ")")
    aside = set_aside(exe) if exe else []
    if aside:
        lines.append("Copies of the autopilot command earlier updates set aside (" + ", ".join(aside) + ")")
    return lines, tools


def uninstall(folder=None, keep_memory=False, say=print, exe=None, log=None, upload=training.upload, http=requests):
    """Remove Autopilot from this computer (the module's docstring says what goes and what stays). Returns the exit
    code."""
    folder = folder or settings_folder()
    exe = exe if exe is not None else uv()
    tools = installed(exe) if exe else {}
    kept = []

    found = listing()
    places = [p for paths in tools.values() for p in paths]
    for pid in to_stop(found, folder, places):
        say(f"Stopping the agent service (pid {pid})")
        end(pid)

    keep = {AURA_FILE}
    memory = os.path.join(folder, MEMORY)
    in_projects = []
    if keep_memory:
        keep.add(MEMORY)
        say(f"Kept what Autopilot learned about your games in {memory}")
    else:
        why = "they can't be sent now" if sharing() else "sharing is off"
        for project, count in send_unsent(memory, say=say, upload=upload).items():
            say(f"Removing {count} shared run{'s' if count != 1 else ''} of {os.path.basename(project)} not sent yet"
                f" ({why})")
        in_projects = project_data(memory)  # (read before memory/ goes: its project.json files say where they are)
        in_projects += agent_logs(memory)
        # (before the sign-out and the settings folder go: the sign-ins and the install token are what reach it)

    if os.path.isdir(folder):
        failed = remove_folder(folder, keep)
        kept += failed
        if failed:
            say(f"Removed {folder}, but for what is in use: {', '.join(failed)}")
        else:
            say(f"Removed {folder}" if not os.path.isdir(folder) else f"Removed what is in {folder} but memory/ (kept)")
    for path in in_projects:
        if _remove(path):
            say(f"Removed {path}")
        else:
            say(f"Couldn't remove {path} (in use)")
            kept.append(path)
    for path in temporary_leftovers():
        _remove(path)
    from . import connect

    if not connect.remove_all(say=say):
        kept.append("what `autopilot connect` set up in Claude Code or Codex (see above)")

    for path in set_aside(exe) if exe else []:
        if _remove(path):
            say(f"Removed {path} (a copy of the autopilot command an update set aside)")
        else:
            say(f"Couldn't remove all of {path} (in use: a program still runs from it)")
            kept.append(path)
    if tools:
        if remove_tools(exe, tools, found, log=log, say=say) == "failed":
            kept.append("the autopilot command")
    elif exe is None:
        say("uv isn't on this computer: if Autopilot was installed with pip, uninstall it the same way")

    say("Not removed (other programs may use them): uv (uv's own uninstall: https://docs.astral.sh/uv/) and Bun "
        "(https://bun.sh/docs/installation#uninstall)")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if codex.default_memory(here) != bridge.brain_file(MEMORY):
        say(f"Not removed: this repository checkout ({here}); delete it to remove it, its memory/ and .env with it")
    elif os.environ.get("AUTOPILOT_MEMORY") and os.path.isdir(os.environ["AUTOPILOT_MEMORY"]):
        say(f"Not removed: AUTOPILOT_MEMORY's folder ({os.environ['AUTOPILOT_MEMORY']})")
    say("Shared run data already sent and the memory kept with Aura stay where they are." if keep_memory else
        "Shared run data already sent stays where it is.")
    if kept:
        say("Autopilot is removed from this computer, but for: " + "; ".join(kept))
        return KEPT
    say("Autopilot is removed from this computer. To remove it from a project too, remove its plugin there.")
    return 0


def main(args):
    os.chdir(tempfile.gettempdir())  # (a folder that is the current one can't be removed on Windows)
    account.load_user_settings()  # (the Aura server autopilot.env names: where its sign-in and shared run data go)
    folder = settings_folder()
    exe = uv()
    lines, _ = plan(folder, exe)
    if not lines:
        print("Autopilot isn't installed on this computer: nothing to remove.")
        return 0
    if not args.yes:
        print("This removes Autopilot from this computer:")
        for line in lines:
            print(f"  - {line}")
        if args.keep_memory:
            print("  What Autopilot learned about your games is kept (--keep-memory).")
        else:
            print("  What Autopilot learned about your games, for all projects on this computer across all editors, "
                  "here and kept with Aura: memories are shared by your team, so deleting them deletes them for your "
                  "entire team, and the Aura app's Autopilot on this computer uses the same memory, so it starts over "
                  "too (keep them: --keep-memory).")
        print("Shared runs not sent yet are sent first; shared run data already sent stays where it is.")
        if not sys.stdin or not sys.stdin.isatty():
            print("Run it with --yes to remove without asking.")
            return 1
        if input("Remove? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing removed.")
            return 1
    return uninstall(folder, keep_memory=args.keep_memory, exe=exe, log=args.log)

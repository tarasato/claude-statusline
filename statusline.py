"""Claude Code status line: folder/git/model on line 1, context/limits/cost on line 2.

Reads the session JSON from stdin (schema: https://code.claude.com/docs/en/statusline).
Every field is optional — missing values are simply skipped.
Works on Windows, Linux and macOS with Python 3.8+ (no third-party packages).

Session modes that are not in the status line JSON are read from the session's own files
(read-only, cached, a few ms): ultracode (the `/effort` "Ultracode on" notice in the transcript),
the permission mode (`permissionMode` of the last transcript record), running workflows and their
agents (subagents/workflows/wf_*/journal.jsonl) and the workflow size (workflowSizeGuideline in
~/.claude.json).

The weekly limit of the Fable models is not in the JSON either: `claude -p /usage` prints it (no model
call, no tokens). It takes seconds, so a detached process runs it every 5 minutes and this script
shows the cached answer (usage.json next to CACHE; Agent Lab reads the same file).
"""
import json
import os
import re
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

RESET, DIM = "\033[0m", "\033[2m"
GREEN, YELLOW, RED, CYAN, MAGENTA = "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[35m"


def get(d, *path):
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def color_for(pct):
    return GREEN if pct < 50 else YELLOW if pct < 80 else RED


def bar(pct, width=10):
    filled = round(max(0, min(100, pct)) / 100 * width)
    return color_for(pct) + "▓" * filled + DIM + "░" * (width - filled) + RESET


def tokens(n):
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.0f}k"


def git_info(cwd):
    def git(*args):
        return subprocess.run(
            # --no-optional-locks: a read-only status must not take .git/index.lock; if git is killed
            # by the 1 s timeout while holding it, the lock is left behind and blocks later git commands.
            ["git", "--no-optional-locks", "-C", cwd, *args], capture_output=True, text=True, timeout=1
        )

    try:
        branch = git("branch", "--show-current")
        if branch.returncode != 0:
            return None
        name = branch.stdout.strip() or "detached"
        dirty = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
        return name + ("*" if dirty else "")
    except (OSError, subprocess.TimeoutExpired):
        return None


def countdown(secs):
    secs = max(0, int(secs))
    d, secs = divmod(secs, 86400)
    h, secs = divmod(secs, 3600)
    m, s = divmod(secs, 60)
    if d:
        return f"{d}d {h:02d}h {m:02d}m {s:02d}s"
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m}m {s:02d}s"


USAGE_EVERY = 5 * 60  # s between two looks at /usage, all sessions together (also after a failure)
USAGE_MAX_AGE = 30 * 60  # s: an older answer is not shown


def usage_dir():
    return os.path.dirname(CACHE)


def parse_usage(text):
    """{"pct", "same_reset"} of the "Current week (Fable)" line of /usage, else None."""
    row = re.compile(r"^Current week \(([^)]+)\): (\d+(?:\.\d+)?)% used(?:.*?\bresets (.+))?$", re.M)
    rows = {m.group(1).lower(): (float(m.group(2)), (m.group(3) or "").strip()) for m in row.finditer(text)}
    if "fable" not in rows:
        return None
    pct, resets = rows["fable"]
    return {"pct": pct, "same_reset": bool(resets) and resets == rows.get("all models", (0, ""))[1]}


def refresh_usage():
    """--refresh-usage: ask Claude Code and write usage.json. Runs detached from the status line."""
    import shutil

    run = os.path.join(usage_dir(), "run")  # an empty folder: no project settings
    os.makedirs(run, exist_ok=True)
    exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    # no user settings, no MCP servers: no hooks, no plugins (a second Telegram plugin would take
    # the bot away from the running session) and no status line inside this one
    out = subprocess.run(
        [exe, "-p", "/usage", "--setting-sources", "local", "--strict-mcp-config", "--no-session-persistence"],
        cwd=run, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
    ).stdout.decode("utf-8", "replace")
    if "Current week (" not in out:
        return  # not logged in, offline, or another wording: keep the last answer until it is too old
    tmp = os.path.join(usage_dir(), "usage.json.%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"at": time.time(), "fable": parse_usage(out)}, f)
    os.replace(tmp, os.path.join(usage_dir(), "usage.json"))


def fable_week(seven):
    """The Fable weekly window like the JSON's own ones, from usage.json; starts a refresh when due."""
    now = time.time()
    stamp = os.path.join(usage_dir(), "usage.stamp")
    try:
        due = now - os.path.getmtime(stamp) >= USAGE_EVERY
    except OSError:
        due = True
    if due:
        try:
            os.makedirs(usage_dir(), exist_ok=True)
            with open(stamp, "w"):  # first: the other sessions see that somebody is on it
                pass
            os.utime(stamp)
            opts = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "--refresh-usage"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **opts,
            )
        except OSError:
            pass
    try:
        with open(os.path.join(usage_dir(), "usage.json"), encoding="utf-8") as f:
            u = json.load(f)
        if not 0 <= now - u["at"] <= USAGE_MAX_AGE or not u["fable"]:
            return None
        resets = get(seven, "resets_at") if u["fable"]["same_reset"] else None
        if resets and u["at"] < resets <= now:
            return None  # read before the week started again
        return {"used_percentage": u["fable"]["pct"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def limit(label, window):
    pct = get(window, "used_percentage")
    if pct is None:
        return None
    text = f"{label} {color_for(pct)}{pct:.0f}%{RESET}"
    resets = get(window, "resets_at")
    if resets:
        fmt = "%H:%M" if label == "5h" else "%a %d"
        left = countdown(resets - time.time())
        text += f" {DIM}↻ {time.strftime(fmt, time.localtime(resets))} ({left}){RESET}"
    return text
# What says that ultracode was turned on or off, in the transcript (raw bytes; no quotes inside a
# notice, so quoted text cannot match):
#   "Ultracode on (this session only): ..." / "Ultracode off. ..."       /effort, only ultracode changed
#   "Set effort level to max (...): ... · Ultracode on"                  /effort, both changed (2.1.352)
#   ultra_effort_enter / ultra_effort_exit                               written with the next prompt
OUT_MARK = b'"content":"<local-command-stdout>'
EFFORT_MARK = b'"attachment":{"type":"ultra_effort_'
NOTICE = re.compile(
    rb'"content":"<local-command-stdout>(?:Set (?:effort level|model) to [^"\\]{1,900}? \xc2\xb7 )?Ultracode o(n|ff)(?![\w-])'
)
RECORD = re.compile(rb'"attachment":\{"type":"ultra_effort_(enter|exit)"')
NOTICE_MAX = 1200  # bytes kept between reads, so a notice cut in two is still found
CACHE_V = 2  # raise when more notices are recognised: older cache entries are rescanned once
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "claude-statusline-state", "sessmode.json")  # not ~/.cache/claude-statusline: that is where this repo is often cloned


def claude_start(pid=None, proc="/proc"):
    """Start time (epoch s) of the Claude Code process above this one (Linux /proc only), else None.

    "Ultracode on (this session only)" lasts for that process: after a restart (claude --resume)
    it is off again with no "off" notice in the transcript.
    """
    try:
        pid = os.getppid() if pid is None else pid
        with open(os.path.join(proc, "stat"), encoding="utf-8") as f:
            m = re.search(r"^btime (\d+)$", f.read(), re.M)
        if not m:
            return None
        btime = int(m.group(1))
        for _ in range(8):
            if pid <= 1:
                break
            with open(os.path.join(proc, str(pid), "stat"), encoding="utf-8") as f:
                stat = f.read()
            close = stat.rindex(")")
            comm = stat[stat.index("(") + 1 : close]
            fields = stat[close + 2 :].split()  # fields[0] = state (3rd) ... fields[19] = starttime (22nd)
            try:
                with open(os.path.join(proc, str(pid), "cmdline"), "rb") as f:
                    argv0 = os.path.basename(f.read().split(b"\0")[0].decode("utf-8", "replace"))
            except OSError:
                argv0 = ""
            if comm == "claude" or argv0 == "claude":
                return btime + int(fields[19]) / 100.0  # USER_HZ = 100
            pid = int(fields[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def record_time(buf, i):
    """"timestamp" (epoch s) of the transcript line around byte i of buf, else None."""
    start = buf.rfind(b"\n", 0, i) + 1
    end = buf.find(b"\n", i)
    m = re.search(rb'"timestamp":"([^"]{10,40})"', buf[start : end if end >= 0 else len(buf)])
    if not m:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(m.group(1).decode().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def last_signal(buf):
    """(on?, byte offset) of the last ultracode signal in buf, else None."""
    found = []
    for mark, rx, on in ((OUT_MARK, NOTICE, b"n"), (EFFORT_MARK, RECORD, b"enter")):
        i = buf.rfind(mark)
        while i >= 0:
            m = rx.match(buf, i)
            if m:
                found.append((i, m.group(1) == on))
                break
            i = buf.rfind(mark, 0, i + len(mark) - 1)
    if not found:
        return None
    i, on = max(found)
    return on, i


def ultracode_on(transcript, since=None):
    """Last "Ultracode on/off" signal in the transcript; only the bytes added since last time are read.

    An "on" older than the running claude process (since, default claude_start()) is stale.
    """
    start = claude_start() if since is None else since

    def fresh(r):
        ts = r.get("at")
        return bool(r.get("ultra")) and not (start and isinstance(ts, (int, float)) and ts < start)

    try:
        size = os.path.getsize(transcript)
    except OSError:
        return False
    try:
        with open(CACHE, encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    rec = cache.get(transcript)
    if not isinstance(rec, dict) or not isinstance(rec.get("pos"), int) or rec["pos"] > size:
        rec = {"pos": 0, "ultra": False}
    if rec.get("v") != CACHE_V:  # new file, or an older cache entry: scan from the start
        rec = {"pos": 0, "ultra": False, "at": None}
    if rec["pos"] == size:
        return fresh(rec)
    ultra, ts, pos, keep = bool(rec.get("ultra")), rec.get("at"), rec["pos"], NOTICE_MAX
    try:
        with open(transcript, "rb") as f:
            f.seek(max(0, pos - keep))
            tail = b""
            while True:
                chunk = f.read(8 << 20)
                if not chunk:
                    break
                buf = tail + chunk
                hit = last_signal(buf)
                if hit:
                    ultra = hit[0]
                    when = record_time(buf, hit[1])
                    ts = when if when is not None else ts
                tail = buf[-keep:]
    except OSError:
        return fresh({"ultra": ultra, "at": ts})
    rec = {"v": CACHE_V, "pos": size, "ultra": ultra, "at": ts}
    cache[transcript] = rec
    if len(cache) > 50:
        for k in list(cache)[: len(cache) - 50]:
            del cache[k]
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + ".%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, CACHE)
    except OSError:
        pass
    return fresh(rec)
    rec = {"pos": size, "ultra": ultra}
    cache[transcript] = rec
    if len(cache) > 50:
        for k in list(cache)[: len(cache) - 50]:
            del cache[k]
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + ".%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, CACHE)
    except OSError:
        pass
    return ultra


def permission_mode(transcript):
    """permissionMode of the newest transcript record that has one (last 256 KB only)."""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - (256 << 10)))
            buf = f.read()
    except OSError:
        return None
    m = None
    for m in re.finditer(rb'"permissionMode":"([A-Za-z]{1,24})"', buf):
        pass
    return m.group(1).decode() if m else None


def workflows(transcript, idle_s=15 * 60):
    """(running workflow runs, their agents still working) of this session."""
    sess = transcript[:-6] if transcript.endswith(".jsonl") else transcript
    root = os.path.join(sess, "subagents", "workflows")
    runs = agents = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0, 0
    now = time.time()
    for run in names:
        journal = os.path.join(root, run, "journal.jsonl")
        if not run.startswith("wf_") or os.path.exists(os.path.join(sess, "workflows", run + ".json")):
            continue
        try:
            if now - os.path.getmtime(journal) > idle_s:
                continue
            with open(journal, "rb") as f:
                text = f.read(4 << 20)
        except OSError:
            continue
        runs += 1
        agents += max(0, text.count(b'"type":"started"') - text.count(b'"type":"result"'))
    return runs, agents


def workflow_size():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    try:
        with open(os.path.join(base, ".claude.json"), encoding="utf-8") as f:
            v = json.load(f).get("workflowSizeGuideline")
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, str) and re.fullmatch(r"[\w-]{1,24}", v) else None




if sys.argv[1:] == ["--refresh-usage"]:
    try:
        refresh_usage()
    except (OSError, subprocess.SubprocessError):
        pass
    sys.exit(0)

data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig").strip() or "{}")  # tolerate a BOM / empty input
sep = f" {DIM}·{RESET} "

# Line 1: where am I, which model
cwd = get(data, "workspace", "current_dir") or data.get("cwd") or ""
folder = os.path.basename(cwd.rstrip("/\\")) or cwd
line1 = [f"{CYAN}{folder}{RESET}"]
branch = git_info(cwd) if cwd else None
if branch:
    line1.append(f"{MAGENTA}{branch}{RESET}")
model = get(data, "model", "display_name")
if model:
    effort = get(data, "effort", "level")
    line1.append(model + (f" {DIM}({effort}){RESET}" if effort else ""))
transcript = data.get("transcript_path")
if isinstance(transcript, str) and transcript:
    if ultracode_on(transcript):
        size = workflow_size()
        line1.append(f"{MAGENTA}⚡ultracode{RESET}" + (f" {DIM}({size}){RESET}" if size else ""))
    mode = permission_mode(transcript)
    if mode and mode != "default":
        line1.append(f"{YELLOW if mode in ('auto', 'acceptEdits') else RED if mode.startswith('bypass') else CYAN}{mode}{RESET}")
    runs, busy = workflows(transcript)
    if runs:
        line1.append(f"{MAGENTA}wf {runs}{RESET}" + (f" {DIM}· {busy} agent{'s' if busy != 1 else ''}{RESET}" if busy else ""))
if data.get("fast_mode"):
    line1.append(f"{YELLOW}fast{RESET}")
agent = get(data, "agent", "name")
if agent:
    line1.append(f"agent:{agent}")
if get(data, "vim", "mode"):
    line1.append(get(data, "vim", "mode"))

# Line 2: how much have I used
line2 = []
pct = get(data, "context_window", "used_percentage")
if pct is not None:
    ctx = f"ctx {bar(pct)} {pct:.0f}%"
    used = (get(data, "context_window", "total_input_tokens") or 0) + (
        get(data, "context_window", "total_output_tokens") or 0
    )
    size = get(data, "context_window", "context_window_size")
    if used and size:
        ctx += f" {DIM}({tokens(used)}/{tokens(size)}){RESET}"
    line2.append(ctx)
for label, key in (("5h", "five_hour"), ("7d", "seven_day")):
    text = limit(label, get(data, "rate_limits", key))
    if text:
        line2.append(text)
if get(data, "rate_limits"):  # subscription plans only
    text = limit("Fable", fable_week(get(data, "rate_limits", "seven_day")))
    if text:
        line2.append(text)
cost = get(data, "cost", "total_cost_usd")
if cost is not None:
    line2.append(f"${cost:.2f}")
duration = get(data, "cost", "total_duration_ms")
if duration:
    mins = int(duration // 60000)
    line2.append(f"{mins // 60}h{mins % 60:02d}m" if mins >= 60 else f"{mins}m")
added, removed = get(data, "cost", "total_lines_added"), get(data, "cost", "total_lines_removed")
if added or removed:
    line2.append(f"{GREEN}+{added or 0}{RESET}/{RED}-{removed or 0}{RESET}")

print(sep.join(line1))
if line2:
    print(sep.join(line2))

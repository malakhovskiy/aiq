"""Command mode: an answer that is safe to hand to a shell, as in aiq '...' | bash.

Two problems are solved here. The first is noticing that stdout is read by a
shell: a pipe looks the same whether bash, less or $(...) is at the other end,
so the process table is consulted for a shell started in the same pipeline.
The second is making sure that only a command is ever printed: the model must
put it in a fenced block, and anything else is refused rather than guessed at.

On Windows the first problem has no answer: iex runs inside PowerShell, so there
is no process to find. Command mode is asked for with --exec there, and the
process table only tells which shell aiq was started from.
"""

from __future__ import annotations

import os
import platform
import re
import stat
import subprocess
import sys

from .errors import ModelError

SHELLS = ("bash", "sh", "zsh", "dash", "ksh")
DEFAULT_SHELL = "bash"
# iex runs its input line by line, so a block spread over several lines would
# fall apart and its body could run on its own. One line is all these may get.
ONE_LINE_SHELLS = {
    "powershell": "Windows PowerShell 5.1 (no &&, || or ternary operator)",
    "pwsh": "PowerShell 7",
    "cmd": "cmd.exe (as typed at the prompt: %i in a for loop, not %%i)",
}
ALL_SHELLS = SHELLS + tuple(ONE_LINE_SHELLS)
FENCE = re.compile(r"^[ \t]*```[^\n`]*\n(.*?)^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL)


def reads_script_from_stdin(command_line: str) -> str | None:
    """The shell name when command_line is a shell fed by a pipe, else None.

    "bash" and "bash -ex" qualify; "bash build.sh", "bash -c ..." and the
    interactive or login shells people type into do not.
    """
    words = command_line.split()
    name = os.path.basename(words[0]) if words else ""
    if name not in SHELLS:
        return None
    rest = iter(words[1:])
    for word in rest:
        if word.startswith("--"):
            continue
        if not word.startswith(("-", "+")):
            return None
        if "c" in word or "i" in word:
            return None
        if "s" in word:
            return name
        if word.endswith(("o", "O")):
            next(rest, None)  # -o pipefail
    return name


def find_shell(table: str, pid: int, ppid: int, pgid: int) -> str | None:
    """Look for a shell in our pipeline in "pid ppid pgid args" lines.

    Members of one pipeline share both the parent and the process group.
    """
    for line in table.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4 or not all(f.isdigit() for f in fields[:3]):
            continue
        if int(fields[0]) == pid or (int(fields[1]), int(fields[2])) != (ppid, pgid):
            continue
        name = reads_script_from_stdin(fields[3])
        if name:
            return name
    return None


def piped_shell(stream) -> str | None:
    """Name of the shell reading stream, or None when there is none to be seen."""
    try:
        mode = os.fstat(stream.fileno()).st_mode
        if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
            return None
        done = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,args="],
                              capture_output=True, text=True, errors="replace",
                              timeout=5, check=False)
        return find_shell(done.stdout, os.getpid(), os.getppid(), os.getpgrp())
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None


def windows_processes() -> dict[int, tuple[int, str]]:  # pragma: no cover - Windows only
    """Every process as pid -> (parent pid, executable name), from the Win32 API."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel32, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot == wintypes.HANDLE(-1).value:
        raise OSError("cannot list processes")
    table = {}
    try:
        entry = Entry(dwSize=ctypes.sizeof(Entry))
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return table


def ancestor_shell(table: dict[int, tuple[int, str]], pid: int) -> str | None:
    """The nearest shell above pid; launchers such as aiq.exe sit in between."""
    seen = set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid, executable = table[pid]
        name = executable.lower().removesuffix(".exe")
        if name in ALL_SHELLS:
            return name
    return None


def current_shell() -> str:
    """The shell to write for when --exec is given without --shell."""
    if sys.platform != "win32":
        return DEFAULT_SHELL
    try:
        return ancestor_shell(windows_processes(), os.getpid()) or "powershell"
    except (OSError, AttributeError):
        return "powershell"


def match_console_encoding(stream, shell: str) -> None:
    """Write what the next program in a Windows pipeline will decode.

    Python encodes piped output with the ANSI code page, while PowerShell and
    cmd read it with the console one, which garbles any non-ASCII file name.
    With a UTF-8 console, cmd reads its input byte by byte and garbles it in any
    case, so there only ASCII is let through: better no command than one that
    runs on the wrong file.
    """
    if sys.platform != "win32" or stream.isatty():
        return
    import ctypes

    page = ctypes.windll.kernel32.GetConsoleOutputCP()
    if page and hasattr(stream, "reconfigure"):
        utf8 = "ascii" if shell == "cmd" else "utf-8"
        stream.reconfigure(encoding=utf8 if page == 65001 else "cp" + str(page))


def command_prompt(shell: str) -> str:
    """System prompt that asks for one runnable command and nothing else."""
    system = platform.system()
    if shell in ("powershell", "cmd"):
        system = "Windows"  # they exist nowhere else, whatever aiq itself runs on
    if system == "Darwin":
        system = "macOS (BSD userland: GNU-only options do not exist; bash is 3.2)"
    return (
        "You translate a request into a command. Your answer is piped into "
        + ONE_LINE_SHELLS.get(shell, shell)
        + " on " + (system or "a Unix system") + " and runs immediately in the user's "
        "current directory, without review. Reply with exactly one Markdown code block "
        "holding " + ("a command on a single line" if shell in ONE_LINE_SHELLS
                      else "the command or a short script")
        + ", and no text outside it. Give one solution, "
        "not alternatives. Do not use placeholders, sudo or interactive programs unless "
        "asked for. Never delete, overwrite or change anything the request does not "
        "explicitly ask to change. If the request cannot be done or is missing a detail, "
        "reply with one sentence and no code block.")


def extract_command(text: str, finish_reason: str | None = None,
                    shell: str = DEFAULT_SHELL) -> str:
    """The command in a model answer; raises ModelError unless there is exactly one."""
    if finish_reason == "length":
        raise ModelError("the command was cut off, so it was not printed",
                         hint="raise --max-tokens, or try --thinking off")
    text = text.replace("\r\n", "\n").strip()
    blocks = [block.strip("\n") for block in FENCE.findall(text + "\n")]
    if not blocks and re.fullmatch(r"`[^`\n]+`", text):
        blocks = [text.strip("`")]
    if len(blocks) != 1 or not blocks[0].strip():
        reason = "several commands" if len(blocks) > 1 else "no command"
        raise ModelError("the model returned " + reason + ", so nothing was printed:\n" + text,
                         hint="rephrase the request, or pass --no-exec for a normal answer")
    if shell in ONE_LINE_SHELLS and "\n" in blocks[0]:
        raise ModelError("the command spans several lines, which " + shell
                         + " would run one by one, so nothing was printed:\n" + blocks[0],
                         hint="ask again, or ask for a one-liner")
    return blocks[0]

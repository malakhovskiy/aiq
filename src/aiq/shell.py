"""Command mode: an answer that is safe to hand to a shell, as in aiq '...' | bash.

Two problems are solved here. The first is noticing that stdout is read by a
shell: a pipe looks the same whether bash, less or $(...) is at the other end,
so the process table is consulted for a shell started in the same pipeline.
The second is making sure that only a command is ever printed: the model must
put it in a fenced block, and anything else is refused rather than guessed at.
"""

from __future__ import annotations

import os
import platform
import re
import stat
import subprocess

from .errors import ModelError

SHELLS = ("bash", "sh", "zsh", "dash", "ksh")
DEFAULT_SHELL = "bash"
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


def command_prompt(shell: str) -> str:
    """System prompt that asks for one runnable command and nothing else."""
    system = platform.system()
    if system == "Darwin":
        system = "macOS (BSD userland: GNU-only options do not exist; bash is 3.2)"
    return (
        "You translate a request into a command. Your answer is piped into " + shell
        + " on " + (system or "a Unix system") + " and runs immediately in the user's "
        "current directory, without review. Reply with exactly one Markdown code block "
        "holding the command or a short script, and no text outside it. Give one solution, "
        "not alternatives. Do not use placeholders, sudo or interactive programs unless "
        "asked for. Never delete, overwrite or change anything the request does not "
        "explicitly ask to change. If the request cannot be done or is missing a detail, "
        "reply with one sentence and no code block.")


def extract_command(text: str, finish_reason: str | None = None) -> str:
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
    return blocks[0]

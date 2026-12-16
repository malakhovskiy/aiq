"""Command line interface for aiq.

    aiq 'how do I watch a markdown file?'
    git log --oneline -20 | aiq "what happened in these commits?"
    aiq --thinking off 'explain CAP theorem'
    aiq --continue 'and now shorter'
    aiq 'show me the size of directories here' | bash
    aiq doctor
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import sys
import time
from dataclasses import replace

from . import __version__
from .client import ChatClient, Completion, endpoints
from .config import (EFFORTS, THINKING_VALUES, Provider, Settings,
                     config_candidates, find_config_file, known_providers,
                     load_toml, resolve)
from .credentials import mask, resolve_api_key
from .errors import AiqError, CredentialError, ModelError, UsageError
from .history import append_turn, clear
from .history import load as load_history
from .shell import (ALL_SHELLS, command_prompt, current_shell, extract_command,
                    match_console_encoding, piped_shell)

COMMANDS = ("doctor", "config", "models", "history")
STDIN_LIMIT = 60000
CONTEXT_MARKER = "Context from stdin:"
FENCE = chr(96) * 3

EXAMPLES = """examples:
  aiq 'how do I watch a markdown file?'
  aiq how do I watch a markdown file          quotes are optional
  cat error.log | aiq 'what is broken?'        stdin becomes the question
  cat main.py | aiq 'what does this do'        stdin becomes the context
  aiq --thinking off 'quick question'          faster, no reasoning tokens
  aiq --continue 'and now shorter'             keeps the previous exchange
  aiq 'size of directories here' | bash        prints only the command, bash runs it
  aiq --exec 'size of directories here'        prints only the command
  aiq --exec 'size of directories here' | iex  the same in PowerShell
  aiq doctor                                   what aiq would do, and why
"""


class Indicator:
    """A dim placeholder shown while waiting for the first token, tty only."""

    def __init__(self, enabled: bool, label: str, stream=None) -> None:
        self.enabled = enabled
        self.label = label
        self.stream = stream or sys.stderr
        self.shown = False

    def start(self) -> None:
        if not self.enabled or self.shown:
            return
        try:
            self.stream.write(chr(27) + "[2m" + self.label + chr(27) + "[0m")
            self.stream.flush()
            self.shown = True
        except OSError:
            self.enabled = False

    def stop(self) -> None:
        if not self.enabled or not self.shown:
            return
        try:
            self.stream.write(chr(13) + chr(27) + "[2K")
            self.stream.flush()
        except OSError:
            pass
        self.shown = False


def reader_gone(exc: OSError) -> bool:
    """True when stdout was closed by its reader; Windows calls that EINVAL."""
    return isinstance(exc, BrokenPipeError) or (sys.platform == "win32"
                                                and exc.errno == errno.EINVAL)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aiq",
        description="Ask an AI model from the terminal.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="*", help="the question; quotes are optional")
    parser.add_argument("-p", "--provider", help="provider name from the config file")
    parser.add_argument("-m", "--model", help="model id for that provider")
    parser.add_argument("-s", "--system", help="override the system prompt")
    parser.add_argument("-t", "--temperature", type=float, help="sampling temperature")
    parser.add_argument("--max-tokens", dest="max_tokens", type=int,
                        help="answer budget, thinking included (default 4096)")
    parser.add_argument("--timeout", type=float, help="request timeout in seconds")
    parser.add_argument("--effort", choices=EFFORTS, help="reasoning effort, if supported")
    parser.add_argument("--thinking", choices=THINKING_VALUES, const="on", nargs="?",
                        help="let the model reason (on), forbid it (off) or leave it to "
                             "the provider (auto)")
    parser.add_argument("--no-thinking", dest="thinking", action="store_const", const="off",
                        help="shortcut for --thinking off")
    parser.add_argument("--show-thinking", dest="show_thinking", action="store_true",
                        help="stream the reasoning to stderr while it arrives")
    parser.add_argument("-c", "--continue", dest="continue_chat", action="store_true",
                        help="continue the previous conversation")
    parser.add_argument("--new", action="store_true", help="ignore the stored conversation")
    parser.add_argument("--no-stream", dest="no_stream", action="store_true",
                        help="print the answer only when it is complete")
    parser.add_argument("--json", dest="json_out", action="store_true",
                        help="print the answer as JSON")
    parser.add_argument("--exec", dest="exec_mode", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="print only a runnable command, never run it; on by itself "
                             "when the output is piped into a shell")
    parser.add_argument("--shell", choices=ALL_SHELLS,
                        help="write the command for this shell; implies --exec")
    parser.add_argument("-q", "--quiet", action="store_true", help="no status messages")
    parser.add_argument("--show-model", dest="show_model", action="store_true",
                        help="report the model and the elapsed time on stderr")
    parser.add_argument("--config", help="path to an alternative config file")
    parser.add_argument("-V", "--version", dest="version", action="store_true",
                        help="print the version and exit")
    return parser


def read_stdin() -> str:
    if sys.stdin.isatty():
        return ""
    try:
        return sys.stdin.read()
    except Exception:  # noqa: BLE001 - a broken pipe must not lose the answer
        return ""


def compose_question(args, piped: str) -> str:
    question = " ".join(args.question).strip()
    if not question and piped.strip():
        return piped.strip()[:STDIN_LIMIT]
    if not question:
        raise UsageError("empty question; try: aiq 'how do I watch a markdown file?'")
    if piped.strip():
        return (question + chr(10) + chr(10) + CONTEXT_MARKER + chr(10) + FENCE + chr(10)
                + piped.strip()[:STDIN_LIMIT] + chr(10) + FENCE)
    return question


def build_messages(settings, question: str, continue_chat: bool, new_chat: bool) -> list:
    messages = [{"role": "system", "content": settings.system_prompt}]
    if continue_chat and not new_chat and settings.history:
        for item in load_history(settings.history_path)[-20:]:
            messages.append({"role": item["role"], "content": str(item.get("content", ""))})
    messages.append({"role": "user", "content": question})
    return messages


def command_shell(args, out) -> str | None:
    """The shell to write a command for, or None for an ordinary answer."""
    if args.shell and args.exec_mode is False:
        raise UsageError("--shell and --no-exec cannot be combined")
    wanted = bool(args.exec_mode or args.shell)
    if args.json_out:
        if wanted:
            raise UsageError("--exec and --json cannot be combined")
        return None
    if args.exec_mode is False:
        return None
    return args.shell or piped_shell(out) or (current_shell() if wanted else None)


def run_aiq(args, settings, warnings, out, err) -> int:
    shell = command_shell(args, out)
    question = compose_question(args, read_stdin())
    if shell:
        # The configured prompt shapes prose; only an explicit -s still applies.
        prompt = command_prompt(shell) + (chr(10) + args.system if args.system else "")
        settings = replace(settings, system_prompt=prompt)
    for warning in warnings:
        err.write("aiq: " + warning + chr(10))

    try:
        api_key, key_source = resolve_api_key(settings.provider)
    except CredentialError as exc:
        err.write("aiq: " + str(exc) + chr(10))
        return exc.exit_code

    messages = build_messages(settings, question, args.continue_chat, args.new)
    color = settings.use_color(err)
    plain = args.quiet or args.json_out
    thinking_shown = bool(args.show_thinking and not plain)
    indicator = Indicator(bool(color and settings.stream and not plain), "thinking...", err)

    def dim(text: str) -> str:
        return chr(27) + "[2m" + text + chr(27) + "[0m" if color else text

    printed = False

    def on_text(piece: str) -> None:
        nonlocal printed
        printed = True
        indicator.stop()
        try:
            out.write(piece)
            out.flush()
        except OSError as exc:
            if reader_gone(exc):  # one name for it, so the client can tell it apart
                raise BrokenPipeError from exc
            raise

    def on_thinking(piece: str) -> None:
        if thinking_shown:
            indicator.stop()
            err.write(dim(piece))
            err.flush()

    indicator.start()
    started = time.time()
    # With --json nothing may touch stdout before the document itself, so the
    # tokens are collected silently instead of being printed as they arrive. A
    # shell runs each line as it comes in, so it must never see a partial answer.
    live_output = bool(settings.stream and not args.json_out and not shell)
    client = ChatClient(settings, settings.provider, api_key,
                        on_text=on_text if live_output else None,
                        on_thinking=on_thinking)
    try:
        result: Completion = client.complete(messages)
        command = (extract_command(result.text, result.finish_reason, shell)
                   if shell else "")
    except AiqError as exc:
        indicator.stop()
        if printed:  # end the partial answer, so the error gets its own line
            out.write(chr(10))
            out.flush()
        err.write("aiq: " + str(exc) + chr(10))
        return exc.exit_code
    except KeyboardInterrupt:
        indicator.stop()
        err.write(chr(10) + "aiq: interrupted" + chr(10))
        return 130
    indicator.stop()

    if shell:
        if not plain and not out.isatty():  # show what the shell is about to run
            err.write("".join("+ " + line + chr(10) for line in command.splitlines()))
            err.flush()
        match_console_encoding(out, shell)
        try:
            out.write(command + chr(10))
        except UnicodeEncodeError as exc:
            raise ModelError("this command cannot be piped with the current console code page:\n"
                             + command, hint="use PowerShell for this one" if shell == "cmd"
                             else "switch the console to UTF-8 first: chcp 65001") from exc
    elif args.json_out:
        out.write(json.dumps({"provider": settings.provider.name, "model": result.model,
                              "answer": result.text, "thinking": result.thinking or None,
                              "finish_reason": result.finish_reason},
                             ensure_ascii=False, indent=2) + chr(10))
    elif not settings.stream:
        out.write(result.text + chr(10))
    else:
        out.write(chr(10))
    out.flush()

    if args.show_model and not plain:
        err.write(dim("(" + result.model + ", " + ("%.1f" % (time.time() - started))
                      + "s, key from " + key_source + ")") + chr(10))
    if settings.history:
        # Store exactly what was in context, so a --new answer becomes the
        # first turn of the next conversation rather than being dropped.
        append_turn(settings.history_path, question, result.text,
                    previous=[dict(m) for m in messages[1:-1]])
    return 0


def _probe(url: str, timeout: float) -> str:
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, method="GET",  # noqa: S310 - http(s) URLs only
                                     headers={"User-Agent": "aiq-doctor/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=min(10.0, timeout)) as response:  # noqa: S310
            return "reachable, HTTP " + str(response.status)
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 405, 415):
            return "reachable, HTTP " + str(exc.code) + " (GET is fine, POST is what counts)"
        return "HTTP " + str(exc.code)
    except OSError as exc:
        return "unreachable: " + str(exc)


def run_doctor(args, settings, warnings, out, err) -> int:
    import platform

    code = 0
    out.write("aiq " + __version__ + chr(10))
    out.write("python        " + platform.python_version() + " (" + sys.executable + ")"
              + chr(10))
    for line in settings.describe():
        out.write(line + chr(10))
    for warning in warnings:
        err.write("aiq: " + warning + chr(10))

    try:
        key, source = resolve_api_key(settings.provider)
        out.write("key present     yes (" + mask(key) + ") from " + source + chr(10))
    except CredentialError as exc:
        code = exc.exit_code
        out.write("key present     NO" + chr(10))
        err.write("aiq: " + str(exc) + chr(10))

    for url in endpoints(settings.provider.base_url):
        out.write("endpoint      " + _probe(url, settings.timeout) + "  " + url + chr(10))

    if getattr(args, "live", False):
        started = time.time()
        try:
            client = ChatClient(settings, settings.provider,
                                resolve_api_key(settings.provider)[0])
            result = client.complete([{"role": "user", "content": "Reply with one word: ok"}])
            out.write("live call     ok in " + ("%.1f" % (time.time() - started)) + "s: "
                      + result.text[:60] + chr(10))
        except AiqError as exc:
            err.write("aiq: live call failed: " + str(exc) + chr(10))
            return exc.exit_code

    out.write(chr(10) + "config files  " + ", ".join(str(p) for p in config_candidates())
              + chr(10))
    out.write("history file  " + str(settings.history_path) + chr(10))
    return code


STARTER_CONFIG = """# aiq configuration - see docs/configuration.md for every supported key.
default_provider = "openai"

# [providers.openai]
# base_url = "https://api.openai.com/v1"
# api_key_env = "OPENAI_API_KEY"
# model = "gpt-4o-mini"
# models = ["gpt-4o-mini", "gpt-4.1-mini"]
# reasoning_toggle = "reasoning_effort"

# Any OpenAI-compatible gateway works the same way. For a vLLM style server
# that emits thinking tokens, declare how to switch them off:
#
# [providers.local-gateway]
# display_name = "team gateway"
# base_url = "https://gateway.example.com/"
# api_key_env = "TEAM_GATEWAY_API_KEY"
# model = "my-model"
# reasoning_toggle = "chat_template_kwargs"
"""


def run_config(args, settings, warnings, out, err) -> int:
    if getattr(args, "config_init", False):
        target = config_candidates()[0]
        if target.exists() and not getattr(args, "force", False):
            err.write("aiq: " + str(target) + " already exists (pass --force to overwrite)"
                      + chr(10))
            return 2
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.write_text(STARTER_CONFIG, encoding="utf-8")
        out.write("wrote " + str(target) + chr(10))
        return 0
    for line in settings.describe():
        out.write(line + chr(10))
    return 0


def run_models(args, settings, warnings, out, err) -> int:
    path = find_config_file(getattr(args, "config", None))
    table = {}
    if path is not None:
        table = load_toml(path).get("providers", {}) or {}
    for name, provider in sorted(known_providers(table).items()):
        selected = provider.name == settings.provider.name
        default = provider.model or (settings.model if selected else None)
        out.write(("*" if selected else " ") + " " + name.ljust(16)
                  + (provider.base_url or "").ljust(40)
                  + (default or "(no default model)") + chr(10))
        for model in provider.models:
            out.write(" " * 18 + "- " + model + chr(10))
    out.write(chr(10) + "* selected provider; config: " + (str(path) if path else "(none)")
              + chr(10))
    return 0


def run_history(args, settings, warnings, out, err) -> int:
    if getattr(args, "clear", False):
        clear(settings.history_path)
        out.write("cleared " + str(settings.history_path) + chr(10))
        return 0
    messages = load_history(settings.history_path)
    out.write("history file  " + str(settings.history_path) + chr(10))
    out.write("messages      " + str(len(messages)) + chr(10))
    for item in messages[-4:]:
        text = str(item.get("content", "")).replace(chr(10), " ")
        out.write("  " + item["role"].ljust(9) + " " + text[:70]
                  + ("..." if len(text) > 70 else "") + chr(10))
    return 0


RUNNERS = {
    "aiq": run_aiq,
    "doctor": run_doctor,
    "config": run_config,
    "models": run_models,
    "history": run_history,
}


def parse_command(argv=None) -> tuple:
    """Split the leading subcommand off, if there is one."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in COMMANDS:
        return argv[0], argv[1:]
    return "aiq", argv


def main(argv=None) -> int:
    command, rest = parse_command(argv)
    parser = build_parser()
    if command == "doctor":
        parser.add_argument("--live", action="store_true",
                            help="also send a one token completion to the model")
    elif command == "config":
        parser.add_argument("--init", dest="config_init", action="store_true",
                            help="write a commented starter config file")
        parser.add_argument("--force", action="store_true",
                            help="with --init, overwrite an existing file")
    elif command == "history":
        parser.add_argument("--clear", action="store_true", help="delete the stored history")
    args = parser.parse_args(rest)
    if command != "aiq" and args.question:
        # No command takes words, so "history of rome" is an unquoted question.
        args = build_parser().parse_args([command] + rest)
        command = "aiq"

    out, err = sys.stdout, sys.stderr
    if command == "aiq" and getattr(args, "version", False):
        out.write("aiq " + __version__ + chr(10))
        return 0

    # A brand new machine has no config file and no exported key. That must not
    # stop the very commands that get you out of that state: writing the starter
    # file, listing the presets, or clearing the history file.
    lenient = (command in ("models", "history")
               or (command == "config" and getattr(args, "config_init", False)))
    try:
        settings, warnings = resolve({
            "provider": args.provider, "model": args.model, "system": args.system,
            "temperature": args.temperature, "max_tokens": args.max_tokens,
            "timeout": args.timeout, "effort": args.effort, "thinking": args.thinking,
            "no_stream": args.no_stream, "config": args.config,
        })
    except AiqError as exc:
        if not lenient:
            err.write("aiq: " + str(exc) + chr(10))
            return exc.exit_code
        settings = Settings(provider=Provider(name="(no provider)"), model="(no model)")
        warnings = [str(exc)]

    try:
        return RUNNERS[command](args, settings, warnings, out, err)
    except AiqError as exc:
        err.write("aiq: " + str(exc) + chr(10))
        return exc.exit_code
    except OSError as exc:
        if not reader_gone(exc):
            raise
        # A pager closed early, which is not an error.
        # Python flushes stdout once more on exit and would complain about it.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, out.fileno())
        os.close(devnull)
        return 0
    except KeyboardInterrupt:
        err.write(chr(10) + "aiq: interrupted" + chr(10))
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""Talk to the agent by voice (ADR-0014). Run it as ``anydive voice``.

Shows the mic pill. Hold right Option (or click the pill) and say a task; it runs. While it
runs, hold the key again to correct it. Ctrl-C quits. Keys come from the environment or
--env-file, never from flags:

    anydive --env-file ~/.anydive/env voice --executor-url ws://127.0.0.1:7878/v0/session

Each run's outcome is printed as JSON (no secrets). The microphone is open only while you
hold the key, after a click, or in hands-free mode.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from anydive.loop.agent import Budgets
from anydive.loop.live import summary
from anydive.loop.run import run_task
from anydive.proto import InstructionSource
from anydive.voice.front import VoiceSession
from anydive.voice.helper import SubprocessHelper, VoiceHelperError, find_helper, helper_args


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="anydive voice",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--executor-url", default=None, help="default: ANYDIVE_EXECUTOR_URL / config")
    p.add_argument("--model", default=None, help="provider:model, default from config")
    p.add_argument("--target", default="macos", choices=["macos", "browser"])
    p.add_argument("--start-url", default=None)
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument("--max-minutes", type=float, default=5.0)
    p.add_argument("--max-cost", type=float, default=0.50, help="USD per run")
    p.add_argument("--hotkey", default="right_option", help="right_option|right_command|...")
    p.add_argument("--hands-free", action="store_true", help="start with the mic open")
    p.add_argument(
        "--summon-key", default=None, help="prompt key, e.g. option+space (default) or off"
    )
    p.add_argument("--locale", default=None, help="speech model language, e.g. en-GB")
    p.add_argument("--shim", default=None, help="path to anydive-shim (default: as the executor)")
    p.add_argument("--input-file", type=Path, default=None, help="test aid: play a file as mic")
    p.add_argument("--once", action="store_true", help="exit after the first run")
    p.add_argument("--listen-only", action="store_true", help="print transcripts, run nothing")
    p.add_argument("--trace", type=Path, default=None)
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


class Console:
    """Prints the helper's messages: one live line while speaking, one line per final."""

    def __init__(self, out: TextIO = sys.stderr) -> None:
        self._out = out
        self._live = False

    def __call__(self, message: dict[str, Any]) -> None:
        kind = message.get("event")
        if kind == "ready":
            key = str(message.get("hotkey", "")).replace("_", " ")
            mode = "hands-free" if message.get("hands_free") else f"hold {key} to talk"
            self._line(f"voice ready ({message.get('locale')}): {mode}, or click the pill")
        elif kind == "partial":
            self._out.write(f"\r\033[Khearing: {message.get('text', '')}")
            self._out.flush()
            self._live = True
        elif kind == "final":
            text = message.get("text") or "(nothing heard)"
            self._line(f"heard: {text}  [{message.get('final_ms')} ms after you stopped]")
        elif kind == "typed":
            self._line(f"typed: {message.get('text', '')}")
        elif kind == "error":
            self._line(f"voice: {message.get('code')}: {message.get('detail')}")

    def _line(self, text: str) -> None:
        prefix = "\r\033[K" if self._live else ""
        self._live = False
        self._out.write(prefix + text + "\n")
        self._out.flush()


async def serve(args: argparse.Namespace, voice: VoiceSession) -> int:
    """Waits for spoken tasks and runs them until Ctrl-C (or one run with --once)."""
    spoken = voice.instructions()
    status = 0
    while True:
        waiter = asyncio.ensure_future(anext(spoken))
        ended = asyncio.ensure_future(voice.ended.wait())
        done, _ = await asyncio.wait({waiter, ended}, return_when=asyncio.FIRST_COMPLETED)
        if waiter not in done:
            waiter.cancel()
            print("voice helper exited", file=sys.stderr)
            return 1
        ended.cancel()
        event = waiter.result()
        if args.listen_only:
            print(json.dumps({"instruction": event.text, "source": str(event.source)}))
            if args.once:
                return 0
            continue
        await voice.set_running(event.text)
        try:
            outcome = await run_task(
                event.text,
                executor_url=args.executor_url,
                model=args.model,
                target=args.target,
                start_url=args.start_url,
                budgets=Budgets(args.max_steps, args.max_minutes, args.max_cost),
                trace_path=args.trace,
                voice=voice,
                instruction_source=InstructionSource.VOICE,
            )
        finally:
            await voice.set_running(None)
        print(json.dumps(summary(outcome), indent=2))
        status = 0 if outcome.success else 1
        if args.once:
            return status


async def amain(args: argparse.Namespace) -> int:
    try:
        binary = find_helper(args.shim)
    except VoiceHelperError as exc:
        print(exc, file=sys.stderr)
        return 2
    link = SubprocessHelper(
        binary,
        helper_args(
            hotkey=args.hotkey,
            hands_free=args.hands_free,
            locale=args.locale,
            input_file=args.input_file,
            summon_key=args.summon_key,
        ),
    )
    await link.start()
    async with VoiceSession(link, on_message=Console()) as voice:
        return await serve(args, voice)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR)
    try:
        return asyncio.run(amain(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())

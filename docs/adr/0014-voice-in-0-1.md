# ADR-0014: Voice in 0.1 (reverses D-15)

- Status: accepted
- Date: 2026-12-20
- Agent: A-13
- Related: D-1, D-15, C-1, C-6, C-9, ADR-0001, ADR-0006, ADR-0009, ADR-0013

## Context
D-15 kept voice out of version 0.1. On 2026-12-20 the owner reversed that for voice only: "Where
is the mic recording live interface?" The person wants to talk to the agent and see that it is
listening. Version 0.1 therefore ships a live mic interface on screen during runs, with a live
transcript, and spoken input that can start a task or correct the instruction mid-run. The local
action model stays out of 0.1, as D-15 says.

What exists already:
- C-1 `instruction` carries `revision` and `source` (`text`, `voice`, `api`).
- C-6 `VoiceFront` "produces instruction and revision events only".
- The loop (ADR-0009) cancels the in-flight model turn when a new instruction arrives.
- The macOS helper draws an overlay that is click-through and excluded from capture (ADR-0013),
  and needs Accessibility and Screen Recording (`anydive-shim --setup`).

Only `ANTHROPIC_API_KEY` and `OPENROUTER_API_KEY` are available. No new keys.

### Speech-to-text, measured
Five synthetic commands (macOS `say`, converted to 16 kHz mono WAV with `afconvert`, 2.4 to 3.7 s
each), measured on the owner's Mac (macOS 27.0.1, Apple silicon) on 2026-12-20. Latency is from
the end of speech to the final transcript. Cloud models get the whole clip at end of speech (no
streaming audio input exists for them; see below). On-device models are fed in 100 ms chunks at
real-time pace, as a microphone would, and finalised at the end. WER ignores case and punctuation.

| Engine | Where | WER | End of speech to final (median / max) | Partial text while speaking | Cost per audio minute |
| --- | --- | --- | --- | --- | --- |
| Apple `SpeechTranscriber` (SpeechAnalyzer) | on device | 8.0 % | 0.08 s / 0.10 s | yes | 0 |
| Apple `DictationTranscriber` | on device | 10.0 % | 0.07 s / 0.09 s | yes | 0 |
| `mistralai/voxtral-small-24b-2507` | OpenRouter | 0 % | 1.19 s / 1.61 s | no | $0.0049 |
| `google/gemini-3.1-flash-lite` | OpenRouter | 0 % | 1.54 s / 1.66 s | no | $0.0012 |
| `qwen/qwen3.8-omni-flash` | OpenRouter | 0 % | 3.18 s / 5.08 s | no | $0.0010 |
| `xiaomi/mimo-v2.6-flash` | OpenRouter | 12.0 % | 0.95 s / 1.01 s | no | $0.0004 |

What else was checked:
- OpenRouter has no realtime or streaming audio-input endpoint (`/api/v1/realtime` is 404).
  `/api/v1/audio/transcriptions` exists but serves none of the models above. The handover's
  Qwen3.8-Omni-Flash-Realtime is an Alibaba Cloud endpoint, which needs a key we do not have.
- The Anthropic Messages API takes no audio input: an `audio` content block is rejected as
  `invalid_request_error`.
- OpenAI-family models (for example `openai/gpt-audio`) were not tried (D-5).
- `SpeechTranscriber` worked with the Speech Recognition permission never asked
  (`SFSpeechRecognizer.authorizationStatus()` was `notDetermined`). Its English models were
  already installed. The older `SFSpeechRecognizer` needs that extra permission, so we do not use
  it.
- The one on-device error was the synthetic voice's "type hello world" heard as
  "anti-pello world". The cloud models had no errors on these clips. A real voice is expected to
  do better than `say`. Not yet measured with a real voice.

## Decision

**Speech-to-text.** Use Apple's on-device `SpeechTranscriber` (SpeechAnalyzer framework), locale
from the system or `--locale`. It is about 15 times faster to a final transcript than the best
cloud option. It shows partial text while the person speaks, costs nothing, works offline and
sends no audio off the machine. It needs macOS 26 or later. On older macOS the voice helper
reports `unsupported` and voice is off. A cloud fallback (chunked upload to an OpenRouter audio
model, through A-6's provider layer) is possible later. It is not built in 0.1.

**Where the mic and transcriber run.** In a separate process from the existing helper binary:
`anydive-shim --voice`. The brain starts it. It does not use C-5 or the executor:
- The person, the mic and the screen are on the machine that runs the brain. Voice also works
  with the browser target and with any executor.
- No contract changes: no new C-1 message and no new C-5 method. The brain sends the result as
  the existing C-1 `instruction` with `source: voice`.
- Audio never leaves the helper process. Only text crosses to the brain.
- AVAudioEngine plus SpeechAnalyzer in Swift needs no third-party code. Doing it in Python would
  need PortAudio bindings and a VAD library, and would still need Swift for the transcriber.

The voice helper and the brain talk in newline-delimited JSON on the helper's stdin and stdout.
This is a private, versioned channel between two AnyDive processes, not a contract:

| Direction | Message | Fields |
| --- | --- | --- |
| helper to brain | `ready` | `v`, `engine`, `locale`, `hotkey`, `hands_free` |
| helper to brain | `state` | `state`: `idle`, `listening`, `transcribing` |
| helper to brain | `partial` | `utterance` (counter), `text` |
| helper to brain | `final` | `utterance`, `text`, `speech_ms`, `final_ms` (end of speech to final) |
| helper to brain | `error` | `code` (`unsupported`, `mic_denied`, `no_input`, `assets`, `hotkey_unavailable`, `engine`), `detail` |
| brain to helper | `run` | `state`: `idle` or `running`, `label` (optional short task name) |
| brain to helper | `sent` | `utterance`, `as`: `instruction` or `revision` |
| helper to brain | `typed` | `utterance`, `text`: text sent from the summon prompt (ADR-0013); handled like `final`, with source `text` |
| brain to helper | `summon` | none: opens the summon prompt (test aid) |
| brain to helper | `quit` | none |

**Listening.** The mic is open only while the person asks for it:
- Push-to-talk: hold the hotkey (default right Option, `--hotkey right_option|right_command|
  right_control|right_shift`). Release ends the utterance.
- Click the mic pill to start; it ends after 0.8 s of silence or on a second click.
- Hands-free: double-tap the hotkey (or start with `--hands-free`). The mic stays open and an
  energy VAD with hysteresis cuts utterances at 0.8 s of silence. Double-tap again to stop.

Nothing is written to disk. Audio is never stored, also with `ANYDIVE_RECORD=1`. The transcript
is stored like any instruction (C-7 `instructions` table, `source` = `voice`).

**Speaking is not a takeover.** The helper's own takeover tap counts every human key. So the voice
helper installs an active HID-level event tap that consumes only the hotkey's own modifier events,
which then never reach the takeover tap or apps. While the voice helper runs, the hotkey does not
work as a normal modifier. Choose another key with `--hotkey` if that matters. Clicking the pill
is still a human mouse action, so mid-run it pauses the run for the usual quiet period (ADR-0009)
before the spoken revision applies. Mid-run, use the hotkey. The stop key (Escape twice) is
unchanged.

**Live interface.** A pill near the bottom centre of the main display, drawn by the voice helper:
- Deep blue (`#1B3F62`) with a cyan (`#6FD9E9`) mic and level meter.
- States: idle ("Hold right ⌥ to talk"), listening (live level meter and live partial text),
  transcribing, and sent (the final text, marked "New task" or "Revision"). The run state is shown
  too ("Running: <label>").
- The pill takes clicks. Nothing else in the helper does.
- It is excluded from frames in two ways. The window's `sharingType` is `none`. The capture
  helper also leaves out every process with its own executable name, which covers the voice
  helper (a one-line additive change to `planExclusions`).

**Instruction semantics (`anydive.voice`).**
- When no run is active, a final utterance starts a run with that text (`source: voice`).
- During a run, a final utterance is a revision. The loop gets the original instruction plus
  `The user then said: "<utterance>"`, raises the revision, sends C-1 `instruction` with
  `source: voice` and cancels the in-flight turn (ADR-0009). Appending keeps short corrections
  like "make it bold" in context.
- Empty or filler-only finals ("um", "uh") are dropped.

**Loop seam.** `AgentLoop` and `run_task` gain `voice: VoiceFront | None` and
`instruction_source`. These are additive keyword arguments. When set, the loop forwards each
`InstructionEvent` from the front into its instruction queue with the event's source. Nothing else
in the loop changes.

**Permissions.** Voice adds one permission: Microphone, granted like the others to the app that
starts AnyDive. `anydive-shim --setup --voice` adds it as an optional third step.
`--setup` without `--voice` still walks only the two required permissions. Speech Recognition
is not needed.

**Entry point until A-10's CLI.** `uv run python -m anydive.voice.live --executor-url ...`. See
`docs/status/a13.md`.

## Consequences
- D-15 now reads: 0.1 ships voice input (this ADR). It still ships without the local action
  model. Spoken replies are still later.
- Voice needs macOS 26 or later on the machine running the brain. Linux and older macOS have no
  voice in 0.1.
- A-3: the voice helper is new files in `shims/macos`, a `--voice` switch in `main.swift`, an
  optional `--voice` step in `--setup`, and the `planExclusions` name rule. No C-5 change.
- A-5: two additive keyword arguments on `AgentLoop` and `run_task`.
- A-10: the CLI can start voice with `anydive.voice.VoiceSession`. The doctor can check the
  Microphone permission with `anydive-shim --permissions --voice`.
- A-6: a cloud speech-to-text fallback would use its provider layer.
- Undo: stop starting the voice helper. Nothing else depends on it.

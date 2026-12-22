"""``run_task``: the loop's public entry point (A-5, used by A-9's live driver and A-10's CLI)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from anydive.chain import ChainRunner, ModelLocator
from anydive.config import Config, ModelRef, load_config
from anydive.draw import DrawRunner, ToolCaller
from anydive.interfaces import (
    Assertion,
    Gate,
    JsonLinesTraceSink,
    Judge,
    Oracle,
    Planner,
    Provider,
    Router,
    TraceSink,
    VoiceFront,
)
from anydive.judge import is_decisions_model, make_judge
from anydive.loop.agent import AgentLoop, Budgets, LoopTimings, RunOutcome
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.loop.criteria import ClaudeConfirm, CriteriaDeriver
from anydive.planner.anthropic import AnthropicProvider
from anydive.planner.claude import ClaudePlanner
from anydive.planner.fastfirst import FastFirstPlanner, FastPlanner
from anydive.planner.routed import make_routed_planner
from anydive.planner.select import claude_metadata, make_planner
from anydive.planner.steps import StepPlanner
from anydive.proto import CaptureOptions, ImageFormat, InspectKind, InstructionSource
from anydive.providers import make_provider
from anydive.providers.registry import load_registry
from anydive.router import RuleRouter
from anydive.safety import Policy, PolicyGate, load_policy
from anydive.safety.approval import Approver
from anydive.safety.risk import ModelRiskAssessor
from anydive.trace.store import SqliteTraceSink

if TYPE_CHECKING:  # the recorder imports anydive.loop
    from anydive.trace.recorder import FrameRecorder
from anydive.verify import JudgedOracle, ReadbackOracle

__all__ = ["DEFAULT_PLANNER", "run_task"]

#: Planner model when neither the call nor the config names one.
DEFAULT_PLANNER = "anthropic:claude-sonnet-5-5"


async def run_task(
    instruction: str,
    config: Config | None = None,
    *,
    executor_url: str | None = None,
    model: str | None = None,
    target: str = "macos",
    budgets: Budgets | None = None,
    assertions: Sequence[Assertion] = (),
    run_id: str | None = None,
    trace_path: Path | None = None,
    trace: TraceSink | None = None,
    start_url: str | None = None,
    time_limit_s: float | None = None,
    max_steps: int | None = None,
    provider: Provider | None = None,
    gate: Gate | None = None,
    oracle: Oracle | None = None,
    judge: Judge | None = None,
    router: Router | None = None,
    timings: LoopTimings | None = None,
    reconnect: ReconnectPolicy | None = None,
    interactive: bool = True,
    voice: VoiceFront | None = None,
    instruction_source: InstructionSource = InstructionSource.API,
    recorder: FrameRecorder | None = None,
    check_provider: Provider | None = None,
    policy: Policy | str | Path | None = None,
    approver: Approver | None = None,
) -> RunOutcome:
    """Run one task against an executor and return how it ended.

    ``config`` defaults to :func:`anydive.config.load_config`. ``model`` is a
    ``provider:model`` reference for the planner: ``anthropic`` models get the Claude planner with
    the computer use toolset; ``openrouter`` (and enabled ``openai``) models get A-6's generic
    function-tool planner.
    ``time_limit_s`` and ``max_steps`` override the matching ``budgets`` fields. The C-7 trace
    goes to ``trace``; else, given ``trace_path``, to a JSON-lines file there; else to A-8's
    SQLite store at ``$ANYDIVE_HOME/runs/<run_id>/trace.db``. With ``ANYDIVE_RECORD=1`` (A-8.2) the
    frames the executor sent are kept: by the store, or for a trace file in ``frames/`` beside it.
    A caller that supplies its own ``trace``
    and wants frames recorded passes ``recorder`` (e.g. the ``recorder`` of a
    :class:`~anydive.trace.SqliteTraceSink` opened with ``record=True``, which then fills
    ``stored_path``); a supplied :class:`~anydive.trace.SqliteTraceSink` with a recorder is used
    without it. Gate defaults to
    the W-1 implementation (allow all), Router to A-6's :class:`~anydive.router.RuleRouter`;
    Oracle defaults to A-8's :class:`~anydive.verify.ReadbackOracle` (ADR-0012). With ``voice``,
    each event of that front is a revision of this run; ``instruction_source`` is the C-1
    source of ``instruction`` (ADR-0014). With a ``judge`` (given, or built when the ``judge``
    role names a Decisions API model such as ``openrouter:typesafe/jev-1.16``), the default
    oracle asks it about screen checks the readback leaves ``unknown`` (A-6.4).

    A ``done`` is verified before the run succeeds, with up to ``[loop] max_repairs`` repairs
    by Claude (A-6.9). Without ``assertions``, Claude derives success criteria at run start
    and confirms a ``done`` they cannot settle; those calls go to ``check_provider``, which
    defaults to the Claude provider built here (none when the caller passes ``provider``).
    ``ANYDIVE_HIDE_ASSERTIONS=1`` (bench) keeps ``assertions`` from the loop and only checks
    them at the end, for scoring.

    Safety (A-7): without a ``gate``, the gate is a :class:`~anydive.safety.PolicyGate` for
    ``policy`` (a :class:`~anydive.safety.Policy` or a path; default ``ANYDIVE_POLICY``, else the
    packaged ``policy/default.yaml``), in ``ci`` mode when not ``interactive``. Its hard rules go
    to the executor in ``ready``, its budgets cap ``budgets``, and ``approver`` (A-10's terminal
    prompt) answers ``ask`` decisions when the executor has no overlay; with none, ask is deny.
    An invalid policy raises :class:`~anydive.safety.PolicyError` before anything runs.
    """
    cfg = config or load_config()
    score: Sequence[Assertion] = ()
    if os.environ.get("ANYDIVE_HIDE_ASSERTIONS") == "1":
        assertions, score = (), assertions
    planner_ref = ModelRef.parse(model or str(cfg.models.get("planner") or DEFAULT_PLANNER))
    own_models = provider is None  # a caller that injects a provider injects no model calls
    if provider is None:
        if planner_ref.provider == "anthropic":
            provider = AnthropicProvider(cfg.anthropic_api_key)
            check_provider = check_provider or provider
        else:  # OpenRouter / OpenAI chat models (A-6)
            provider = make_provider(planner_ref, cfg)
    pol = _resolve_policy(policy, gate, interactive, cfg.policy_path)
    if gate is None and pol is not None:
        gate = PolicyGate(pol, risk=_risk_check(pol, cfg) if own_models else None)
    limits = budgets or Budgets()
    limits = Budgets(
        max_steps=max_steps if max_steps is not None else limits.max_steps,
        max_minutes=time_limit_s / 60 if time_limit_s is not None else limits.max_minutes,
        max_cost_usd=limits.max_cost_usd,
    )
    if pol is not None:  # the policy's budgets are a ceiling (A-7.5)
        pb = pol.budgets
        limits = Budgets(
            max_steps=_least(limits.max_steps, pb.max_steps),
            max_minutes=_least(limits.max_minutes, pb.max_minutes),
            max_cost_usd=_least(limits.max_cost_usd, pb.max_cost_usd),
        )
        if timings is None:
            timings = LoopTimings(approval_timeout_s=pol.approval_timeout_s)
    hard_rules = pol.hard_rules() if pol is not None else None
    url = executor_url or cfg.executor_url
    capture = CaptureOptions(
        max_fps=cfg.capture.max_fps, max_width=cfg.capture.max_width, format=ImageFormat.PNG
    )

    store: SqliteTraceSink | None = None

    def make_client() -> ExecutorClient:
        client = ExecutorClient(
            url, capture, token=cfg.executor_token, hard_rules=hard_rules, interactive=interactive
        )
        frames_to = recorder or (store.recorder if store is not None else None)
        if frames_to is not None:  # ANYDIVE_RECORD=1 (A-8.2)
            from anydive.trace.recorder import RecordingFrameCache

            client.frames = RecordingFrameCache(frames_to)
        return client

    sink = trace
    file_sink = None
    own_recorder: FrameRecorder | None = None
    if sink is None and trace_path is not None:
        file_sink = sink = JsonLinesTraceSink(trace_path)
        if cfg.record and recorder is None:  # frames beside the trace file (bench, ADR-0008)
            from anydive.trace.recorder import FrameRecorder

            recorder = own_recorder = FrameRecorder(trace_path.parent)
    models = {role: str(ref) for role, ref in cfg.models.items()} | {"planner": str(planner_ref)}
    registry = load_registry(cfg.home)
    planner: Planner = make_planner(
        planner_ref, provider, cfg, target=target, registry=registry, checked=bool(assertions)
    )
    # Claude names steps, a fast executor model carries them out (A-6.8).
    chain: ChainRunner | None = None
    locator: ModelLocator | None = None
    fast_ref = cfg.loop.fast_planner if target in cfg.loop.fast_planner_targets else None
    exec_ref = cfg.loop.executor_model or fast_ref
    if exec_ref is not None and planner_ref.provider == "anthropic":
        strong = StepPlanner(
            provider,
            planner_ref.model,
            target=target,
            checked=bool(assertions),
            keep_frames=cfg.loop.keep_frames,
            metadata=claude_metadata(cfg, target),
        )
        planner = strong
        info = registry.get(exec_ref)
        locator = ModelLocator(
            make_provider(exec_ref, cfg),
            exec_ref.model,
            coords=info.coords if info is not None else "pixels",
            provider_name=exec_ref.provider,
        )
        # macOS offers an accessibility tree, not a DOM
        tree = InspectKind.ACCESSIBILITY if target == "macos" else InspectKind.DOM
        chain = ChainRunner(locator, tree_kind=tree)
        # A fast model plans first, Claude takes over on doubt (A-6.9).
        if fast_ref is not None:
            fast_info = registry.get(fast_ref)
            planner = FastFirstPlanner(
                FastPlanner(
                    make_provider(fast_ref, cfg),
                    fast_ref.model,
                    target=target,
                    coords=fast_info.coords if fast_info is not None else "pixels",
                    provider_name=fast_ref.provider,
                ),
                strong,
                return_after_clean=os.environ.get("ANYDIVE_FAST_RETURN", "1") != "0",
            )
    # Easy steps on another provider's model need a planner that holds both (A-6.7).
    easy_ref = cfg.models.get("easy")
    routed = False
    if (
        cfg.loop.route_easy
        and chain is None
        and easy_ref is not None
        and easy_ref.provider != planner_ref.provider
        and isinstance(planner, ClaudePlanner)
    ):
        planner = make_routed_planner(planner, easy_ref, cfg, target=target, registry=registry)
        routed = True
    if sink is None:  # real runs: the SQLite store under $ANYDIVE_HOME (A-8.1, C-7)
        run_id = run_id or uuid.uuid4().hex[:12]
        store = sink = SqliteTraceSink.for_run(cfg.runs_dir, run_id, record=cfg.record)
    elif recorder is None and isinstance(sink, SqliteTraceSink):
        recorder = sink.recorder
    deriver = confirm = None
    if check_provider is not None and planner_ref.provider == "anthropic":
        if cfg.loop.derive_checks and not assertions:
            deriver = CriteriaDeriver(check_provider, planner_ref.model, "anthropic")
        confirm = ClaudeConfirm(check_provider, planner_ref.model, "anthropic")
    drawer = None
    if check_provider is not None and planner_ref.provider == "anthropic":
        if cfg.loop.compose_drawings:
            save = cfg.runs_dir / run_id if run_id else None
            drawer = DrawRunner(ToolCaller(check_provider, planner_ref.model), save_dir=save)
    loop = AgentLoop(
        planner,
        make_client,
        router=router or RuleRouter(models, registry, easy_any_provider=routed),
        route_easy=cfg.loop.route_easy and chain is None,
        chain=chain,
        executor_locator=locator,
        gate=gate,
        oracle=oracle or _default_oracle(cfg, judge),
        trace=sink,
        run_id=run_id,
        target=target,
        budgets=limits,
        timings=timings,
        keep_frames=cfg.loop.keep_frames,
        reconnect=reconnect,
        interactive=interactive,
        voice=voice,
        max_repairs=cfg.loop.max_repairs,
        deriver=deriver,
        confirm=confirm,
        score_assertions=score,
        approver=approver,
        drawer=drawer,
    )
    try:
        return await loop.run(
            instruction, assertions, start_url=start_url, source=instruction_source
        )
    finally:
        if file_sink is not None:
            file_sink.close()
        if own_recorder is not None:
            own_recorder.close()
        if store is not None:
            await store.aclose()


def _default_oracle(cfg: Config, judge: Judge | None) -> Oracle:
    """ReadbackOracle, wrapped by a judge when one is given or configured as a Decisions model.

    A chat-model judge (the Claude fallback of the ``judge`` role) is used only when passed in,
    so runs without an explicit judge keep their cost and latency (A-6.4).
    """
    if judge is None:
        ref = cfg.models.get("judge")
        if (
            ref is not None
            and cfg.key_for(ref.provider)
            and is_decisions_model(ref, load_registry(cfg.home))
        ):
            judge = make_judge(cfg, ref)
    return JudgedOracle(ReadbackOracle(), judge) if judge is not None else ReadbackOracle()


def _risk_check(pol: Policy, cfg: Config) -> ModelRiskAssessor | None:
    """The model risk check (A-7.3) when the policy enables it and its model's key is set.
    Its model is ``risk_check.model``, else the config's ``gate`` role."""
    if not pol.risk_check.enabled:
        return None
    ref = ModelRef.parse(pol.risk_check.model) if pol.risk_check.model else cfg.models.get("gate")
    if ref is None or not cfg.key_for(ref.provider):
        return None
    if ref.provider == "anthropic":
        gate_provider: Provider = AnthropicProvider(cfg.anthropic_api_key)
    else:
        gate_provider = make_provider(ref, cfg)
    return ModelRiskAssessor(
        gate_provider, ref.model, timeout_s=pol.risk_check.timeout_s, provider_name=ref.provider
    )


def _resolve_policy(
    policy: Policy | str | Path | None,
    gate: Gate | None,
    interactive: bool,
    configured: Path | None = None,
) -> Policy | None:
    """The run's policy: the one given; else the custom gate's own (``gate.policy``, e.g. the
    CLI's ``load_gate``); else, with no custom gate, the configured one (``ANYDIVE_POLICY`` or
    ``[policy] path``) or the packaged default. ``ci`` when unattended."""
    mode = "interactive" if interactive else "ci"
    if isinstance(policy, Policy):
        return policy.with_mode(mode)
    if policy is not None:
        return load_policy(policy, mode=mode)
    if gate is not None:
        own = getattr(gate, "policy", None)
        return own.with_mode(mode) if isinstance(own, Policy) else None
    return load_policy(configured, mode=mode)


def _least[T: (int, float)](a: T | None, b: T | None) -> T | None:
    """The tighter of two limits; None means no limit."""
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)

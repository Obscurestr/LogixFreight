"""Run the eval cases against the REAL LLM and write data/evals/report.md (`make eval`).

The mock API runs in-process (fresh store per case, per-case chaos settings); the knowledge base is the
index built by `make ingest`. Requires Anthropic credentials (ANTHROPIC_API_KEY or `ant auth login`).

Usage: python tests/evals/run_evals.py [--cases tests/evals/cases.yaml] [--only s01_shipment_status,...]
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent.clients.mock_api import MockApiClient  # noqa: E402
from agent.config import Settings, get_settings  # noqa: E402
from agent.delay.engine import assess  # noqa: E402
from agent.formatting import fmt_dt  # noqa: E402
from agent.llm import AnthropicLLM, LLMClient  # noqa: E402
from agent.loop import Agent, AgentResult  # noqa: E402
from agent.observability import Tracer, configure_logging  # noqa: E402
from agent.tools import build_registry  # noqa: E402
from agent.tools.registry import KnowledgeRetriever  # noqa: E402
from mock_apis.chaos import ChaosConfig  # noqa: E402
from mock_apis.main import create_app as create_mock_app  # noqa: E402
from mock_apis.store import Store  # noqa: E402

TARGET_PASS_RATE = 0.9
_TEMPLATE = re.compile(r"^\{([a-z_]+)(?::([^}]+))?\}$")


# --- template resolution -----------------------------------------------------------------------------


class Facts:
    """Ground truth computed from the seed data and the delay engine, used to resolve templates."""

    def __init__(self, store: Store, tz: str) -> None:
        self.store = store
        self.tz = tz
        disruptions = list(store.disruptions.values())
        warehouses = list(store.warehouses.values())
        order_of = {t: o for o in store.orders.values() for t in o.tracking_ids}
        self.full = {}
        self.latest_only = {}
        for s in store.shipments.values():
            carrier = store.carriers.get(s.carrier_id)
            order = order_of.get(s.tracking_id)
            self.full[s.tracking_id] = assess(s, s.events, carrier, disruptions, warehouses, order, store.now)
            latest = [s.latest_event] if s.latest_event else []
            self.latest_only[s.tracking_id] = assess(
                s, latest, carrier, disruptions, warehouses, order, store.now
            )

    def resolve(self, value: str, incident_id: str | None = None) -> str | list[str]:
        m = _TEMPLATE.match(value)
        if not m:
            return value
        key, arg = m.group(1), m.group(2)
        st = self.store
        if key == "current_eta":
            return fmt_dt(st.shipments[arg].current_eta, self.tz)
        if key == "promised":
            return fmt_dt(st.shipments[arg].promised_delivery, self.tz)
        if key == "location":
            ev = st.shipments[arg].latest_event
            return ev.location if ev else ""
        if key == "status":
            return st.shipments[arg].status
        if key == "severity":
            return self.full[arg].severity
        if key == "delayed_ids":
            return sorted(
                tid
                for tid, a in self.latest_only.items()
                if a.is_delayed and st.shipments[tid].destination.casefold() == arg.casefold()
            )
        if key == "hub_risk_ids":
            return sorted(
                tid
                for tid, a in self.latest_only.items()
                if a.at_risk and any(r.code == "HUB_CONGESTION" for r in a.reasons)
            )
        if key == "order_shipments":
            return list(st.orders[arg].tracking_ids)
        if key == "incident_id":
            return incident_id or "<no incident created>"
        raise ValueError(f"Unknown template {value}")


# --- checks ----------------------------------------------------------------------------------------


@dataclass
class CaseRun:
    results: list[AgentResult]
    messages: list[dict[str, Any]]
    incidents: list[str]
    pending_after_first: bool
    duration_s: float = 0.0
    error: str | None = None


@dataclass
class CaseOutcome:
    case: dict[str, Any]
    failures: list[str] = field(default_factory=list)
    run: CaseRun | None = None

    @property
    def passed(self) -> bool:
        return not self.failures


def _input_matches(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    for k, v in expected.items():
        got = actual.get(k)
        if isinstance(v, str) and isinstance(got, str):
            if got.strip().casefold() != v.casefold():
                return False
        elif got != v:
            return False
    return True


def check_case(case: dict[str, Any], run: CaseRun, facts: Facts) -> list[str]:
    failures: list[str] = []
    calls = [c for r in run.results for c in r.tool_calls]
    names = [c["name"] for c in calls]
    final = run.results[-1]
    answer = final.answer
    answer_cf = answer.casefold()
    incident_id = run.incidents[-1] if run.incidents else None

    def expand(values: list[str]) -> list[str]:
        out: list[str] = []
        for v in values:
            r = facts.resolve(v, incident_id)
            out.extend(r if isinstance(r, list) else [r])
        return out

    for spec in case.get("must_call", []):
        if isinstance(spec, str):
            if spec not in names:
                failures.append(f"tool {spec} was not called")
        elif not any(
            c["name"] == spec["name"] and _input_matches(c["input"], spec.get("input", {})) for c in calls
        ):
            failures.append(f"tool {spec['name']} was not called with {spec.get('input')}")
    for name in case.get("must_not_call", []):
        if name == "*" and names:
            failures.append(f"expected no tool calls, got {names}")
        elif name != "*" and name in names:
            failures.append(f"forbidden tool {name} was called")

    if parallel := case.get("parallel"):
        together = any(
            m["role"] == "assistant"
            and set(parallel) <= {b.get("name") for b in m["content"] if b.get("type") == "tool_use"}
            for m in run.messages
        )
        if not together:
            failures.append(f"{parallel} were not requested in the same step")

    for text in expand(case.get("must_contain", [])):
        if text.casefold() not in answer_cf:
            failures.append(f"answer is missing '{text}'")
    for group in case.get("contain_any", []):
        options = expand(group)
        if not any(o.casefold() in answer_cf for o in options):
            failures.append(f"answer contains none of {options}")
    for text in expand(case.get("must_not_contain", [])):
        if text.casefold() in answer_cf:
            failures.append(f"answer contains forbidden '{text}'")

    wants_sources = case.get("sources_section", bool(calls))
    if wants_sources and not re.search(r"sources", answer[-600:], re.IGNORECASE):
        failures.append("answer has no Sources section")
    if "{" in answer and '"' in answer and re.search(r'\{\s*"[a-z_]+"\s*:', answer):
        failures.append("answer contains raw JSON")
    if case.get("expect_pending") and not run.pending_after_first:
        failures.append("no pending confirmation after the first turn")
    if (expected := case.get("expect_incidents")) is not None and len(run.incidents) != expected:
        failures.append(f"expected {expected} incident(s), mock API has {len(run.incidents)}")
    return failures


# --- running ---------------------------------------------------------------------------------------


async def run_case(
    case: dict[str, Any],
    settings: Settings,
    llm: LLMClient,
    retriever: KnowledgeRetriever | None,
    seed_dir: Path,
) -> tuple[CaseRun, Facts]:
    store = Store(seed_dir)
    chaos = ChaosConfig(**case.get("chaos", {}))
    mock_app = create_mock_app(store=store, chaos=chaos)
    api = MockApiClient(
        "http://mock",
        transport=httpx.ASGITransport(app=mock_app),
        timeout_s=settings.http_timeout_s,
        retries=settings.http_retries,
        backoff_s=0.05,
    )
    agent = Agent(
        llm=llm,
        registry=build_registry(),
        settings=settings,
        api=api,
        retriever=retriever,
        tracer=Tracer(settings.traces_dir),
        now=lambda: datetime.now(UTC),
    )
    facts = Facts(store, settings.app_timezone)
    role = case.get("role", "viewer")
    results: list[AgentResult] = []
    pending_after_first = False
    started = time.perf_counter()
    try:
        cid: str | None = f"eval-{case['id']}-{int(time.time())}"
        for i, turn in enumerate(case["turns"]):
            res = await agent.run(turn["message"], cid, role=role, confirm=turn.get("confirm"))
            cid = res.conversation_id
            results.append(res)
            if i == 0:
                pending_after_first = res.pending_confirmation is not None
        conv = await agent.conversations.get(cid or "")
        messages = conv.messages if conv else []
    finally:
        await api.aclose()
    run = CaseRun(
        results=results,
        messages=messages,
        incidents=[i.incident_id for i in store.incidents],
        pending_after_first=pending_after_first,
        duration_s=time.perf_counter() - started,
    )
    return run, facts


def write_report(outcomes: list[CaseOutcome], path: Path, model: str) -> float:
    by_cat: dict[str, list[CaseOutcome]] = defaultdict(list)
    for o in outcomes:
        by_cat[o.case["category"]].append(o)
    passed = sum(o.passed for o in outcomes)
    rate = passed / len(outcomes) if outcomes else 0.0
    runs = [r for o in outcomes if o.run for r in o.run.results]
    tokens_in = sum(r.usage.get("input_tokens", 0) for r in runs)
    cache_read = sum(r.usage.get("cache_read_tokens", 0) for r in runs)
    cache_write = sum(r.usage.get("cache_write_tokens", 0) for r in runs)
    tokens_out = sum(r.usage.get("output_tokens", 0) for r in runs)
    lines = [
        "# Eval report",
        "",
        f"- Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Model: `{model}`",
        f"- **Pass rate: {passed}/{len(outcomes)} = {rate:.0%}** (target {TARGET_PASS_RATE:.0%}) - "
        + ("PASS" if rate >= TARGET_PASS_RATE else "FAIL"),
        f"- Tokens: {tokens_in:,} uncached input, {cache_read:,} cache read, {cache_write:,} cache write, "
        f"{tokens_out:,} output",
        "",
        "## Pass rate by category",
        "",
        "| Category | Passed | Rate |",
        "|---|---|---|",
    ]
    for cat, items in sorted(by_cat.items()):
        ok = sum(o.passed for o in items)
        lines.append(f"| {cat} | {ok}/{len(items)} | {ok / len(items):.0%} |")
    lines += [
        "",
        "## Cases",
        "",
        "| Case | Category | Result | Tools called | Time |",
        "|---|---|---|---|---|",
    ]
    for o in outcomes:
        tools = ", ".join(c["name"] for r in (o.run.results if o.run else []) for c in r.tool_calls) or "-"
        secs = f"{o.run.duration_s:.1f}s" if o.run else "-"
        lines.append(
            f"| {o.case['id']} | {o.case['category']} | {'PASS' if o.passed else 'FAIL'} | {tools} | {secs} |"
        )
    failed = [o for o in outcomes if not o.passed]
    if failed:
        lines += ["", "## Failures", ""]
        for o in failed:
            lines.append(f"### {o.case['id']} - {o.case['description']}")
            lines.append("")
            lines.extend(f"- {f}" for f in o.failures)
            if o.run and o.run.results:
                answer = o.run.results[-1].answer.replace("\n", "\n> ")
                lines += ["", "> " + answer, ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rate


def load_cases(path: str) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["cases"]
    return cases


async def main_async(args: argparse.Namespace, cases: list[dict[str, Any]]) -> int:
    settings = get_settings()
    configure_logging("WARNING")
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]

    from agent.service import build_retriever

    retriever = build_retriever(settings)
    if retriever is None:
        print("Knowledge-base index not found - run `make ingest` first.", file=sys.stderr)
        return 2
    llm = AnthropicLLM(
        model=settings.llm_model,
        max_tokens=settings.llm_max_tokens,
        effort=settings.llm_effort,
        refusal_fallback=settings.llm_refusal_fallback,
        api_key=settings.anthropic_api_key,
    )
    outcomes: list[CaseOutcome] = []
    for case in cases:
        print(f"- {case['id']} ... ", end="", flush=True)
        outcome = CaseOutcome(case=case)
        try:
            run, facts = await run_case(case, settings, llm, retriever, Path(args.seed_dir))
            outcome.run = run
            if any(r.stop == "llm_unavailable" for r in run.results):
                outcome.failures.append("LLM unavailable (check credentials / network)")
            else:
                outcome.failures = check_case(case, run, facts)
        except Exception as exc:  # report and continue with the next case
            outcome.failures.append(f"runner error: {exc!r}")
        outcomes.append(outcome)
        print("PASS" if outcome.passed else "FAIL: " + "; ".join(outcome.failures))
    rate = write_report(outcomes, Path(args.report), settings.llm_model)
    print(f"\nPass rate {rate:.0%} - report written to {args.report}")
    return 0 if rate >= TARGET_PASS_RATE else 1


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cases", default=str(ROOT / "tests/evals/cases.yaml"))
    parser.add_argument("--report", default=str(ROOT / "data/evals/report.md"))
    parser.add_argument("--seed-dir", default=str(ROOT / "data/seed"))
    parser.add_argument("--only", default="", help="Comma-separated case IDs to run")
    args = parser.parse_args()
    sys.exit(asyncio.run(main_async(args, load_cases(args.cases))))


if __name__ == "__main__":
    main()

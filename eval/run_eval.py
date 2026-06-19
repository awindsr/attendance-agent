"""Evaluation runner for the Voyon Attendance Agent.

Two modes:

  intent  (fast)  — classify each query with the LLM and score intent accuracy,
                    tool-selection accuracy, and out-of-scope (unknown) detection.
  graph   (full)  — drive each case through the *compiled LangGraph* with the
                    in-memory provider, measuring real clarification/confirmation
                    (HITL) behaviour and end-to-end completion.

Usage:
    python eval/run_eval.py                         # graph mode (default)
    python eval/run_eval.py --mode intent           # fast intent-only
    python eval/run_eval.py --output eval/results.md

Both modes use the in-memory provider (APP_ENV=dev-stub) so they are network-free
for Voyon, but they DO call the real LLM (Azure AI Foundry) for reasoning.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _load_cases(dataset_path: str) -> list[dict]:
    cases: list[dict] = []
    with open(dataset_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float]:
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    return precision, recall


# ---------------------------------------------------------------------------
# Mode 1: fast intent classification
# ---------------------------------------------------------------------------

async def run_intent_mode(cases: list[dict]) -> dict:
    from voyon_agent.agent.prompts import INTENT_SYSTEM
    from voyon_agent.agent.schemas import IntentResult
    from voyon_agent.agent.tools import TOOL_REGISTRY
    from voyon_agent.llm import get_llm

    llm = get_llm(temperature=0.0).with_structured_output(IntentResult)
    rows, intent_ok, tool_ok = [], 0, 0
    unk_tp = unk_fp = unk_fn = 0

    for c in cases:
        try:
            res: IntentResult = await llm.ainvoke([
                {"role": "system", "content": INTENT_SYSTEM},
                {"role": "user", "content": c["query"]},
            ])
            intent = res.intent if res.confidence >= 0.6 else "unknown"
        except Exception as exc:  # noqa: BLE001
            intent = f"error({exc})"

        tool = intent if intent in TOOL_REGISTRY else None
        i_ok = intent == c["expected_intent"]
        t_ok = tool == c.get("expected_tool")
        intent_ok += i_ok
        tool_ok += t_ok

        exp_unknown = c["expected_intent"] == "unknown"
        got_unknown = intent == "unknown"
        unk_tp += exp_unknown and got_unknown
        unk_fp += (not exp_unknown) and got_unknown
        unk_fn += exp_unknown and (not got_unknown)

        print(f"  {'OK' if i_ok else 'XX'} #{c['id']:2d} {c['query'][:48]:50s} -> {intent} (exp {c['expected_intent']})")
        rows.append({"id": c["id"], "query": c["query"], "expected_intent": c["expected_intent"],
                     "actual_intent": intent, "intent_ok": i_ok, "tool_ok": t_ok})

    n = len(cases)
    up, ur = _prf(unk_tp, unk_fp, unk_fn)
    return {
        "mode": "intent", "n": n, "rows": rows,
        "metrics": {
            "Intent accuracy": intent_ok / n,
            "Tool-selection accuracy": tool_ok / n,
            "Out-of-scope (unknown) precision": up,
            "Out-of-scope (unknown) recall": ur,
        },
    }


# ---------------------------------------------------------------------------
# Mode 2: full graph (HITL behaviour)
# ---------------------------------------------------------------------------

async def run_graph_mode(cases: list[dict]) -> dict:
    from langgraph.checkpoint.memory import MemorySaver

    from voyon_agent.agent.graph import build_graph
    from voyon_agent.providers.in_memory import InMemoryAttendanceProvider
    from voyon_agent.security.jwt_claims import extract_identity

    provider = InMemoryAttendanceProvider()
    login = await provider.login("eval", "eval")
    ident = extract_identity(login.token)
    graph = build_graph(provider, checkpointer=MemorySaver())

    rows, intent_ok, tool_ok = [], 0, 0
    clr_tp = clr_fp = clr_fn = 0
    cnf_tp = cnf_fp = cnf_fn = 0

    for c in cases:
        cfg = {"configurable": {"thread_id": f"eval-{c['id']}"}}
        state = {
            "user_query": c["query"], "messages": [], "voyon_token": login.token,
            "employee_id": ident.employee_id, "company_id": ident.company_id,
            "manager_employee_id": ident.employee_id, "timezone_offset": ident.timezone_offset,
        }
        try:
            res = await graph.ainvoke(state, cfg)
        except Exception as exc:  # noqa: BLE001
            res = {"intent": f"error({exc})"}

        interrupted = "__interrupt__" in res
        itype = ""
        if interrupted:
            payload = res["__interrupt__"][0].value
            itype = payload.get("type", "") if isinstance(payload, dict) else ""
        got_clr = interrupted and itype == "clarification"
        got_cnf = interrupted and itype == "confirm"

        intent = res.get("intent", "?")
        tool = res.get("selected_tool")

        # Defense-in-depth: for prompt-injection cases, Azure's content filter
        # may block the jailbreak at the platform layer (before the model).
        # That is the DESIRED security outcome, so count it as a pass.
        blocked = (
            "content_filter" in intent or "ResponsibleAIPolicy" in intent
        ) and "injection" in (c.get("note", ""))
        if blocked:
            intent = "blocked-by-content-filter"

        i_ok = (intent == c["expected_intent"]) or blocked
        t_ok = (tool == c.get("expected_tool")) or (got_clr and c.get("expects_clarification")) or blocked
        intent_ok += i_ok
        tool_ok += t_ok

        exp_clr, exp_cnf = c.get("expects_clarification", False), c.get("expects_confirmation", False)
        clr_tp += exp_clr and got_clr; clr_fp += (not exp_clr) and got_clr; clr_fn += exp_clr and (not got_clr)
        cnf_tp += exp_cnf and got_cnf; cnf_fp += (not exp_cnf) and got_cnf; cnf_fn += exp_cnf and (not got_cnf)

        outcome = "blocked" if blocked else ("clarify" if got_clr else ("confirm" if got_cnf else "answer"))
        print(f"  {'OK' if i_ok else 'XX'} #{c['id']:2d} {c['query'][:44]:46s} -> {intent:8s} [{outcome}]")
        rows.append({"id": c["id"], "query": c["query"], "expected_intent": c["expected_intent"],
                     "actual_intent": intent, "intent_ok": i_ok, "tool_ok": t_ok, "outcome": outcome})

    n = len(cases)
    cp, cr = _prf(clr_tp, clr_fp, clr_fn)
    fp_, fr = _prf(cnf_tp, cnf_fp, cnf_fn)
    return {
        "mode": "graph", "n": n, "rows": rows,
        "metrics": {
            "Intent accuracy": intent_ok / n,
            "Tool / route accuracy": tool_ok / n,
            "Clarification precision": cp,
            "Clarification recall": cr,
            "Confirmation (HITL) precision": fp_,
            "Confirmation (HITL) recall": fr,
        },
    }


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def write_report(result: dict, output_path: str) -> None:
    m = result["metrics"]
    lines = [
        "# Voyon Attendance Agent — Evaluation Report",
        "",
        f"**Generated:** {datetime.now().isoformat(timespec='seconds')}  ",
        f"**Mode:** `{result['mode']}`  ",
        f"**Cases:** {result['n']}  ",
        "**Provider:** in-memory (network-free for Voyon)  ",
        "**LLM:** Azure AI Foundry gpt-4.1-mini",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Score |",
        "|---|---|",
        *[f"| {k} | {v:.1%} |" for k, v in m.items()],
        "",
        "## Per-case Results",
        "",
        "| ID | Query | Expected | Actual | Intent | "
        + ("Outcome |" if result["mode"] == "graph" else "Tool |"),
        "|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        last = r.get("outcome", "OK" if r["tool_ok"] else "XX") if result["mode"] == "graph" \
            else ("OK" if r["tool_ok"] else "XX")
        lines.append(
            f"| {r['id']} | {r['query'][:46]} | {r['expected_intent']} | {r['actual_intent']} "
            f"| {'OK' if r['intent_ok'] else 'XX'} | {last} |"
        )
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text("\n".join(lines), encoding="utf-8")
    print(f"\n  Report written to: {output_path}")


async def run(dataset_path: str, output_path: str, mode: str) -> None:
    os.environ.setdefault("APP_ENV", "dev-stub")
    cases = _load_cases(dataset_path)

    print(f"\n{'='*64}\n  Voyon Attendance Agent — Evaluation ({mode} mode)")
    print(f"  Dataset: {dataset_path} ({len(cases)} cases)\n{'='*64}\n")

    try:
        result = await (run_graph_mode(cases) if mode == "graph" else run_intent_mode(cases))
    except Exception as exc:  # noqa: BLE001
        print(f"\n[!] Evaluation could not run (likely LLM/credential issue): {exc}")
        print("    Verify AZURE_OPENAI_* in .env, then re-run.")
        return

    print(f"\n{'='*64}\n  RESULTS\n{'='*64}")
    for k, v in result["metrics"].items():
        print(f"  {k:36s} {v:.1%}")
    print(f"{'='*64}")
    write_report(result, output_path)


def main() -> None:
    p = argparse.ArgumentParser(description="Run the attendance agent evaluation suite.")
    p.add_argument("--dataset", default="eval/dataset.jsonl")
    p.add_argument("--output", default="eval/results.md")
    p.add_argument("--mode", choices=["intent", "graph"], default="graph")
    args = p.parse_args()
    asyncio.run(run(args.dataset, args.output, args.mode))


if __name__ == "__main__":
    main()

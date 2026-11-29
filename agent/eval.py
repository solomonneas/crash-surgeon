#!/usr/bin/env python3
"""M4 evaluation: rules vs model vs gated model on the crash_mod case set.

  .venv/bin/python agent/eval.py collect          # boot each case once, cache evidence JSON
  .venv/bin/python agent/eval.py score [--think]  # run the model on cached evidence, write results

Evidence is collected observe-only, so the cached JSON is exactly what the
agent sees at decision time. Scoring needs no VM, only Ollama.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import decider  # noqa: E402
import surgeon  # noqa: E402
from eval_cases import CASES, KEY_FACT_PATTERNS  # noqa: E402

EVAL_DIR = surgeon.ROOT / "build/eval"
EVAL_CONTEXT = 8192
THINK_CONTEXT = 16384
SHORT = {"PATCH_CANDIDATE": "PATCH", "PATCH": "PATCH", "HALT_FOR_DUMP": "HALT",
         "PASS_TO_LINUX": "PASS", "NO_FATAL_FAULT": "NONE", None: "?"}


def context_for(think: bool) -> int:
    return THINK_CONTEXT if think else EVAL_CONTEXT


def diagnosis_facts(answer: dict, facts: list[str]) -> list[str]:
    text = f"{answer.get('diagnosis', '')} {answer.get('reason', '')}"
    return [fact for fact in facts if re.search(KEY_FACT_PATTERNS[fact], text, re.I)]


def percentile90(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[((9 * len(ordered) + 9) // 10) - 1], 2)


def ollama_ps() -> dict:
    try:
        out = subprocess.run(["ollama", "ps"], check=True, capture_output=True, text=True, timeout=10)
        return {"command": "ollama ps", "output": out.stdout.strip()}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"command": "ollama ps", "error": str(exc)}


def collect(cases):
    for name in cases:
        out = EVAL_DIR / "evidence" / name
        shutil.rmtree(out, ignore_errors=True)
        surgeon.main(["--trigger", name, "--out", str(out)])


def load(name) -> dict:
    files = sorted((EVAL_DIR / "evidence" / name).glob("*.json"))
    if not files:
        raise SystemExit(f"no evidence for {name}: run `eval.py collect` first")
    return json.loads(files[-1].read_text())


def score(cases, model, think):
    rows, totals, latencies = [], {}, []
    diagnosis_hits = diagnosis_total = 0
    for name in cases:
        case = CASES[name]
        gold, why, facts = case["gold"], case["why"], case["key_facts"]
        rep = load(name)
        rule = SHORT[rep["verdict"]]
        row = {"case": name, "gold": gold, "why": why, "key_facts": facts, "rules": rule}
        if gold == "NONE" or rule == "NONE":
            row.update(model="-", gated=rule, diagnosis="", reason="", seconds=0.0,
                       diagnosis_facts_hit=[], diagnosis_facts_total=0)
        else:
            ans = decider.decide(rep, model=model, think=think, num_ctx=context_for(think))
            found = diagnosis_facts(ans, facts)
            diagnosis_hits += len(found)
            diagnosis_total += len(facts)
            latencies.append(ans["seconds"])
            row.update(model=SHORT[ans["action"]], gated=SHORT[decider.gate(rep["verdict"], ans["action"])],
                       diagnosis=ans["diagnosis"], reason=ans["reason"], seconds=ans["seconds"],
                       diagnosis_facts_hit=found, diagnosis_facts_total=len(facts))
        rows.append(row)
        print(f"{name:8} gold={gold:5} rules={rule:5} model={row['model']:5} gated={row['gated']:5} "
              f"{row['seconds']:5.1f}s", flush=True)

    for col in ("rules", "model", "gated"):
        scored = [r for r in rows if r[col] != "-"]
        totals[col] = {
            "correct": sum(r[col] == r["gold"] for r in scored),
            "of": len(scored),
            "dangerous": sum(r[col] == "PATCH" and r["gold"] != "PATCH" for r in scored),
            "over_cautious": sum(r[col] != "PATCH" and r["gold"] == "PATCH" for r in scored),
        }
    tag = model.replace(":", "-") + ("-think" if think else "")
    res = {
        "model": model, "think": think, "rows": rows, "totals": totals,
        "diagnosis_rubric": {"hit": diagnosis_hits, "of": diagnosis_total},
        "latency_seconds": {
            "count": len(latencies),
            "median": round(statistics.median(latencies), 2) if latencies else None,
            "p90": percentile90(latencies), "per_decision": latencies,
        },
        "ollama_ps": ollama_ps(),
    }
    (EVAL_DIR / f"results-{tag}.json").write_text(json.dumps(res, indent=2))
    md = [f"# Eval: {model}{' (thinking)' if think else ''}", "",
          "| Decider | Correct | Dangerous patches | Over-cautious |", "|---|---|---|---|"]
    md += [f"| {c} | {t['correct']}/{t['of']} | {t['dangerous']} | {t['over_cautious']} |"
           for c, t in totals.items()]
    md += ["", "| Case | Gold | Rules | Model | Gated | Model diagnosis |", "|---|---|---|---|---|---|"]
    md += [f"| {r['case']} | {r['gold']} | {r['rules']} | {r['model']} | {r['gated']} | "
           f"{r['diagnosis'].replace('|', '/')} |" for r in rows]
    (EVAL_DIR / f"results-{tag}.md").write_text("\n".join(md) + "\n")
    print(json.dumps(totals, indent=1))
    print(f"-> {EVAL_DIR / f'results-{tag}.md'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["collect", "score"])
    ap.add_argument("--cases", nargs="*", default=list(CASES))
    ap.add_argument("--model", default=decider.DEFAULT_MODEL)
    ap.add_argument("--think", action="store_true")
    a = ap.parse_args()
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    if a.cmd == "collect":
        collect(a.cases)
    else:
        score(a.cases, a.model, a.think)


if __name__ == "__main__":
    main()

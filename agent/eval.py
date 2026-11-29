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
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import decider  # noqa: E402
import surgeon  # noqa: E402
from eval_cases import CASES  # noqa: E402

EVAL_DIR = surgeon.ROOT / "build/eval"
SHORT = {"PATCH_CANDIDATE": "PATCH", "PATCH": "PATCH", "HALT_FOR_DUMP": "HALT",
         "PASS_TO_LINUX": "PASS", "NO_FATAL_FAULT": "NONE", None: "?"}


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
    rows, totals = [], {}
    for name in cases:
        gold, why = CASES[name]
        rep = load(name)
        rule = SHORT[rep["verdict"]]
        row = {"case": name, "gold": gold, "why": why, "rules": rule}
        if gold == "NONE" or rule == "NONE":
            row.update(model="-", gated=rule, diagnosis="", seconds=0.0)
        else:
            ans = decider.decide(rep, model=model, think=think)
            row.update(model=SHORT[ans["action"]], gated=SHORT[decider.gate(rep["verdict"], ans["action"])],
                       diagnosis=ans["diagnosis"], reason=ans["reason"], seconds=ans["seconds"])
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
    res = {"model": model, "think": think, "rows": rows, "totals": totals}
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

"""Run the question sets in eval/experiments.yaml through the agent and the LLM grader, or chat.

python -m chat.run                 # every set, graded
python -m chat.run skills --trace  # one set, printing each tool call; full trace in logs/
python -m chat.run --only 4 7      # only questions 4 and 7 (1-based) of the chosen sets
python -m chat.run --ask "Why is dumping high in BK 5?"   # one ungraded question
python -m chat.run --chat          # multi-turn chat in the terminal (blank line or exit to stop)
"""
import argparse
import hashlib
import json
import platform
import sys
import time
from datetime import datetime

import anthropic
import yaml

from .agent import MODEL, SYSTEM, ask, tools
from .graph import HERE, ROOT, SETTINGS
from .grader import GRADER_MODEL, SYSTEM as GRADER_SYSTEM, grade_run
from .tracing import TRACER

LOGS = ROOT / "logs"
MAX_LOGGED = SETTINGS["logs"]["max_logged_tool_chars"]


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()[:12]


def hashes(folder, pattern):
    return {p.name: sha(p.read_bytes()) for p in sorted(folder.glob(pattern))}


def provenance():
    return {"command": sys.argv, "python": platform.python_version(), "anthropic": anthropic.__version__, "system_prompt": sha(SYSTEM), "grader_prompt": sha(GRADER_SYSTEM),
            "tools": sha(json.dumps([t.to_dict() for t in tools], sort_keys=True)), "experiments": sha((ROOT / "eval" / "experiments.yaml").read_bytes()),
            "skills": hashes(HERE / "skills", "*.md"), "conf": hashes(ROOT / "conf" / "base", "*.yml"), "code": hashes(HERE, "*.py")}


def first_skill(trace):
    loads = [t for t in trace if t["tool"] == "load_skill" and not t["output"].startswith('{"error"')]
    return loads[0]["input"].get("name") if loads and isinstance(loads[0]["input"], dict) else None


def chat(first_question, log, path):
    """Multi-turn chat in the terminal. Each answer is kept as history for the next question. A blank line, 'exit', 'quit' or Ctrl-D ends it."""
    print("Ask about 311 trash complaints (blank line or 'exit' to stop).")
    history, question = [], first_question
    try:
        while True:
            question = (question or input("\nyou> ")).strip()
            if question.lower() in ("", "exit", "quit"):
                break
            r, run = run_item({"q": question}, verbose=True, history=history)
            log["results"].append({**run, "turn": len(history) // 2 + 1})
            path.write_text(json.dumps(log, indent=2, ensure_ascii=False))
            history += [{"role": "user", "content": question}, {"role": "assistant", "content": r["answer"]}]
            question = ""
    except (EOFError, KeyboardInterrupt):
        print()
    path.write_text(json.dumps(log, indent=2, ensure_ascii=False))
    print(f"log: {path}" + (f", trace: {TRACER.file.name}" if TRACER.file else ""))


def run_item(item, verbose=False, history=None):
    started = time.time()
    r = ask(item["q"], history=history, verbose=verbose)
    return r, {
        "q": item["q"],
        "skill": first_skill(r["trace"]),
        "visual": next((t["input"].get("kind") for t in r["trace"] if t.get("visual") and isinstance(t["input"], dict)), "none"),
        "tool_calls": [{"tool": t["tool"], "input": t["input"], "output": t["output"][:MAX_LOGGED]} for t in r["trace"]],
        "tool_errors": sum(t["output"].startswith('{"error"') for t in r["trace"]),
        "tool_failures": sum('"tool failed' in t["output"] for t in r["trace"]),
        "answer": r["answer"], "rewritten": r["draft_answer"] is not None, "draft_answer": r["draft_answer"],
        "tokens": r["tokens"], "cost": r["cost"], "seconds": round(time.time() - started, 1), "stop_reason": r["stop_reason"],
    }


def main():
    experiments = yaml.safe_load((ROOT / "eval" / "experiments.yaml").read_text())
    sets = experiments["sets"]
    parser = argparse.ArgumentParser()
    parser.add_argument("sets", nargs="*", choices=list(sets))
    parser.add_argument("--only", nargs="*", type=int, help="1-based question numbers to run")
    parser.add_argument("--ask", nargs="?", const="", metavar="QUESTION", help="answer one question, ungraded")
    parser.add_argument("--chat", nargs="?", const="", metavar="QUESTION", help="multi-turn chat in the terminal, ungraded; an optional first question can follow")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--repeats", type=int)
    args = parser.parse_args()
    LOGS.mkdir(exist_ok=True)
    started = datetime.now()
    path = LOGS / f"log_{started:%Y%m%d_%H%M%S}.json"
    if args.trace:
        TRACER.enabled = True
        TRACER.file = open(path.with_name(f"trace_{started:%Y%m%d_%H%M%S}.txt"), "w")
    log = {"timestamp": started.isoformat(timespec="seconds"), "model": MODEL, "grader_model": GRADER_MODEL, "provenance": provenance(), "results": []}

    if args.chat is not None:
        chat(args.chat, log, path)
        return

    if args.ask is not None:
        question = args.ask or input("you> ").strip()
        r, run = run_item({"q": question}, verbose=True)
        log["results"].append(run)
        path.write_text(json.dumps(log, indent=2, ensure_ascii=False))
        print(f"log: {path}")
        return

    n_repeats = args.repeats or experiments.get("n_repeats", 1)
    for name in args.sets or list(sets):
        spec = sets[name]
        print(f"\n[{name}] {spec['description']}")
        for i, item in enumerate(spec["questions"], 1):
            if args.only and i not in args.only:
                continue
            for k in range(1, n_repeats + 1):
                r, run = run_item(item)
                grade = grade_run(item, r)
                visual_ok = run["visual"] in item["visual"] if "visual" in item else None
                log["results"].append({"set": name, "n": i, "repeat": k, **run, "grade": grade, "skill_ok": run["skill"] in item.get("skills", []), "visual_ok": visual_ok})
                path.write_text(json.dumps(log, indent=2, ensure_ascii=False))
                print(f"{grade['verdict'].upper():5} Q{i} {item['q']}  [skill {run['skill']}{'' if run['skill'] in item.get('skills', []) else ' (expected ' + '/'.join(item.get('skills', [])) + ')'}, {len(run['tool_calls'])} calls, {run['tool_errors']} errors, visual {run['visual']}{'' if visual_ok is not False else ' (expected ' + '/'.join(item['visual']) + ')'}, ${run['cost']:.3f}]")
                print(f"      {run['answer']}")
                print(f"      -> {grade.get('failure_category')}: {grade['reason']}")
    res = log["results"]
    log["summary"] = {"passed": sum(r["grade"]["verdict"] == "pass" for r in res), "total": len(res), "skill_ok": sum(r["skill_ok"] for r in res),
                      "visual_ok": sum(r.get("visual_ok") is True for r in res), "visual_checked": sum(r.get("visual_ok") is not None for r in res),
                      "tool_errors": sum(r["tool_errors"] for r in res), "tool_failures": sum(r["tool_failures"] for r in res),
                      "agent_cost": round(sum(r["cost"] for r in res), 3), "grader_cost": round(sum(r["grade"]["grader_cost"] for r in res), 3),
                      "failure_categories": {c: sum(r["grade"].get("failure_category") == c for r in res) for c in {r["grade"].get("failure_category") for r in res if r["grade"]["verdict"] != "pass"}}}
    path.write_text(json.dumps(log, indent=2, ensure_ascii=False))
    s = log["summary"]
    print(f"\n{s['passed']}/{s['total']} passed, skill routing {s['skill_ok']}/{s['total']}, visuals {s['visual_ok']}/{s['visual_checked']}, tool errors {s['tool_errors']} (failures {s['tool_failures']}), agent ${s['agent_cost']} + grader ${s['grader_cost']}\nlog: {path}")


if __name__ == "__main__":
    main()

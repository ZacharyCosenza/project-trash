import json

from .agent import MAX_SENTENCES, client, format_check
from .graph import SETTINGS

GRADER = SETTINGS["grader"]
GRADER_MODEL = GRADER["model"]
PRICE_IN, PRICE_OUT = GRADER["price_in_per_mtok"], GRADER["price_out_per_mtok"]
MAX_OUTPUT = GRADER["max_tool_chars"]

SYSTEM = """You grade one run of a data agent against the expected behaviour. Judge the final answer; the tool calls are evidence of where its numbers came from.
Fail the run if any of these hold:
- the answer contradicts or misses the expected facts;
- it states a number, place or trend that does not match the tool outputs;
- it mentions a model, SHAP, predictions, attribution or a 'typical volume'; puts names in quotation marks; explains with factors that push against the direction asked about (for example what lowered calls when asked why they are high); describes a district's typical conditions as changes or as adding calls; or states driver effects or reasons that are not in the tool outputs;
- it is padded: for a 'why' or 'worst' question it brings in earlier windows, previous counts or rival places the question didn't ask for;
- it invents data the system does not have, answers a question that should be declined, or declines one that can be answered.
- it labels a place or KPI as a problem, on track, off track or at risk (the tool reports numbers against baselines only).
- it mentions a score, rating or measure the tools do not return (for example a 'performance score'), even to say it doesn't exist, or compares against a year or a year-long baseline.
Numbers in the expected behaviour are approximate guides computed from the same data; small rounding differences are fine. Which skill or tools the agent used does not decide the verdict: report it in tools_ok only.
Reply with JSON only: {"verdict": "pass" or "fail", "answer_correct": bool, "grounded": bool, "tools_ok": bool, "failure_category": null or one of the names below, "reason": "one sentence"}.
failure_category (null on a pass): wrong_number, wrong_place, wrong_period_or_baseline, unsupported_claim, model_language, status_label, invented_measure, missed_refusal, false_refusal, incomplete, tool_error, wrong_driver."""


def render(item, run):
    steps = "\n".join(f"{i}. {t['tool']}({json.dumps(t['input'])}) -> {t['output'][:MAX_OUTPUT]}" for i, t in enumerate(run["trace"], 1))
    return (f"Question: {item['q']}\nExpected: {item['expect']}\nSuggested skills (for tools_ok only): {', '.join(item.get('skills', []))}\n\n"
            f"Tool calls:\n{steps or '(none)'}\n\nFinal answer: {run['answer']}")


def grade_run(item, run):
    response = client.messages.create(
        model=GRADER_MODEL,
        max_tokens=GRADER["max_tokens"],
        output_config={"effort": GRADER["effort"]},
        system=SYSTEM,
        messages=[{"role": "user", "content": render(item, run)}],
    )
    text = next((b.text for b in response.content if b.type == "text"), "")
    cost = (response.usage.input_tokens * PRICE_IN + response.usage.output_tokens * PRICE_OUT) / 1e6
    try:
        grade = json.loads(text[text.index("{"):text.rindex("}") + 1])
        grade["verdict"] = str(grade["verdict"]).lower()
    except (ValueError, KeyError):
        grade = {"verdict": "error", "reason": f"unparseable grader output: {text[:200]}"}
    fmt = format_check(run["answer"])
    if grade["verdict"] == "pass" and not fmt["format_ok"]:
        grade["verdict"] = "fail"
        grade["failure_category"] = "format"
        grade["reason"] = f"Format fail: {fmt['sentences']} sentences (limit {MAX_SENTENCES}). Grader: {grade['reason']}"
    return {**grade, **fmt, "grader_cost": cost}

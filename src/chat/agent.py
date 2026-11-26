import functools
import inspect
import json
import os
import re
import time
from pathlib import Path

import anthropic
from anthropic import beta_tool

from .graph import PARAMS, DATA_END, DATA_START, SETTINGS
from .tools import TOOLS, skill_index
from .tracing import TRACER

AGENT = SETTINGS["agent"]
FORMAT = SETTINGS["answer_format"]
MODEL = AGENT["model"]
PRICE_IN, PRICE_OUT = AGENT["price_in_per_mtok"], AGENT["price_out_per_mtok"]
MAX_SENTENCES = FORMAT["max_sentences"]

RULES = f"""You answer questions about NYC 311 trash complaints using tools over a knowledge graph: places (city, borough and community district), blocks (tax blocks inside a district, each with its chance of at least one call of each type in the next 28 days and the conditions behind it), and sites (addresses with 311 trash requests, whose request-level calls cover only the last 28 days), six KPIs (Dirty condition, Illegal dumping, Missed collection, Residential disposal, Litter basket, Commercial waste) and the drivers that raise or lower them.
- Call load_skill first with the best-matching skill below, then follow it.
- Visuals: call show_visual only where your skill's Visual line says to, at most once per answer, in the same turn as the data tool it matches (it takes the same ids). Never mention or describe it: the answer must stand on its own.
- Write names in plain lowercase within the sentence (small-building share, vacant or industrial land, DSNY holidays), never in quotation marks and never as snake_case ids. Name districts by their neighbourhoods (Throgs Neck, Co-op City) and blocks by their streets (the Malcolm X Blvd and Halsey St block in Bedford-Stuyvesant).
- Use only numbers and facts from tool results. Look up place ids with find_entities, blocks with find_entities (entity_type Block, by street) and street addresses with locate_address (it gives a block id and site ids the other tools accept). Never state a count for an address from before its recent window.
- Data covers {DATA_START.date()} to {DATA_END.date()}; the current day is {DATA_END.date()}. Comparisons use a rolling week (the 7 days ending on the current day, against the 7 days before) or a rolling month (the 28 days ending on the current day, against the 28 days before). "This week" means the rolling week; "recently", "this month" or no period means the rolling month. Never compare against a year or a year-long baseline.
- Be short and plain: say what is happening with its measure and comparison, then why. Explain only with what pushes in the direction asked about (the raising list for high, worst, likely or rising; the lowering list for low, best, unlikely or falling), stated directly as causes with each condition's value and, in a short clause, the reason the tool gives (explains). Never mention the previous window or earlier counts unless the question asks about a change, never mention a model, predictions or attribution, and call what lies ahead a chance or what is expected. A block's typical conditions (its size, building mix, restaurants, vacant or industrial land, litter baskets, against the median block in its district) and a place's typical conditions of its blocks explain why its level is higher than elsewhere: say it is due to them, never that they add, raise or changed anything. For a district, borough or the city, size what lies ahead as blocks expected to get a call. For worst, best, most or least, name only that place or block unless more are asked for.
- Describe changes as numbers (count, previous count, percent change, calls per 1,000 residential units, chance of a call). Do not label places or KPIs as problems, on track or off track, and never use the word risk: say chance.
- "Worst", "best", "most" or "least" about districts or boroughs: answer with the ranking the tools give, highest or lowest calls per 1,000 residential units (all six trash KPIs combined unless one is named) over the rolling month, and say that this is the measure used. About blocks or addresses: the request count over the rolling month. "Most likely" or "where next": blocks by their chance of a call in the next 28 days. Do not mention scores, ratings or measures the tools don't return, not even to say they don't exist.
- If a tool refuses or the data doesn't cover the question, say so in one sentence and name what is available instead.
- Answer in one paragraph of at most {MAX_SENTENCES} sentences, no bullets, numbers as percentages in plain words, places by name."""

SYSTEM = RULES + "\nSkills:\n" + skill_index()


def load_key():
    if os.environ.get(AGENT["key_name"]):
        return os.environ[AGENT["key_name"]]
    keys_file = PARAMS.get("chat_local", {}).get("keys_file")
    if not keys_file:
        raise RuntimeError(f"set {AGENT['key_name']}, or chat_local.keys_file in conf/local/parameters_local.yml")
    pairs = dict(line.strip().split("=", 1) for line in Path(keys_file).read_text().splitlines() if "=" in line)
    return pairs[AGENT["key_name"]].strip().strip('"').strip("'")


client = anthropic.Anthropic(api_key=load_key())
TRACER.terminal_limit = SETTINGS["logs"]["terminal_tool_chars"]


def visible_name(f):
    return f.__name__.removeprefix("tool_")


def traced(f, trace):
    defaults = {name: p.default for name, p in inspect.signature(f).parameters.items()}

    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        started = time.perf_counter()
        try:
            result = f(*args, **kwargs)
        except Exception as e:  # a tool bug must reach the log, not end the run
            result = json.dumps({"error": f"tool failed: {type(e).__name__}: {e}"})
        visual = None
        if visible_name(f) == "show_visual" and result.startswith('{"visual"'):
            payload = json.loads(result)
            if any(t.get("visual") for t in trace):
                result = json.dumps({"not_shown": "one visual per answer, and one is already shown"})
            else:
                visual, result = payload["visual"], json.dumps({"shown": payload["shown"]}, ensure_ascii=False)
        trace.append({"tool": visible_name(f), "input": kwargs or list(args), "output": result, "ms": round((time.perf_counter() - started) * 1000),
                      **({"visual": visual} if visual else {})})
        if TRACER.enabled:
            TRACER.tool(visible_name(f), {k: v for k, v in kwargs.items() if k not in defaults or defaults[k] != v}, result)
        return result
    return wrapper


def make_tools(trace):
    """The agent's tools, each recording its calls into this question's own trace, so questions can run at once."""
    return [beta_tool(traced(f, trace), name=visible_name(f)) for f in TOOLS]


tools = make_tools([])
REPAIR_SYSTEM = "You edit a draft answer so it follows the house style exactly. Reply with the edited answer only."
STYLE = f"""House style:
- At most {MAX_SENTENCES} sentences in one paragraph, no bullets, no quotation marks: what is happening (with its measure and the comparison the question asks for), then why.
- A question about the single worst or best place or block ("the worst district"): name only that one. Questions asking which places, where, or for several keep all the places the draft gives.
- Why did it rise or fall: the change, then what moved it. Do not bring in the place's level, peers or its typical conditions.
- Why is it so high or low: the level against its peers, then why. Do not bring in changes or earlier windows.
- Explain only with factors pushing in the direction asked about; drop anything pushing the other way, even to say it pushes the other way. If nothing pushes the asked way, say no clear condition explains it and stop.
- Name only the block or place asked about: no second block with the same name, no runner-up, no earlier chance unless the question asks for a change.
- A block's typical conditions (size, building mix, restaurants, vacant or industrial land, litter baskets, against the median block in its district), or a place's typical conditions of its blocks, are why its level is higher or lower: say it is due to them, with their values; never say they add, raise, contribute or account for an amount.
- What lies ahead is a chance of a call (for a block) or blocks expected to get a call (for a place); never the word risk.
- What drives a KPI in general: for each factor, say whether more of it means more or fewer calls.
- Never mention a model, predictions, attribution or a typical volume; never write snake_case ids.
- Never refer to a chart, graph, map or anything shown under the answer.
- Describe how a condition changed only as the tool's value_change says (a higher mean high is warmer, never colder).
- Keep each number exactly as the tool results give it (changes as percentages); add no facts, reasons or day-level details that the draft or tool results don't state.
- Keep every fact in the draft that answers the question (places, counts, sizes, directions, dates, what happened next); change or remove only what this style forbids."""


BANNED = re.compile(r"(?i)\b(model\w*|shap|predict\w*|attribut\w*|consistent with|typical volume|risk\w*)\b|[\"\u201c\u201d]")


def format_check(answer):
    text = answer.strip()
    sentences = [s for s in re.split(r"(?<=[.!?])(?<!\bSt\.)(?<!\bAve\.)(?<!\bMt\.)(?<!\bDr\.)(?<!\bNo\.)\s+(?=[A-Z0-9\"'(])", text) if s]
    paragraph = "\n" not in text and not re.match(r"^([-*•]|\d+\.)\s", text)
    banned = sorted({m.group(0).lower() for m in BANNED.finditer(text)})
    return {"sentences": len(sentences), "paragraph": paragraph, "banned_words": banned, "format_ok": paragraph and len(sentences) <= MAX_SENTENCES and not banned}


def render_history(history):
    return "\n".join(f"{'User' if m['role'] == 'user' else 'Agent'}: {m['content']}" for m in history)


TOOL_STATUS = {
    "load_skill": "Figurin' out the angle", "find_entities": "Lookin' up the neighbourhood", "locate_address": "Findin' the address, no GPS",
    "get_entity": "Casin' the block", "find_metrics": "Translatin' from New Yorker", "describe_metric": "Readin' the fine print",
    "describe_schema": "Readin' the fine print", "compare_kpi": "Stackin' it up against before", "rank_entities_by_change": "Rankin' the neighbourhoods",
    "get_metric_series": "Checkin' the trend", "diagnose_entity": "Figurin' out what's goin' on", "list_drivers": "Seein' what's pushin' it",
    "get_forecast": "Eyeballin' the next 28 days", "rank_blocks_by_chance": "Findin' the likeliest blocks", "list_requests": "Readin' the complaints",
    "list_context_events": "Checkin' holidays and the weather", "show_visual": "Sketchin' it on a napkin",
}


def _edit_prompt(question, draft, trace):
    results = "\n".join(f"{t['tool']}({json.dumps(t['input'])}) -> {t['output'][:FORMAT['repair_max_tool_chars']]}" for t in trace if t["tool"] not in ("load_skill", "show_visual"))
    return [{"role": "user", "content": (
        f"Question: {question}\n\nTool results:\n{results}\n\nDraft answer:\n{draft}\n\n"
        f"{STYLE}\n\nEdit the draft to follow the house style, keeping only what answers the question, with percentages in plain words.")}]


def fit_format(question, draft, trace):
    tin = tout = 0
    answer = draft
    for _ in range(FORMAT["repair_attempts"]):
        response = client.messages.create(
            model=MODEL, max_tokens=FORMAT["repair_max_tokens"], system=REPAIR_SYSTEM,
            output_config={"effort": "low"}, messages=_edit_prompt(question, answer, trace),
        )
        tin += response.usage.input_tokens
        tout += response.usage.output_tokens
        answer = next((b.text for b in response.content if b.type == "text"), answer).strip()
        if format_check(answer)["format_ok"]:
            break
    return answer, tin, tout


def ask_stream(question, history=None):
    """Answer one question as a stream of events: {"type": "status"} while the agent calls tools, {"type": "text", "delta"} as the
    style-edited answer streams, {"type": "replace", "text"} if a final format repair changed it, then {"type": "done", "result"}.
    history is earlier turns as [{"role", "content"}] text messages. Each call has its own tool trace, so several can run at once."""
    trace = []
    if TRACER.enabled:
        TRACER.emit(f"\n##### {question}")
    runner = client.beta.messages.tool_runner(
        model=MODEL,
        max_tokens=AGENT["max_tokens"],
        output_config={"effort": AGENT["effort"]},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM,
        tools=make_tools(trace),
        messages=[*(history or []), {"role": "user", "content": question}],
    )
    last, tin, tout, calls = None, 0, 0, []
    for message in runner:
        last = message
        tin += message.usage.input_tokens
        tout += message.usage.output_tokens
        for block in message.content:
            if block.type == "tool_use":
                calls.append((block.name, block.input))
                yield {"type": "status", "text": TOOL_STATUS.get(block.name, "Workin' on it")}
    draft = None if last.stop_reason == "refusal" else ("\n".join(b.text for b in last.content if b.type == "text").strip() or None)
    answer = "(no answer)"
    if draft:
        parts = []
        with client.messages.stream(model=MODEL, max_tokens=FORMAT["repair_max_tokens"], system=REPAIR_SYSTEM,
                                    output_config={"effort": "low"}, messages=_edit_prompt(question, draft, trace)) as stream:
            for text in stream.text_stream:
                parts.append(text)
                yield {"type": "text", "delta": text}
            final = stream.get_final_message()
        tin, tout = tin + final.usage.input_tokens, tout + final.usage.output_tokens
        answer = "".join(parts).strip() or draft
        if not format_check(answer)["format_ok"]:
            answer, rin, rout = fit_format(question, answer, trace)
            tin, tout = tin + rin, tout + rout
            yield {"type": "replace", "text": answer}
    else:
        yield {"type": "text", "delta": answer}
    visual = next((t["visual"] for t in trace if t.get("visual")), None) if draft else None
    if visual:
        yield {"type": "visual", "spec": visual}
    cost = (tin * PRICE_IN + tout * PRICE_OUT) / 1e6
    yield {"type": "done", "result": {"answer": answer, "draft_answer": draft, "calls": calls, "cost": cost, "tokens": {"in": tin, "out": tout},
                                      "trace": trace, "visual": visual, "stop_reason": last.stop_reason}}


def ask(question, history=None, verbose=True):
    """Answer one question (the CLI and the eval): runs ask_stream and returns its result."""
    result = None
    for event in ask_stream(question, history):
        if event["type"] == "status" and verbose and not TRACER.enabled:
            print(f"  {event['text']}...")
        elif event["type"] == "done":
            result = event["result"]
    if verbose:
        print(f"\n{result['answer']}\n\n[{len(result['calls'])} tool calls, {result['tokens']['in']} in / {result['tokens']['out']} out tokens, ${result['cost']:.3f}, edited for style]")
    return result

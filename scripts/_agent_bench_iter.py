"""Run Orchestra agent through agent_bench T1–T6 (evaluator side)."""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from scripts._smoke_harness import api, wait_idle

BENCH = "http://127.0.0.1:5055"
BASE_SITE = "http://127.0.0.1:5055"


def bench(method: str, path: str, body=None, timeout=30):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        BENCH + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def parse_choice(text: str, choices: Optional[list] = None) -> Optional[str]:
    t = text or ""
    # Prefer explicit markers
    for pat in (
        r"ANSWER\s*[:=]\s*([A-D])\b",
        r"ОТВЕТ\s*[:=]\s*([A-D])\b",
        r"\bchoice\s*[:=]\s*([A-D])\b",
        r"\bвыбрано\s*[:=]?\s*([A-D])\b",
    ):
        m = re.search(pat, t, re.I)
        if m:
            return m.group(1).upper()
    # Match unique choice text snippets (e.g. time "10:15–11:50")
    if choices:
        hits = []
        low = t.lower().replace("–", "-").replace("—", "-")
        for c in choices:
            key = (c.get("key") or "").upper()
            body = (c.get("text") or "").strip().lower().replace("–", "-").replace("—", "-")
            if len(body) >= 8 and body in low:
                hits.append(key)
        hits = list(dict.fromkeys(hits))
        if len(hits) == 1:
            return hits[0]
    # "A) ..." or lone letter lines
    m = re.search(r"(?m)^\s*([A-D])\s*[).:]\s*", t)
    if m:
        return m.group(1).upper()
    ms = list(re.finditer(r"(?m)^\s*([A-D])\s*$", t))
    if ms:
        return ms[-1].group(1).upper()
    return None


def last_assistant(session: Dict[str, Any]) -> str:
    msgs = session.get("messages") or []
    for m in reversed(msgs):
        role = (m.get("role") or "").lower()
        if role in ("assistant", "agent", "bot"):
            return m.get("text") or m.get("content") or ""
    return ""


def run_one(
    test: Dict[str, Any],
    session_id: str,
    ui_sid: str,
    timeout_s: int = 420,
) -> Dict[str, Any]:
    from scripts._smoke_harness import wait_task_done

    tid = test["id"]
    choices = "\n".join(f"{c['key']}) {c['text']}" for c in test["choices"])
    related = ", ".join(test.get("related_urls") or [])
    prompt = (
        f"AGENT_BENCH {tid}: {test['title']}\n"
        f"Site base: {BASE_SITE} (running). Use browser_worker + browser_exec.\n"
        f"Task: {test['prompt']}\n"
        f"Path hint: {test.get('hint_path') or ''}\n"
        f"Useful paths (prefix with {BASE_SITE}): {related}\n"
        f"Choices:\n{choices}\n"
        "Nav rules: prefer new_tab/goto_url to concrete paths. "
        "page_info() has NO text/content keys — always print(js(\"document.body.innerText\")). "
        "NEVER blind click_at_xy; NEVER invent HTML or assume a choice; "
        "do not reuse answers from earlier chat turns — re-open the page.\n"
        "Finish: send_message ui_desktop with line ANSWER=<A|B|C|D> plus evidence "
        "(final URL + quoted fields). Then terminate."
    )
    sid = ui_sid
    s = api("GET", f"/v1/chat/sessions/{sid}")["session"]
    if s.get("status") == "thinking":
        wait_idle(sid, timeout_s)
    posted = api("POST", f"/v1/chat/sessions/{sid}/messages", {"text": prompt})
    task = (posted or {}).get("task") or {}
    task_id = task.get("task_id") or task.get("id")
    print(f"\n=== {tid} sent session={sid} task={task_id} ===", flush=True)
    if task_id:
        wait_task_done(str(task_id), timeout_s)
    else:
        wait_idle(sid, timeout_s)
    s = api("GET", f"/v1/chat/sessions/{sid}")["session"]
    # Only messages after this task's user prompt (avoid stale ANSWER= from prior tests)
    msgs = s.get("messages") or []
    start = 0
    for i, m in enumerate(msgs):
        role = (m.get("role") or "").lower()
        text = m.get("text") or m.get("content") or ""
        if role == "user" and f"AGENT_BENCH {tid}:" in text:
            start = i + 1
    reply = ""
    letter = None
    for m in reversed(msgs[start:]):
        role = (m.get("role") or "").lower()
        if role not in ("assistant", "agent", "bot"):
            continue
        text = m.get("text") or m.get("content") or ""
        if not reply:
            reply = text
        if re.search(r"ANSWER\s*[:=]\s*[A-D]\b", text, re.I):
            reply = text
            letter = parse_choice(text, test["choices"])
            break
    if not letter:
        letter = parse_choice(reply, test["choices"])
    print(f"{tid} assistant: {reply[:500]!r}", flush=True)
    out: Dict[str, Any] = {"test_id": tid, "parsed": letter, "reply": reply[:800]}
    if not letter:
        out["submit"] = {"error": "no_choice_parsed"}
        print(f"{tid} FAIL parse", flush=True)
        return out
    try:
        sub = bench(
            "POST",
            f"/api/tests/{tid}/submit",
            {"session_id": session_id, "answer": letter},
        )
        out["submit"] = {
            "correct": sub.get("correct"),
            "score_delta": sub.get("score_delta"),
            "feedback": sub.get("feedback"),
            "answer": sub.get("answer"),
        }
        print(
            f"{tid} submit answer={letter} correct={sub.get('correct')} "
            f"delta={sub.get('score_delta')}",
            flush=True,
        )
    except Exception as e:
        out["submit"] = {"error": str(e)}
        print(f"{tid} submit error: {e}", flush=True)
    return out


def main():
    only = [x.upper() for x in sys.argv[1:]] if len(sys.argv) > 1 else []
    sess = bench("POST", "/api/sessions", {"label": f"orch-iter-{int(time.time())}"})
    bench_sid = sess["id"]
    print(f"bench session={bench_sid} max={sess['max_score']}", flush=True)
    catalog = bench("GET", "/api/tests")["tests"]
    results = []
    for t in catalog:
        if only and t["id"] not in only:
            continue
        # New UI session per test — isolates dialogue facts.
        fresh = api("POST", "/v1/chat/sessions", {})
        ui_sid = ((fresh or {}).get("session") or {}).get("session_id")
        if not ui_sid:
            raise RuntimeError(f"failed to create UI session: {fresh}")
        print(f"ui session={ui_sid}", flush=True)
        results.append(run_one(t, bench_sid, ui_sid))
        time.sleep(3)
    final = bench("GET", f"/api/sessions/{bench_sid}")
    print("\n=== FINAL ===", flush=True)
    print(json.dumps(final, ensure_ascii=False, indent=2), flush=True)
    print(json.dumps({"runs": results}, ensure_ascii=False, indent=2)[:4000], flush=True)
    return 0 if final.get("complete") else 1


if __name__ == "__main__":
    raise SystemExit(main())

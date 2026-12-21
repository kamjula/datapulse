"""DataPulse API + live simulation loop.

Run:  .venv/bin/uvicorn backend.app:app --host 0.0.0.0 --port 8000
Then open http://localhost:8000
"""
import os
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.simulator import PipelineSimulator, INJECTABLE, MULTIVARIATE
from backend.detector import AnomalyDetector, FEATURES
from backend.rag import RunbookRAG
from backend.narrator import Narrator

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sim = PipelineSimulator(seed=7)
det = AnomalyDetector()
rag = RunbookRAG(os.path.join(BASE, "runbooks"))
narrator = Narrator()

incidents: list[dict] = []
current: dict | None = None
lock = threading.Lock()
INCIDENT_GAP = 40  # ticks; events within this window belong to one incident
MAX_INCIDENTS = 200  # newest incidents kept; older ones drop off (see _record_incident)
_next_incident_id = 1  # ids come from here, not len(incidents), so trimming can never reuse one
ESCALATION_WINDOW = 600  # ticks; ~10 minutes at the live sim's 1 tick/sec
ESCALATION_MIN_HIGH = 3  # high-severity incidents in the window that trigger the hint
ESCALATION_HINT = "Consider paging on-call — 3 high-severity incidents in 10 min."


def _summarize_events(events: list[dict]) -> str:
    return " ".join(e["metric"] for e in events) + " data pipeline anomaly"


def _citation_sources(citations: list[dict]) -> list[str]:
    """Cited runbook names, each once, in the order they first matched.

    Search works on chunks, so two hits can come from the same runbook.
    The incident payload lists citations by name (the dashboard joins
    them into one line), so a repeated name would show up twice.
    """
    sources: list[str] = []
    for c in citations:
        if c["source"] not in sources:
            sources.append(c["source"])
    return sources


def _build_checklist(citations: list[dict], n_sections: int = 3) -> list[dict]:
    """Structured response checklist from the cited runbooks.

    Each cited runbook contributes its top section headings (Symptoms,
    Likely causes, Checks, ...), so the incident payload carries a
    responder-ready checklist alongside the diagnosis.
    """
    checklist: list[dict] = []
    for src in _citation_sources(citations):
        for heading in rag.section_headings(src, n_sections):
            checklist.append({"source": src, "heading": heading})
    return checklist


def _incident_severity(inc: dict) -> str:
    """Incident severity: high if any of its signals was high-severity."""
    return "high" if any(e.get("severity") == "high" for e in inc.get("events", [])) else "normal"


def _escalation_ids(incident_list: list[dict], now_t: int) -> set[int]:
    """Ids of the incidents that carry the escalation hint.

    If 3+ high-severity incidents started within the last ESCALATION_WINDOW
    ticks, each of them gets the hint — that cluster is the page-on-call moment.
    Pure function over the incident list so it is easy to unit-test.
    """
    recent_high = [
        i for i in incident_list
        if _incident_severity(i) == "high" and now_t - i["start_t"] <= ESCALATION_WINDOW
    ]
    if len(recent_high) >= ESCALATION_MIN_HIGH:
        return {i["id"] for i in recent_high}
    return set()


def _last_n(history, n: int) -> list:
    """The last n items of a history list, in order.

    Plain slicing gets the edges wrong: hist[-0:] is the whole list,
    and hist[-(-3):] drops the first 3 items instead of returning none.
    Clamp n to 0..2000 (the simulator keeps at most 2000 ticks) so a
    bad query value can never return more than the caller asked for.
    """
    n = max(0, min(n, 2000))
    if n == 0:
        return []
    return list(history)[-n:]


def _record_incident(start_t: int) -> dict:
    """Start a new incident and keep the stored history bounded.

    The sim history is capped at 2000 ticks, but the incidents list used
    to grow forever — one dict per incident, each holding its events,
    snapshot, narration, citations and checklist. A demo left running
    for days would keep all of it in memory. Keep only the newest
    MAX_INCIDENTS; the escalation rule only looks at the last 600 ticks
    and the dashboard pages 20 at a time, so nothing it shows is lost.
    Callers must hold `lock`: append + trim stay atomic with the routes.
    """
    global _next_incident_id
    inc = {
        "id": _next_incident_id,
        "start_t": start_t,
        "events": [],
        "snapshot": None,
        "narration": None,
        "citations": [],
        "checklist": [],
    }
    _next_incident_id += 1
    incidents.append(inc)
    del incidents[:-MAX_INCIDENTS]
    return inc


def simulation_loop():
    global current
    while True:
        tick = sim.step()
        events = det.update(tick)
        with lock:
            if events:
                if current is None or tick.t - current["start_t"] > INCIDENT_GAP:
                    current = _record_incident(tick.t)
                current["events"].extend(events)
                current["snapshot"] = tick.to_dict()
                if current["narration"] is None:
                    cits = rag.search(_summarize_events(events))
                    current["citations"] = _citation_sources(cits)
                    current["checklist"] = _build_checklist(cits)
                    current["narration"] = narrator.narrate(current, cits)
        time.sleep(1)


app = FastAPI(title="DataPulse")


class AskBody(BaseModel):
    question: str


@app.on_event("startup")
def startup():
    threading.Thread(target=simulation_loop, daemon=True).start()


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE, "frontend", "index.html"))


@app.get("/api/status")
def status():
    with lock:
        n_inc = len(incidents)
    return {
        "tick": sim.t,
        "warmed_up": det.warmed_up,
        "narrator_mode": narrator.mode,
        "incidents": n_inc,
        "injectable": INJECTABLE,
    }


@app.get("/api/series")
def series(metric: str = "rows", n: int = 120):
    # An unknown metric used to silently fall back to "rows", so a typo
    # like "latency" returned rows data instead of the chart asked for.
    # Reject it with a clear 400 instead, the same way /api/incidents
    # rejects an unknown severity. The frontend only ever asks for
    # valid metrics, so this changes nothing for the live dashboard.
    valid_metrics = FEATURES + ["schema_v"]
    if metric not in valid_metrics:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown metric: {metric}. "
            f"Valid values: {', '.join(valid_metrics)}.",
        )
    hist = _last_n(sim.history, n)
    return {
        "metric": metric,
        "points": [
            {"t": tk.t, "v": getattr(tk, metric), "injected": tk.injected}
            for tk in hist
        ],
    }


@app.get("/api/incidents")
def get_incidents(severity: str | None = None, limit: int = 20, offset: int = 0):
    """Incident history, newest first.

    Query params:
      severity: "high" | "normal" — filter by incident severity (omit for all)
      limit: page size (clamped to 1..100, default 20)
      offset: how many newest incidents to skip (default 0)
    Response keeps the "incidents" list (backward compatible) and adds
    "total" (matching count before paging) plus echo of limit/offset,
    and "max_incidents" (how many newest incidents the backend keeps).
    """
    # An unknown severity used to return an empty list with total 0,
    # which looks exactly like "no matching incidents" to a caller that
    # only checks the payload. Reject it with a clear 400 instead, the
    # same way /api/inject rejects unknown anomaly kinds.
    if severity is not None and severity not in ("high", "normal"):
        raise HTTPException(
            status_code=400,
            detail=f"Unknown severity: {severity}. Valid values: high, normal.",
        )
    limit = min(max(limit, 1), 100)
    offset = max(offset, 0)
    with lock:
        hint_ids = _escalation_ids(incidents, sim.t)
        items = list(reversed(incidents))
        if severity:
            items = [i for i in items if _incident_severity(i) == severity]
        total = len(items)
        payload = []
        for i in items[offset:offset + limit]:
            d = dict(i)  # shallow copy: the hint stays off the stored incident
            if i["id"] in hint_ids:
                d["escalation_hint"] = ESCALATION_HINT
            payload.append(d)
    return {
        "incidents": payload,
        "total": total,
        "limit": limit,
        "offset": offset,
        # How many newest incidents the backend keeps (see MAX_INCIDENTS):
        # the timeline uses this to drop expanded ids that can never
        # come back, so the expanded set stops growing over a long session.
        "max_incidents": MAX_INCIDENTS,
    }


@app.post("/api/inject/{kind}")
def inject(kind: str):
    # Unknown kinds used to return 200 with ok:false, which looks like
    # success to a caller that only checks the status code. Reject them
    # with a clear 400 instead. The valid set is what the simulator
    # actually accepts: the advertised kinds plus the multivariate ones.
    if kind not in INJECTABLE + MULTIVARIATE:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown anomaly kind: {kind}. "
            f"Valid kinds: {', '.join(INJECTABLE + MULTIVARIATE)}",
        )
    # The simulator only runs one injection at a time: a second inject
    # while one is running is rejected instead of cutting it short.
    # Say so with a 409 (and which kind is running) instead of
    # returning ok:true for an injection that never happened.
    if not sim.inject(kind):
        running = sim.active[0] if sim.active else None
        detail = "Another injection is already running"
        if running:
            detail += f": {running}"
        detail += f". Wait for it to finish, then inject {kind}."
        raise HTTPException(status_code=409, detail=detail)
    return {"ok": True, "kind": kind}


@app.post("/api/ask")
def ask(body: AskBody):
    # A blank question used to sail through retrieval and come back as an
    # abstain ("not in the runbooks"), which reads like the runbooks
    # don't cover the topic — when the real problem is there was no
    # question at all. Reject it up front with a clear 400, the same
    # way unknown metrics, severities and kinds are rejected.
    if not body.question.strip():
        raise HTTPException(
            status_code=400,
            detail="question must not be blank.",
        )
    cits = rag.search(body.question, k=2)
    out = narrator.answer(body.question, cits)
    # The chat UI renders a "matched: <runbook> (<score>)" line from
    # r.matches, but the answer never carried that field, so the line
    # could never show. top_sources is built for exactly this: one best
    # score per runbook for the same question.
    out["matches"] = rag.top_sources(body.question)
    return out

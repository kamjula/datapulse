"""Unit tests for the API helpers in backend/app.py.

The HTTP routes need a running server, so these cover the pure helpers
the routes are built on: event summaries, incident severity, the
escalation-hint rule, and the runbook checklist. fastapi and pydantic
are stubbed here so the module imports with the standard library only.
"""
import os
import sys
import types
import unittest

# Stubs: the helpers under test never touch the web stack, so fake the
# two imports instead of pulling in fastapi/pydantic.
_fastapi = types.ModuleType("fastapi")
_responses = types.ModuleType("fastapi.responses")
_responses.FileResponse = lambda *args, **kwargs: None  # noqa: E731


class _FastAPI:
    def __init__(self, *args, **kwargs):
        pass

    def _route(self, *args, **kwargs):
        def wrap(fn):
            return fn

        return wrap

    get = _route
    post = _route
    on_event = _route


_fastapi.FastAPI = _FastAPI
_fastapi.responses = _responses


class _HTTPException(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


_fastapi.HTTPException = _HTTPException

_pydantic = types.ModuleType("pydantic")


class _BaseModel:
    def __init__(self, **kwargs):
        # Real pydantic stores the fields; the stub only needs to hold
        # them so route code under test can read them back.
        for k, v in kwargs.items():
            setattr(self, k, v)


_pydantic.BaseModel = _BaseModel

sys.modules["fastapi"] = _fastapi
sys.modules["fastapi.responses"] = _responses
sys.modules["pydantic"] = _pydantic

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from backend import app as api  # noqa: E402
from backend.narrator import ABSTAIN  # noqa: E402


def incident(i, start_t, severities):
    return {
        "id": i,
        "start_t": start_t,
        "events": [{"metric": "rows", "severity": s} for s in severities],
    }


class TestSummarizeEvents(unittest.TestCase):
    def test_joins_metric_names(self):
        events = [{"metric": "rows"}, {"metric": "latency_sec"}]
        self.assertEqual(
            api._summarize_events(events), "rows latency_sec data pipeline anomaly"
        )

    def test_single_event(self):
        self.assertEqual(
            api._summarize_events([{"metric": "null_rate"}]),
            "null_rate data pipeline anomaly",
        )


class TestIncidentSeverity(unittest.TestCase):
    def test_high_when_any_signal_high(self):
        inc = incident(1, 10, ["normal", "high"])
        self.assertEqual(api._incident_severity(inc), "high")

    def test_normal_when_no_high(self):
        inc = incident(1, 10, ["normal", "normal"])
        self.assertEqual(api._incident_severity(inc), "normal")

    def test_normal_for_empty_events(self):
        self.assertEqual(api._incident_severity({"id": 1, "events": []}), "normal")


class TestEscalationIds(unittest.TestCase):
    def test_three_high_in_window_get_hint(self):
        now = 1000
        incs = [
            incident(1, now - 100, ["high"]),
            incident(2, now - 300, ["high"]),
            incident(3, now - 500, ["high"]),
            incident(4, now - 100, ["normal"]),
        ]
        self.assertEqual(api._escalation_ids(incs, now), {1, 2, 3})

    def test_two_high_is_not_enough(self):
        now = 1000
        incs = [incident(1, now - 100, ["high"]), incident(2, now - 200, ["high"])]
        self.assertEqual(api._escalation_ids(incs, now), set())

    def test_old_incidents_do_not_count(self):
        now = 1000
        incs = [
            incident(1, now - api.ESCALATION_WINDOW - 1, ["high"]),
            incident(2, now - 100, ["high"]),
            incident(3, now - 200, ["high"]),
        ]
        self.assertEqual(api._escalation_ids(incs, now), set())

    def test_exactly_at_window_edge_counts(self):
        now = 1000
        incs = [
            incident(1, now - api.ESCALATION_WINDOW, ["high"]),
            incident(2, now - 100, ["high"]),
            incident(3, now - 200, ["high"]),
        ]
        self.assertEqual(api._escalation_ids(incs, now), {1, 2, 3})

    def test_normal_severity_never_counts(self):
        now = 1000
        incs = [incident(i, now - 10 * i, ["normal"]) for i in (1, 2, 3)]
        self.assertEqual(api._escalation_ids(incs, now), set())


class TestBuildChecklist(unittest.TestCase):
    def test_checklist_uses_top_three_headings(self):
        out = api._build_checklist([{"source": "latency_spike.md"}])
        self.assertEqual(
            out,
            [
                {"source": "latency_spike.md", "heading": "Symptoms"},
                {"source": "latency_spike.md", "heading": "Likely causes"},
                {"source": "latency_spike.md", "heading": "Checks"},
            ],
        )

    def test_same_source_listed_once(self):
        cits = [{"source": "null_surge.md"}, {"source": "null_surge.md"}]
        out = api._build_checklist(cits)
        sources = {c["source"] for c in out}
        self.assertEqual(sources, {"null_surge.md"})
        self.assertEqual(len(out), 3)

    def test_n_sections_caps_headings(self):
        out = api._build_checklist([{"source": "stale_feed.md"}], n_sections=1)
        self.assertEqual(out, [{"source": "stale_feed.md", "heading": "Symptoms"}])

    def test_unknown_source_contributes_nothing(self):
        out = api._build_checklist([{"source": "nope.md"}])
        self.assertEqual(out, [])


class TestCitationSources(unittest.TestCase):
    def test_same_runbook_listed_once(self):
        # Two matched chunks from one runbook used to put its name in
        # the incident citations twice, and the dashboard joins that
        # list into one line, so the repeat was right there on screen.
        cits = [
            {"source": "volume_anomalies.md"},
            {"source": "volume_anomalies.md"},
            {"source": "null_surge.md"},
        ]
        self.assertEqual(
            api._citation_sources(cits),
            ["volume_anomalies.md", "null_surge.md"],
        )

    def test_order_is_first_match_order(self):
        cits = [
            {"source": "null_surge.md"},
            {"source": "volume_anomalies.md"},
            {"source": "null_surge.md"},
        ]
        self.assertEqual(
            api._citation_sources(cits),
            ["null_surge.md", "volume_anomalies.md"],
        )

    def test_no_citations(self):
        self.assertEqual(api._citation_sources([]), [])


class TestLastN(unittest.TestCase):
    def test_zero_returns_nothing(self):
        self.assertEqual(api._last_n([1, 2, 3], 0), [])

    def test_negative_returns_nothing(self):
        self.assertEqual(api._last_n([1, 2, 3], -5), [])

    def test_returns_last_n_in_order(self):
        self.assertEqual(api._last_n([1, 2, 3, 4, 5], 2), [4, 5])

    def test_n_larger_than_history_returns_all(self):
        self.assertEqual(api._last_n([1, 2, 3], 120), [1, 2, 3])

    def test_huge_n_is_capped_not_an_error(self):
        hist = list(range(10))
        self.assertEqual(api._last_n(hist, 100000), hist)


class TestSeriesRoute(unittest.TestCase):
    def _step(self, n):
        for _ in range(n):
            api.sim.step()

    def test_n_zero_returns_no_points(self):
        self._step(5)
        self.assertEqual(api.series(n=0)["points"], [])

    def test_negative_n_returns_no_points(self):
        self._step(5)
        self.assertEqual(api.series(n=-3)["points"], [])

    def test_n_returns_last_points_in_order(self):
        self._step(5)
        out = api.series(n=2)
        hist = list(api.sim.history)
        self.assertEqual(
            [p["t"] for p in out["points"]], [tk.t for tk in hist[-2:]]
        )

    def test_unknown_metric_is_400_not_silent_rows(self):
        self._step(5)
        with self.assertRaises(api.HTTPException) as ctx:
            api.series(metric="bogus", n=2)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("bogus", ctx.exception.detail)
        self.assertIn("rows", ctx.exception.detail)

    def test_metric_typo_is_400_not_silent_rows(self):
        self._step(5)
        with self.assertRaises(api.HTTPException) as ctx:
            api.series(metric="latency", n=2)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("latency", ctx.exception.detail)

    def test_valid_metric_still_returns_its_own_points(self):
        self._step(5)
        out = api.series(metric="latency_sec", n=2)
        self.assertEqual(out["metric"], "latency_sec")
        self.assertEqual(len(out["points"]), 2)


class TestInjectRoute(unittest.TestCase):
    def test_unknown_kind_is_400_not_silent_ok_false(self):
        with self.assertRaises(api.HTTPException) as ctx:
            api.inject("not_a_real_anomaly")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("not_a_real_anomaly", ctx.exception.detail)
        self.assertIn("volume_spike", ctx.exception.detail)

    def test_unknown_kind_injects_nothing(self):
        try:
            api.inject("not_a_real_anomaly")
        except api.HTTPException:
            pass
        self.assertIsNone(api.sim.active)

    def test_valid_kind_still_returns_ok(self):
        out = api.inject("volume_spike")
        self.assertEqual(out, {"ok": True, "kind": "volume_spike"})
        self.assertEqual(api.sim.active[0], "volume_spike")
        api.sim.active = None  # reset so later tests see a clean simulator

    def test_multivariate_kind_still_accepted(self):
        # The simulator accepts these too, so the route must not reject
        # them while fixing the unknown-kind case.
        out = api.inject("slow_burn")
        self.assertEqual(out, {"ok": True, "kind": "slow_burn"})
        api.sim.active = None

    def test_second_inject_while_busy_is_409_not_silent_ok(self):
        # The simulator rejects a second inject while one is running;
        # the route used to ignore that and answer ok:true anyway, so
        # the demo button looked like it worked when nothing happened.
        out = api.inject("volume_spike")
        self.assertEqual(out, {"ok": True, "kind": "volume_spike"})
        try:
            with self.assertRaises(api.HTTPException) as ctx:
                api.inject("latency_spike")
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertIn("volume_spike", ctx.exception.detail)
            self.assertIn("latency_spike", ctx.exception.detail)
            # The running injection was not cut short by the rejected one.
            self.assertEqual(api.sim.active[0], "volume_spike")
        finally:
            api.sim.active = None

    def test_inject_works_again_once_the_first_finishes(self):
        api.inject("volume_spike")
        for _ in range(12):  # volume_spike lasts 12 ticks
            api.sim.step()
        self.assertIsNone(api.sim.active)
        out = api.inject("latency_spike")
        self.assertEqual(out, {"ok": True, "kind": "latency_spike"})
        api.sim.active = None


class TestIncidentsRoute(unittest.TestCase):
    def setUp(self):
        self.saved = api.incidents
        api.incidents = [
            incident(1, 10, ["high"]),
            incident(2, 20, ["normal"]),
            incident(3, 30, ["high", "normal"]),
        ]

    def tearDown(self):
        api.incidents = self.saved

    def test_unknown_severity_is_400_not_empty_list(self):
        with self.assertRaises(api.HTTPException) as ctx:
            api.get_incidents(severity="critical")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("critical", ctx.exception.detail)
        self.assertIn("high", ctx.exception.detail)
        self.assertIn("normal", ctx.exception.detail)

    def test_typo_severity_is_400(self):
        with self.assertRaises(api.HTTPException) as ctx:
            api.get_incidents(severity="hihg")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_valid_severity_still_filters(self):
        out = api.get_incidents(severity="high")
        self.assertEqual([i["id"] for i in out["incidents"]], [3, 1])
        self.assertEqual(out["total"], 2)

    def test_normal_severity_still_filters(self):
        out = api.get_incidents(severity="normal")
        self.assertEqual([i["id"] for i in out["incidents"]], [2])
        self.assertEqual(out["total"], 1)

    def test_omitted_severity_returns_all(self):
        out = api.get_incidents()
        self.assertEqual(out["total"], 3)

    def test_response_reports_max_incidents(self):
        # The timeline needs the backend's retention cap to prune
        # expanded ids that fell off the capped history.
        out = api.get_incidents()
        self.assertEqual(out["max_incidents"], api.MAX_INCIDENTS)


class TestIncidentCap(unittest.TestCase):
    def setUp(self):
        self.saved_incidents = api.incidents
        self.saved_next = api._next_incident_id
        api.incidents = []
        api._next_incident_id = 1

    def tearDown(self):
        api.incidents = self.saved_incidents
        api._next_incident_id = self.saved_next

    def test_new_incident_gets_next_id(self):
        inc = api._record_incident(10)
        self.assertEqual(inc["id"], 1)
        self.assertEqual(inc["start_t"], 10)
        self.assertEqual(inc["events"], [])
        self.assertEqual(api._record_incident(20)["id"], 2)

    def test_list_is_capped_at_max(self):
        for t in range(api.MAX_INCIDENTS + 5):
            api._record_incident(t)
        self.assertEqual(len(api.incidents), api.MAX_INCIDENTS)

    def test_cap_keeps_newest(self):
        for t in range(api.MAX_INCIDENTS + 5):
            api._record_incident(t)
        self.assertEqual(api.incidents[0]["start_t"], 5)
        self.assertEqual(api.incidents[-1]["start_t"], api.MAX_INCIDENTS + 4)

    def test_ids_stay_unique_after_trimming(self):
        # Ids used to be len(incidents) + 1, so trimming old incidents
        # would hand a new incident an id still in the list.
        for t in range(api.MAX_INCIDENTS + 5):
            api._record_incident(t)
        ids = [i["id"] for i in api.incidents]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[0], 6)
        self.assertEqual(ids[-1], api.MAX_INCIDENTS + 5)

    def test_under_the_cap_nothing_is_dropped(self):
        for t in range(3):
            api._record_incident(t)
        self.assertEqual([i["id"] for i in api.incidents], [1, 2, 3])
class TestAskRoute(unittest.TestCase):
    def test_response_includes_matches_the_ui_renders(self):
        # The chat UI reads r.matches for its "matched: ..." line; the
        # endpoint used to leave that field out, so the line never showed.
        out = api.ask(types.SimpleNamespace(question="why are rows spiking?"))
        self.assertIn("matches", out)
        self.assertTrue(out["matches"])
        for m in out["matches"]:
            self.assertEqual(set(m.keys()), {"source", "score"})
            self.assertTrue(m["source"].endswith(".md"))
            self.assertGreater(m["score"], 0)
        # matches cover the cited runbooks (top_sources searches a wider
        # net than the top-2 chunks the answer cites, so it may list more)
        self.assertTrue(set(out["citations"]) <= {m["source"] for m in out["matches"]})
        self.assertIn("text", out)
        self.assertIn("mode", out)

    def test_off_topic_question_has_empty_matches_and_abstains(self):
        out = api.ask(
            types.SimpleNamespace(question="how do I bake a chocolate cake")
        )
        self.assertEqual(out["matches"], [])
        self.assertEqual(out["text"].strip(), ABSTAIN)


class TestAskBlankQuestion(unittest.TestCase):
    def test_blank_question_is_400(self):
        # A blank question used to come back as an abstain ("not in the
        # runbooks") — the wrong diagnosis when there was no question.
        for q in ("", "   ", "\n\t"):
            with self.assertRaises(api.HTTPException) as ctx:
                api.ask(api.AskBody(question=q))
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertIn("blank", ctx.exception.detail)

    def test_real_question_still_answers(self):
        out = api.ask(api.AskBody(question="what do I do about a null surge?"))
        self.assertIn("null_surge.md", out["citations"])
        self.assertNotEqual(out["text"].strip(), ABSTAIN)


if __name__ == "__main__":
    unittest.main()

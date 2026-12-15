"""rolling evaluation memory and evaluator history in user.db. Fake model only, no
provider, no paid calls. Each test gets a fresh user.db (migrated) and the seeded canonical
facts; traces come from the real agent loop over the seeded reference data."""

import gc
import json
import time
import uuid
import weakref
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import chat_store
from app.config import get_settings
from app.db import app_engine
from app.evaluator import runtime, store
from app.evaluator.engine import Evaluator
from app.evaluator.facts import Facts
from app.evaluator.store import EvaluatorSettings, JobMeta
from app.models import Conversation
from app.models.evaluation import EvalClaim, EvalDailyAggregate, EvalMaintenanceLog, EvalResult
from app.user_data import migrate
from tests.test_evaluator_engine import trace_for

POKEMON = ("get_pokemon", '{"pokemon": "pikachu"}')


@pytest.fixture
def user_engine(tmp_path: Path):
    db = tmp_path / "user.db"
    migrate(db)
    engine = app_engine(db, get_settings().reference_db)
    yield engine
    engine.dispose()


@pytest.fixture
def canonical(session: Session) -> Facts:
    return Facts.from_reference(session)


def make_service(engine, canonical: Facts, **overrides) -> runtime.EvaluationService:
    settings = EvaluatorSettings(mode="deterministic", workers=0)
    for k, v in overrides.items():
        setattr(settings, k, v)
    return runtime.EvaluationService(engine, settings, canonical=lambda: canonical)


def saved_answer(engine, answer: str) -> tuple[int, uuid.UUID]:
    with Session(engine) as s:
        conv = chat_store.create_conversation(s, "question", "fake/model")
        chat_store.add_message(s, conv, "user", "question")
        msg = chat_store.add_message(s, conv, "assistant", answer, model="fake/model")
        s.commit()
        return msg.id, conv.id


def submit(service, session, engine, answer: str, *calls) -> tuple[bool, int]:
    collector = service.collector()
    trace = trace_for(session, answer, *calls)
    collector.record(trace)
    message_id, conv_id = saved_answer(engine, answer)
    return collector.submit(
        answer, assistant_message_id=message_id, conversation_id=conv_id
    ), message_id


def rows(engine, model=EvalResult) -> list:
    with Session(engine) as s:
        return list(s.scalars(select(model)))


def every_stored_value(engine) -> str:
    """Everything the evaluator tables hold, as text: for 'no duplicated chat text' checks."""
    with engine.connect() as conn:
        out = []
        for table in (
            "eval_results",
            "eval_claims",
            "eval_daily_aggregates",
            "eval_maintenance_log",
        ):
            out += [
                json.dumps(list(r), default=str)
                for r in conn.execute(text(f"SELECT * FROM {table}"))
            ]
        return "\n".join(out)


# --- Position-only storage and the inspector --------------------------------------------------


def test_scored_result_is_stored_by_position_only(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    answer = "Pikachu is Electric-type. It has a base Speed of 90."
    queued, message_id = submit(service, session, user_engine, answer, POKEMON)
    service.run_pending()
    [result] = rows(user_engine)
    assert queued and result.status == "scored" and result.cai is not None
    assert (
        result.assistant_message_id == message_id
        and result.message_fingerprint == store.fingerprint(answer)
    )
    assert (result.n, result.d_s, result.d_c, result.g) == (2, 2, 0, 2)
    assert (
        result.score_formula_version == "cai-v1"
        and result.evaluator_version
        and result.canonical_data_version
    )
    claims = rows(user_engine, EvalClaim)
    assert [c.kind for c in claims] == ["types", "stat"]
    assert claims[1].spans == [[26, 52], [0, 25]]  # "It has..." relies on the earlier sentence
    assert all(c.evidence_refs and c.source_refs and c.truth_assessable for c in claims)
    stored = every_stored_value(user_engine)
    assert "Pikachu is Electric-type" not in stored and "base Speed of 90" not in stored
    assert "flavor_text" not in stored and "evolution_family" not in stored  # no tool output


def test_inspector_rebuilds_claim_text_from_the_saved_message(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    answer = "⚡ **Pikachu** is Electric-type.\n\n- Speed: 90\n- Attack: 55"
    submit(service, session, user_engine, answer, POKEMON)
    service.run_pending()
    [result] = rows(user_engine)
    with Session(user_engine) as s:
        detail = store.inspect(s, result.id)
    assert detail["message"] == "available"
    texts = [c["text"] for c in detail["claims"]]
    assert texts[0] == ["⚡ **Pikachu** is Electric-type."]  # one code point, offsets still exact
    assert texts[1][0] == "Speed: 90" and texts[1][1] == texts[0][0]  # the row and its subject
    for c in detail["claims"]:
        for (s_, e), t in zip(c["spans"], c["text"], strict=True):
            assert answer[s_:e] == t


def test_a_changed_message_is_never_highlighted(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    _, message_id = submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    with Session(user_engine) as s:
        msg = s.get(chat_store.Message, message_id)
        msg.content = "Pikachu is Grass-type."
        s.commit()
        detail = store.inspect(s, rows(user_engine)[0].id)
    assert detail["message"] == "changed" and all(c["text"] is None for c in detail["claims"])
    assert detail["result"]["cai"] is not None  # scores and metadata are still shown


def test_golden_fixture_results_point_at_the_fixture(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    collector = service.collector(mode="offline", golden_case_id="g999-test")
    answer = "Pikachu is Electric-type."
    collector.record(trace_for(session, answer, POKEMON))
    collector.submit(answer)
    service.run_pending()
    [result] = rows(user_engine)
    assert (
        result.mode == "offline"
        and result.golden_case_id == "g999-test"
        and result.assistant_message_id is None
    )
    with Session(user_engine) as s:
        found = store.inspect(s, result.id, {"g999-test": answer})
        missing = store.inspect(s, result.id, {})
    assert found["message"] == "available" and found["claims"][0]["text"] == [answer]
    assert missing["message"] == "missing" and missing["claims"][0]["text"] is None


# --- Evaluator off, admission and the rolling lifecycle ---------------------------------------


def test_evaluator_off_is_a_complete_no_op(user_engine, canonical) -> None:
    service = runtime.EvaluationService(
        user_engine, EvaluatorSettings(mode="off"), canonical=lambda: canonical
    )
    service.start()
    assert service.collector() is None and service._threads == [] and service._evaluator is None
    assert runtime.service() is None  # nothing installed unless the user turns it on


def test_queue_and_buffer_limits_skip_without_scores(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical, queue_max_jobs=1)
    assert submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)[0]
    assert not submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)[0]
    tiny = make_service(user_engine, canonical, trace_buffer_bytes=1_000)
    assert not submit(tiny, session, user_engine, "Pikachu is Electric-type.", POKEMON)[0]
    service.run_pending()
    tiny.run_pending()
    by_status = sorted((r.status, r.status_reason) for r in rows(user_engine))
    assert by_status == [
        ("scored", None),
        ("skipped", "queue_full"),
        ("skipped", "trace_buffer_budget"),
    ]
    for r in rows(user_engine):
        if r.status == "skipped":
            assert r.n is None and r.cai is None and r.d_s is None  # never a made-up score
    assert service.queued_bytes == service.in_flight_bytes == tiny.queued_bytes == 0


def test_core_budget_is_part_of_admission(user_engine, canonical, session) -> None:
    service = make_service(
        user_engine,
        canonical,
        core_bytes=runtime.WORKER_ALLOWANCE + 1_000,
        trace_buffer_bytes=1_000,
    )
    assert not submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)[0]
    service.run_pending()
    assert rows(user_engine)[0].status_reason in ("core_budget", "trace_buffer_budget")


def test_two_workers_evaluate_concurrently_and_release_everything(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical, workers=2)
    service.start()
    try:
        assert len(service._threads) == 2
        for _ in range(40):  # a burst: both workers commit at once, often
            submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
        deadline = time.monotonic() + 30
        while service.counters["committed:scored"] < 40 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        service.stop()
    # Regression: concurrent SQLite writers used to lose evaluations to "database is locked".
    assert service.counters["write_failed"] == 0
    assert len(rows(user_engine)) == 40 and all(r.status == "scored" for r in rows(user_engine))
    assert service.queued_bytes == service.in_flight_bytes == service.in_flight == 0


def test_shutdown_records_pending_jobs_as_interrupted(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    for _ in range(3):
        submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.stop()
    assert [r.status_reason for r in rows(user_engine)] == ["shutdown"] * 3
    assert all(r.status == "interrupted" and r.cai is None for r in rows(user_engine))
    assert service.queued_bytes == 0 and service.collector() is None


def test_a_stale_job_times_out_instead_of_scoring(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical, job_timeout_s=0.0)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    time.sleep(0.01)
    service.run_pending()
    assert [(r.status, r.status_reason) for r in rows(user_engine)] == [("interrupted", "timeout")]


def test_a_failed_write_is_retried_then_recorded_and_buffers_released(
    user_engine, canonical, session, monkeypatch
) -> None:
    real = store.record
    attempts = []

    def flaky(s, settings, meta, status, reason=None, result=None, now=None, known=None):
        attempts.append(status)
        if status == "scored":
            raise OperationalError("INSERT", {}, Exception("disk I/O error"))
        return real(s, settings, meta, status, reason, result, now, known)

    monkeypatch.setattr(store, "record", flaky)
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    assert attempts == ["scored"] * runtime.WRITE_ATTEMPTS + [
        "failed"
    ]  # retries, then the terminal record
    assert [(r.status, r.status_reason, r.cai) for r in rows(user_engine)] == [
        ("failed", "write_failed", None)
    ]
    assert service.in_flight_bytes == 0 and service.counters["write_failed"] == 1


def test_scores_stay_queryable_after_the_evidence_is_released(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    collector = service.collector()
    trace = trace_for(session, "Pikachu is Electric-type.", POKEMON)
    ref = weakref.ref(trace)
    collector.record(trace)
    message_id, conv_id = saved_answer(user_engine, "Pikachu is Electric-type.")
    collector.submit(
        "Pikachu is Electric-type.", assistant_message_id=message_id, conversation_id=conv_id
    )
    del trace
    service.run_pending()
    gc.collect()
    assert ref() is None  # nothing holds the answer or tool output any more
    with Session(user_engine) as s:
        [point] = store.points(s)
    assert point["status"] == "scored" and point["cai"] is not None and point["counts"]["n"] == 1


def test_a_crash_loses_only_uncommitted_evaluations(user_engine, canonical, session) -> None:
    first = make_service(user_engine, canonical)
    for _ in range(3):
        submit(first, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    first._process(first._take())  # one committed; then the process "dies" without stop()
    del first
    restarted = make_service(user_engine, canonical)
    assert restarted.status()["queued"] == 0  # no spool: the two pending jobs are gone
    assert [r.status for r in rows(user_engine)] == ["scored"]


def test_semantic_layer_off_is_recorded(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    [r] = rows(user_engine)
    assert r.semantic_judge_enabled is False and r.m_s == r.m_c == 0


# --- Quota, retention and deletion ------------------------------------------------------------


def _records(
    engine, canonical, session, n: int, settings: EvaluatorSettings, start: datetime
) -> None:
    ev = Evaluator(canonical)
    trace = trace_for(session, "Pikachu is Electric-type.", POKEMON)
    result = ev.evaluate(trace)
    for i in range(n):
        meta = JobMeta(
            trace_id=uuid.uuid4(),
            mode="dynamic",
            provider="fake",
            model="fake/model",
            message_fingerprint=store.fingerprint("Pikachu is Electric-type."),
        )
        with Session(engine) as s, s.begin():
            store.record(
                s, settings, meta, "scored", None, result, now=start + timedelta(minutes=i)
            )


def test_quota_drops_oldest_details_logs_it_and_keeps_the_trend(
    user_engine, canonical, session
) -> None:
    settings = EvaluatorSettings(mode="deterministic")
    settings.quota_bytes = 6_000  # a few rows' worth (validation allows >= 1 MiB from the UI)
    _records(user_engine, canonical, session, 12, settings, datetime(2026, 11, 1, tzinfo=UTC))
    kept = rows(user_engine)
    with Session(user_engine) as s:
        used = store.evaluator_bytes(s)
        logs = list(s.scalars(select(EvalMaintenanceLog)))
        [agg] = s.scalars(select(EvalDailyAggregate)).all()
    assert 0 < len(kept) < 12 and used <= settings.quota_bytes
    assert logs and all(log.action == "quota_drop_oldest_details" for log in logs)
    assert len(logs) == 1 and logs[0].rows == 12 - len(kept)  # one merged row: bounded, exact
    assert agg.responses == 12  # the trend counts every response, including dropped details


def test_quota_stop_recording_keeps_aggregates_and_says_so(user_engine, canonical, session) -> None:
    settings = EvaluatorSettings(mode="deterministic", on_quota="stop_recording_details")
    settings.quota_bytes = 3_000
    _records(user_engine, canonical, session, 6, settings, datetime(2026, 11, 1, tzinfo=UTC))
    with Session(user_engine) as s:
        actions = {log.action for log in s.scalars(select(EvalMaintenanceLog))}
        [agg] = s.scalars(select(EvalDailyAggregate)).all()
    assert len(rows(user_engine)) < 6 and "detail_not_recorded" in actions and agg.responses == 6


def test_detail_and_aggregate_retention_are_separate(user_engine, canonical, session) -> None:
    settings = EvaluatorSettings(
        mode="deterministic", detail_retention_days=30, aggregate_retention_days=None
    )
    old, recent = datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 11, 10, tzinfo=UTC)
    _records(user_engine, canonical, session, 2, settings, old)
    _records(user_engine, canonical, session, 2, settings, recent)
    now = datetime(2026, 11, 14, tzinfo=UTC)
    with Session(user_engine) as s, s.begin():
        assert store.apply_retention(s, settings, now) == {"details": 2, "aggregates": 0}
    with Session(user_engine) as s:
        assert len(list(s.scalars(select(EvalResult)))) == 2
        assert len(list(s.scalars(select(EvalDailyAggregate)))) == 2  # trend kept
    settings.aggregate_retention_days = 30
    with Session(user_engine) as s, s.begin():
        assert store.apply_retention(s, settings, now)["aggregates"] == 1
    with Session(user_engine) as s:
        actions = [log.action for log in s.scalars(select(EvalMaintenanceLog))]
    assert actions == ["retention_details", "retention_aggregates"]


def test_deleting_a_chat_removes_its_detail_but_not_the_trend(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    with Session(user_engine) as s:
        conv = s.scalars(select(Conversation)).one()
        chat_store.delete_conversation(s, conv.id)
        s.commit()
    assert rows(user_engine) == [] and rows(user_engine, EvalClaim) == []
    assert rows(user_engine, EvalDailyAggregate)[0].responses == 1


def test_the_user_can_delete_details_and_aggregates_separately(
    user_engine, canonical, session
) -> None:
    _records(
        user_engine,
        canonical,
        session,
        3,
        EvaluatorSettings(mode="deterministic"),
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    with Session(user_engine) as s, s.begin():
        assert store.delete_details(s) == 3
    assert rows(user_engine) == [] and len(rows(user_engine, EvalDailyAggregate)) == 1
    with Session(user_engine) as s, s.begin():
        assert store.delete_aggregates(s) == 1
    with Session(user_engine) as s:
        assert [log.action for log in s.scalars(select(EvalMaintenanceLog))] == [
            "user_deleted_details",
            "user_deleted_aggregates",
        ]


def test_long_history_trend_sums_counts_not_scores(user_engine, canonical, session) -> None:
    """Days with different claim counts: the daily CAI comes from summed counts."""
    ev = Evaluator(canonical)
    good = ev.evaluate(
        trace_for(session, "Pikachu is Electric-type. Raichu has a base Speed of 110.", POKEMON)
    )
    bad = ev.evaluate(trace_for(session, "Pikachu is Grass-type.", POKEMON))
    settings = EvaluatorSettings(mode="deterministic")
    day = datetime(2026, 11, 2, tzinfo=UTC)
    scores = []
    for i, result in enumerate([good, good, bad] * 20):
        meta = JobMeta(trace_id=uuid.uuid4(), mode="dynamic", provider="fake", model="fake/model")
        with Session(user_engine) as s, s.begin():
            store.record(
                s,
                settings,
                meta,
                "scored" if result.cai is not None else "na",
                None,
                result,
                now=day + timedelta(seconds=i),
            )
        scores.append(result.cai)
    with Session(user_engine) as s:
        [point] = store.trend(s)
        series = store.points(s)
    assert point["responses"] == 60 and len(series) == 60
    mean_of_scores = sum(scores) / len(scores)
    assert point["cai"] != pytest.approx(mean_of_scores)  # aggregation is over counts
    # The eligible sums are exposed so the UI can combine rows by adding integers; the formula
    # applied to them reproduces the row's CAI exactly.
    e = point["eligible_counts"]
    eligible = [r for r in [good, good, bad] * 20 if r.cai is not None]
    assert e["n"] == sum(r.counts["n"] for r in eligible) and 0 <= e["s"] <= e["r"] <= e["n"]
    rebuilt = 100 * (e["s"] / e["n"]) * (0.70 + 0.20 * e["g"] / e["n"] + 0.10 * e["r"] / e["n"])
    assert point["cai"] == pytest.approx(min(100.0, rebuilt))
    assert [p["created_at"] for p in series] == sorted(p["created_at"] for p in series)


def test_settings_round_trip_and_validation(user_engine) -> None:
    with Session(user_engine) as s, s.begin():
        store.save_settings(s, EvaluatorSettings(mode="deterministic", detail_retention_days=7))
    with Session(user_engine) as s:
        loaded = store.load_settings(s)
    assert (
        loaded.mode == "deterministic" and loaded.detail_retention_days == 7 and loaded.workers == 2
    )
    with pytest.raises(ValueError):
        EvaluatorSettings(trace_buffer_bytes=300 * store.MiB).validate()  # must fit inside core
    with pytest.raises(ValueError):
        EvaluatorSettings(detail_retention_days=0).validate()


# --- API --------------------------------------------------------------------------------------


def test_api_serves_history_inspector_settings_and_deletion(
    user_engine, canonical, session
) -> None:
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app

    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()

    def override():
        with Session(user_engine) as s:
            yield s

    app.dependency_overrides[get_session] = override
    try:
        client = TestClient(app)
        [point] = client.get("/evaluations").json()
        assert point["status"] == "scored" and point["counts"]["n"] == 1
        detail = client.get(f"/evaluations/{point['id']}").json()
        assert detail["message"] == "available" and detail["claims"][0]["text"] == [
            "Pikachu is Electric-type."
        ]
        assert client.get(f"/evaluations/{uuid.uuid4()}").status_code == 404
        assert client.get("/evaluations/trend").json()[0]["responses"] == 1
        assert client.get("/evaluator/status").json()["mode"] == "off"  # nothing installed
        bad = client.put(
            "/evaluator/settings", json={"mode": "deterministic", "detail_retention_days": 0}
        )
        assert bad.status_code == 422
        ok = client.put("/evaluator/settings", json={"mode": "off", "detail_retention_days": 30})
        assert ok.status_code == 200 and ok.json()["detail_retention_days"] == 30
        assert runtime.service() is None  # off: still nothing running
        assert client.delete("/evaluations").json() == {"deleted_details": 1}
        assert client.delete("/evaluations/aggregates").json() == {"deleted_aggregates": 1}
    finally:
        app.dependency_overrides.clear()
        runtime.install(None)


# --- Final review (PR #14): aggregation, queue, privacy, API, SQLite, integrity ---------------


def _linked(
    engine, canonical, session, answer: str, when: datetime, evaluator_version: str | None = None
):
    """One evaluated response linked to a saved chat message, recorded at `when`."""
    result = Evaluator(canonical).evaluate(trace_for(session, answer, POKEMON))
    if evaluator_version:
        result = result.model_copy(update={"evaluator_version": evaluator_version})
    message_id, conv_id = saved_answer(engine, answer)
    meta = JobMeta(
        trace_id=uuid.uuid4(),
        mode="dynamic",
        provider="fake",
        model="fake/model",
        assistant_message_id=message_id,
        conversation_id=conv_id,
        message_fingerprint=store.fingerprint(answer),
    )
    status = "scored" if result.cai is not None else "na"
    with Session(engine) as s, s.begin():
        store.record(
            s, EvaluatorSettings(mode="deterministic"), meta, status, None, result, now=when
        )
    return result, conv_id


def _trend_totals(engine) -> dict:
    with Session(engine) as s:
        trend = store.trend(s)
    return {
        "responses": sum(r["responses"] for r in trend),
        "n": sum(r["counts"]["n"] for r in trend),
    }


def test_details_and_daily_totals_never_double_count(user_engine, canonical, session) -> None:
    """Totals are written once, when a response is recorded; details are separate. Retention,
    chat deletion and quota drops remove details only: the trend neither loses nor repeats."""
    old, today = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 14, tzinfo=UTC)
    made = [
        _linked(user_engine, canonical, session, "Pikachu is Electric-type.", old),
        _linked(
            user_engine,
            canonical,
            session,
            "Pikachu is Electric-type. Raichu has a base Speed of 110.",
            old,
        ),
        _linked(user_engine, canonical, session, "Pikachu is Grass-type.", today),
        _linked(user_engine, canonical, session, "Raichu has a base Speed of 110.", today),
    ]
    expected = {"responses": 4, "n": sum(r.counts["n"] for r, _ in made)}
    assert _trend_totals(user_engine) == expected and len(rows(user_engine)) == 4
    with Session(user_engine) as s, s.begin():
        store.apply_retention(
            s, EvaluatorSettings(mode="deterministic", detail_retention_days=7), now=today
        )
    assert len(rows(user_engine)) == 2 and _trend_totals(user_engine) == expected
    with Session(user_engine) as s:
        chat_store.delete_conversation(s, made[2][1])
        s.commit()
    assert len(rows(user_engine)) == 1 and _trend_totals(user_engine) == expected
    with Session(user_engine) as s:  # the per-response series only ever reads details
        assert [p["counts"]["n"] for p in store.points(s)] == [made[3][0].counts["n"]]


def test_different_versions_are_never_merged_into_one_trend_row(
    user_engine, canonical, session
) -> None:
    from app.evaluator.engine import EVALUATOR_VERSION

    day = datetime(2026, 11, 14, tzinfo=UTC)
    _linked(user_engine, canonical, session, "Pikachu is Electric-type.", day)
    _linked(
        user_engine,
        canonical,
        session,
        "Pikachu is Electric-type.",
        day,
        evaluator_version="deterministic:older",
    )
    with Session(user_engine) as s:
        trend = store.trend(s)
    assert len(trend) == 2
    assert {r["versions"][0] for r in trend} == {"deterministic:older", EVALUATOR_VERSION}


def test_cohort_cai_comes_from_eligible_counts_and_skips_never_score(
    user_engine, canonical, session
) -> None:
    day = datetime.now(UTC)
    good, _ = _linked(
        user_engine,
        canonical,
        session,
        "Pikachu is Electric-type. Raichu has a base Speed of 110.",
        day,
    )
    bad, _ = _linked(user_engine, canonical, session, "Pikachu is Grass-type.", day)
    empty, _ = _linked(user_engine, canonical, session, "Happy to help.", day)  # no claims: N/A
    service = make_service(user_engine, canonical, queue_max_jobs=0)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)  # skipped
    service.run_pending()
    with Session(user_engine) as s:
        trend = store.trend(s)
    # A skipped response was never evaluated, so it has no evaluator or data version: it is its
    # own row (versions blank, CAI null), never folded into the evaluated cohort.
    [row] = [t for t in trend if t["versions"][0]]
    [skipped] = [t for t in trend if not t["versions"][0]]
    assert (skipped["responses"], skipped["not_evaluated"], skipped["cai"]) == (0, 1, None)
    n = good.counts["n"] + bad.counts["n"]
    sup = good.counts["d_s"] + bad.counts["d_s"]
    g = good.counts["g"] + bad.counts["g"]
    r = sup + good.counts["d_c"] + bad.counts["d_c"]
    expected = 100 * (sup / n) * (0.70 + 0.20 * g / n + 0.10 * r / n)
    assert empty.cai is None
    assert (row["responses"], row["eligible"], row["not_evaluated"]) == (3, 2, 0)
    assert row["cai"] == pytest.approx(expected)
    assert row["cai"] != pytest.approx((good.cai + bad.cai) / 2)  # never a mean of scores
    for stored in rows(user_engine):
        if stored.status in ("skipped", "interrupted", "failed"):
            assert stored.n is None and stored.cai is None and stored.g is None


def test_a_staggered_workload_drains_without_skips_or_waiting(
    user_engine, canonical, session
) -> None:
    """Realistic pacing (a turn every 25 ms is far faster than people chat): nothing skipped,
    the queue stays short and handing a turn over never waits."""
    service = make_service(user_engine, canonical, workers=2)
    service.start()
    waits, depth = [], 0
    try:
        for _ in range(40):
            collector = service.collector()
            collector.record(trace_for(session, "Pikachu is Electric-type.", POKEMON))
            message_id, conv_id = saved_answer(user_engine, "Pikachu is Electric-type.")
            t = time.perf_counter()
            assert collector.submit(
                "Pikachu is Electric-type.",
                assistant_message_id=message_id,
                conversation_id=conv_id,
            )
            waits.append(time.perf_counter() - t)
            depth = max(depth, len(service._queue))
            time.sleep(0.025)
        deadline = time.monotonic() + 20
        while service.counters["committed:scored"] < 40 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        service.stop()
    assert service.counters["committed:scored"] == 40
    assert not any(k.startswith("skipped") for k in service.counters)
    assert depth <= 3 and max(waits) < 0.05


def test_handing_over_a_turn_never_waits_for_a_database_write(
    user_engine, canonical, session
) -> None:
    """The chat route submits while an evaluation commit holds the write lock."""
    service = make_service(user_engine, canonical)
    collector = service.collector()
    collector.record(trace_for(session, "Pikachu is Electric-type.", POKEMON))
    message_id, conv_id = saved_answer(user_engine, "Pikachu is Electric-type.")
    service._write_lock.acquire()
    try:
        t = time.perf_counter()
        queued = collector.submit(
            "Pikachu is Electric-type.", assistant_message_id=message_id, conversation_id=conv_id
        )
        elapsed = time.perf_counter() - t
    finally:
        service._write_lock.release()
    assert queued and elapsed < 0.05
    service.run_pending()
    assert rows(user_engine)[0].status == "scored"


def test_a_partial_write_rolls_back_completely(
    user_engine, canonical, session, monkeypatch
) -> None:
    real = store._aggregate

    def broken(s, row, day):
        if row.status == "scored":
            raise OperationalError("UPDATE", {}, Exception("disk I/O error"))
        return real(s, row, day)

    monkeypatch.setattr(store, "_aggregate", broken)
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    assert [(r.status, r.status_reason) for r in rows(user_engine)] == [("failed", "write_failed")]
    assert rows(user_engine, EvalClaim) == []  # the scored attempt left nothing behind
    [agg] = rows(user_engine, EvalDailyAggregate)
    assert (agg.responses, agg.not_evaluated, agg.n) == (0, 1, 0)


def test_an_unavailable_database_is_never_reported_as_recorded(
    user_engine, canonical, session, monkeypatch
) -> None:
    def down(*_a, **_k):
        raise OperationalError("BEGIN", {}, Exception("unable to open database file"))

    monkeypatch.setattr(store, "record", down)
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    assert rows(user_engine) == []
    assert not any(k.startswith("committed") for k in service.counters)
    assert service.counters["write_failed"] == 2  # the result, then its failure record
    assert service.in_flight_bytes == 0


def test_a_busy_database_is_waited_for_not_failed(
    user_engine, canonical, session, tmp_path
) -> None:
    """Another connection (as the chat route would) holds the write lock for a moment."""
    import sqlite3
    import threading

    blocker = sqlite3.connect(tmp_path / "user.db", check_same_thread=False, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")

    def release() -> None:
        time.sleep(0.3)
        blocker.execute("ROLLBACK")

    thread = threading.Thread(target=release)
    thread.start()
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    service.run_pending()
    thread.join()
    blocker.close()
    assert service.counters["write_failed"] == 0 and rows(user_engine)[0].status == "scored"


def test_answer_fragments_never_reach_storage(user_engine, canonical, session) -> None:
    service = make_service(user_engine, canonical)
    answer = (
        "Garchomp isn't in this knowledge base. Pikachu evolves into Raichu when the moon is full."
    )
    submit(service, session, user_engine, answer, POKEMON)
    service.run_pending()
    stored = every_stored_value(user_engine).lower()
    assert "garchomp" not in stored and "moon" not in stored
    claims = rows(user_engine, EvalClaim)
    assert any(c.subject == store.REDACTED for c in claims)  # the unrecognised name, replaced
    assert any(c.subject == "pikachu" for c in claims)  # reference-data names are kept


def test_deleting_all_history_leaves_nothing_but_settings(user_engine, canonical, session) -> None:
    _records(
        user_engine,
        canonical,
        session,
        3,
        EvaluatorSettings(mode="deterministic"),
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    with Session(user_engine) as s, s.begin():
        store.save_settings(s, EvaluatorSettings(mode="deterministic", detail_retention_days=14))
        store.delete_details(s)  # leaves a log entry behind
    with Session(user_engine) as s, s.begin():
        deleted = store.delete_all(s)
    assert deleted["aggregates"] == 1 and deleted["log_entries"] == 1
    for model in (EvalResult, EvalClaim, EvalDailyAggregate, EvalMaintenanceLog):
        assert rows(user_engine, model) == []
    with Session(user_engine) as s:
        assert store.load_settings(s).detail_retention_days == 14


def test_api_refuses_other_origins_and_bad_filters(user_engine) -> None:
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app

    def override():
        with Session(user_engine) as s:
            yield s

    app.dependency_overrides[get_session] = override
    try:
        client = TestClient(app)
        evil = {"Origin": "https://evil.example"}
        for path in (
            "/evaluations",
            "/evaluations/trend",
            "/evaluator/status",
            f"/evaluations/{uuid.uuid4()}",
        ):
            assert client.get(path, headers=evil).status_code == 403
        assert client.delete("/evaluator/history", headers=evil).status_code == 403
        assert client.get("/evaluations", params={"provider": "x" * 200}).status_code == 422
        assert client.get("/evaluations", params={"model": "a b<script>"}).status_code == 422
        assert client.get("/evaluations", params={"limit": 0}).status_code == 422
        assert client.get("/evaluations/not-a-uuid").status_code == 422
        assert client.delete("/evaluator/history").json()["deleted"]["details"] == 0
    finally:
        app.dependency_overrides.clear()


# --- Clearing history can't be undone by work already queued or running ------------------------


def test_a_running_evaluation_cannot_recreate_cleared_history(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    job = service._take()  # now in flight, as a worker would hold it
    with Session(user_engine) as s, s.begin():
        store.delete_all(s)  # the user clears everything mid-evaluation
    service._process(job)
    for model in (EvalResult, EvalClaim, EvalDailyAggregate, EvalMaintenanceLog):
        assert rows(user_engine, model) == []
    assert service.counters["discarded:history_cleared"] == 1 and service.in_flight_bytes == 0


def test_clearing_history_drops_queued_jobs_and_later_turns_still_record(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    for _ in range(3):
        submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    with Session(user_engine) as s, s.begin():
        store.delete_details(s)
    with Session(user_engine) as s:
        service.history_cleared(store.history_epoch(s))  # what the DELETE endpoints call
    assert len(service._queue) == 0 and service.queued_bytes == 0
    service.run_pending()
    assert rows(user_engine) == [] and service.counters["discarded:history_cleared"] == 3
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)  # after the clear
    service.run_pending()
    assert [r.status for r in rows(user_engine)] == ["scored"]


def test_a_chat_deleted_mid_evaluation_is_dropped_not_failed(
    user_engine, canonical, session
) -> None:
    service = make_service(user_engine, canonical)
    submit(service, session, user_engine, "Pikachu is Electric-type.", POKEMON)
    with Session(user_engine) as s:
        conv = s.scalars(select(Conversation)).one()
        chat_store.delete_conversation(s, conv.id)
        s.commit()
    service.run_pending()
    assert rows(user_engine) == [] and rows(user_engine, EvalDailyAggregate) == []
    assert (
        service.counters["discarded:message_deleted"] == 1 and service.counters["write_failed"] == 0
    )

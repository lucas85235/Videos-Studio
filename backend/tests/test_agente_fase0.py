"""Agente, fase 0 (ADR 0006): eventos, batida, o laço dentro do app e as rotas."""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.config import set_settings
from studio.db import session_scope
from studio.ids import new_id
from studio.models import AppSetting, Channel, Job, Project
from studio.workers.agent import events, handlers, runtime, state
from studio.workers.ops import lock

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fresh_runtime():
    """Cada teste começa com o laço zerado e termina sem thread do agente rodando."""
    runtime._rt.reset(None)
    yield
    thread = runtime._rt.thread
    if isinstance(thread, threading.Thread) and thread.is_alive():
        runtime.stop_agent()
    runtime._rt.thread = None
    runtime._rt.reset(None)


def _submit_stub(submitted: list[str] | None = None):
    def submit(kind, payload=None, project_id=None, **_kw):
        if submitted is not None:
            submitted.append(kind)
        return {"id": new_id("job"), "kind": kind}

    return submit


def _job(kind: str, status: str, finished: datetime, *, project_id: str | None = None, result=None,
         error: str | None = None) -> str:
    job_id = new_id("job")
    with session_scope() as s:
        s.add(Job(id=job_id, kind=kind, status=status, project_id=project_id, payload={}, result=result or {},
                  error=error, created_at=finished - timedelta(seconds=30), started_at=finished - timedelta(seconds=20),
                  finished_at=finished))
    return job_id


def _workers_on(settings) -> None:
    set_settings(settings.model_copy(update={"workers_enabled": True}))


# ----------------------------------------------------------------------------- eventos


def test_emit_dedupe_dispatch_and_prune(monkeypatch):
    first = events.emit("job_terminou", {"x": 1}, dedupe_key="job:1", now=NOW)
    assert first and events.emit("job_terminou", {"x": 2}, dedupe_key="job:1", now=NOW) is None
    ok = events.emit("teste_ok", now=NOW + timedelta(seconds=1))
    broken = events.emit("teste_erro", now=NOW + timedelta(seconds=2))

    def boom(_event):
        raise RuntimeError("quebrou")

    monkeypatch.setattr(handlers, "_HANDLERS", {"teste_ok": lambda _e: "feito", "teste_erro": boom})
    assert [e["id"] for e in events.pending()] == [first, ok, broken]  # do mais antigo para o mais novo
    assert handlers.dispatch() == {"tratado": 1, "ignorado": 1, "falhou": 1}
    by_id = {e["id"]: e for e in events.recent()}
    assert by_id[first]["status"] == "ignorado" and by_id[first]["note"] == handlers.NO_RULE
    assert by_id[ok]["status"] == "tratado" and by_id[ok]["note"] == "feito" and by_id[ok]["handled_at"]
    assert by_id[broken]["status"] == "falhou" and "RuntimeError: quebrou" in by_id[broken]["note"]
    assert events.pending() == []
    assert by_id[first]["label"] == "Tarefa terminou"
    assert [e["kind"] for e in events.recent(exclude=("teste_ok", "teste_erro"))] == ["job_terminou"]

    old = events.emit("relogio", now=NOW - timedelta(days=31))
    assert events.prune(NOW) == 1
    assert old not in {e["id"] for e in events.recent()}
    assert events.counts_since(NOW - timedelta(hours=1)) == {"job_terminou": 1, "teste_ok": 1, "teste_erro": 1}
    with pytest.raises(ValueError):
        events.mark(first, "talvez")


# ----------------------------------------------------------------------------- batida


def test_beat_reports_the_time_away():
    assert state.beat(NOW) is None  # a primeira batida não tem com o que comparar
    assert state.beat(NOW + timedelta(minutes=1)) is None
    assert state.beat(NOW + timedelta(minutes=31)) == 30  # 30 min sem rodar: app fechado ou computador dormindo
    assert state.beat(NOW + timedelta(minutes=36)) is None  # 5 min não conta
    st = state.get_state()
    assert st["heartbeat"] == (NOW + timedelta(minutes=36)).isoformat()
    assert state.heartbeat_age_s(NOW + timedelta(minutes=36, seconds=42), st) == 42


def test_state_drops_keys_from_older_versions():
    with session_scope() as s:  # o que a primeira versão da fase 0 gravava
        s.add(AppSetting(key=state.KEY, value={"gaps": [{"minutes": 5}], "keep_awake": True, "first_beat": "x",
                                               "heartbeat": NOW.isoformat()}))
    assert set(state.get_state()) == set(state.DEFAULTS)
    assert state.beat(NOW + timedelta(minutes=20)) == 20
    with session_scope() as s:
        stored = s.get(AppSetting, state.KEY).value
    assert set(stored) == set(state.DEFAULTS)


# ----------------------------------------------------------------------------- partes do laço


def test_scan_jobs_turns_finished_jobs_into_events_once():
    old = _job("render", "done", NOW - timedelta(hours=1))
    assert runtime.scan_jobs(NOW) == 0  # primeira olhada: só marca o ponto de partida
    cid = new_id("chn")
    pid = new_id("prj")
    with session_scope() as s:
        s.add(Channel(id=cid, name="Canal"))
        s.add(Project(id=pid, title="Farol", channel_id=cid, style_id="misterios-short"))
    late = _job("thumbs", "done", NOW - timedelta(minutes=2))  # gravada depois, mas terminou antes da olhada
    done = _job("render", "done", NOW + timedelta(seconds=10), project_id=pid)
    failed = _job("build", "failed", NOW + timedelta(seconds=20), error="sem ffmpeg")
    morning = _job("routine_morning", "done", NOW + timedelta(seconds=30), result={"lines": ["estoque: ok"]})
    assert runtime.scan_jobs(NOW + timedelta(minutes=1)) == 4
    assert runtime.scan_jobs(NOW + timedelta(minutes=2)) == 0  # nada repetido

    by_job = {e["payload"]["job_id"]: e for e in events.recent(kind="job_terminou")}
    assert set(by_job) == {late, done, failed, morning} and old not in by_job
    assert by_job[done]["channel_id"] == cid and by_job[done]["payload"]["seconds"] == 20.0
    assert by_job[failed]["payload"] == {"job_id": failed, "kind": "build", "status": "failed", "project_id": None,
                                         "error": "sem ffmpeg", "seconds": 20.0}
    manha = events.recent(kind="manha")
    assert len(manha) == 1 and manha[0]["payload"]["lines"] == ["estoque: ok"] and manha[0]["payload"]["job_id"] == morning
    assert state.get_state()["jobs_cursor"] == (NOW + timedelta(seconds=30)).isoformat()


def test_clock_one_event_per_local_hour():
    assert runtime.clock(NOW)
    assert runtime.clock(NOW + timedelta(minutes=10)) is None
    assert runtime.clock(NOW + timedelta(hours=1))
    assert len(events.recent(kind="relogio")) == 2


def test_round_beats_announces_and_runs_routines_on_cadence():
    state.beat(NOW - timedelta(hours=3))  # a última batida foi 3 h antes: o app estava fechado
    submitted: list[str] = []
    runtime._rt.reset(NOW)  # como o start_agent faz
    first = runtime.run_round(NOW, _submit_stub(submitted))
    assert first["errors"] == [] and first["rotinas"] is None  # as rotinas esperam 30 s depois de abrir
    assert first["batida"] == {"away_minutes": 180}
    up = events.recent(kind="app_subiu")
    assert len(up) == 1 and up[0]["payload"] == {"pid": os.getpid(), "away_minutes": 180}
    assert up[0]["label"] == "O app abriu"
    second = runtime.run_round(NOW + timedelta(seconds=31), _submit_stub(submitted))
    assert "backup" in second["rotinas"] and "backup" in submitted
    assert lock.read_lock()["owner"] == "app"  # a trava das rotinas renovada pelo laço
    third = runtime.run_round(NOW + timedelta(seconds=90), _submit_stub(submitted))
    assert third["rotinas"] is None  # a próxima só depois de 5 min
    fourth = runtime.run_round(NOW + timedelta(seconds=31 + runtime.ROUTINES_EVERY_S), _submit_stub(submitted))
    assert fourth["rotinas"] == []  # já rodou hoje: o tick não submete de novo
    assert len(events.recent(kind="app_subiu")) == 1
    assert state.get_state()["heartbeat"] == (NOW + timedelta(seconds=331)).isoformat()
    assert runtime.health()["rounds"] == 4
    assert all(e["status"] != "novo" for e in events.recent())  # despachados na mesma volta


def test_broken_part_does_not_stop_the_round(monkeypatch):
    def broken(_now):
        raise RuntimeError("banco ocupado")

    monkeypatch.setattr(runtime, "scan_jobs", broken)
    report = runtime.run_round(NOW, _submit_stub())
    assert report["errors"] == ["tarefas"]
    assert report["batida"] == {"away_minutes": None} and "eventos" in report and "limpeza" in report
    st = state.get_state()
    assert st["last_error"] == "tarefas: RuntimeError: banco ocupado" and st["last_error_at"] == NOW.isoformat()


def test_prune_runs_once_a_day():
    events.emit("relogio", now=NOW - timedelta(days=40))
    assert runtime._prune(NOW) == 1
    events.emit("relogio", now=NOW - timedelta(days=40))
    assert runtime._prune(NOW + timedelta(minutes=5)) is None  # já limpou hoje
    assert runtime._prune(NOW + timedelta(days=1)) == 1


# ----------------------------------------------------------------------------- thread e saúde


def test_start_and_stop_the_agent_thread(isolated_settings, monkeypatch):
    _workers_on(isolated_settings)
    monkeypatch.setattr(runtime, "FIRST_WAIT_S", 0.01)
    monkeypatch.setattr(runtime, "TICK_S", 0.05)
    monkeypatch.setattr(runtime, "ROUTINES_FIRST_S", 3600)  # as rotinas não entram neste teste
    runtime.start_agent()
    try:
        deadline = time.monotonic() + 15
        while runtime.health()["rounds"] < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        health = runtime.health()
        assert health["running"] and health["enabled"] and health["rounds"] >= 2 and not health["stale"]
        assert health["pid"] == os.getpid()
        assert lock.read_lock()["owner"] == "app"
        runtime.wake()  # acorda já: a próxima volta não espera o intervalo
    finally:
        runtime.stop_agent()
    assert not runtime.health()["running"]
    assert not lock.lock_path().exists()


def test_start_agent_does_nothing_with_workers_off():
    runtime.start_agent()
    health = runtime.health()
    assert health["enabled"] is False and health["running"] is False and health["stale"] is False


def test_health_marks_a_stuck_loop(isolated_settings):
    _workers_on(isolated_settings)

    class Alive:
        def is_alive(self) -> bool:
            return True

    runtime._rt.thread = Alive()  # type: ignore[assignment]
    runtime._rt.started_at = NOW - timedelta(minutes=30)
    runtime._rt.last_round_at = NOW - timedelta(minutes=11)
    assert runtime.health(NOW)["stale"] is True
    runtime._rt.last_round_at = NOW - timedelta(minutes=2)
    assert runtime.health(NOW)["stale"] is False
    runtime._rt.last_round_at = None  # abriu há 30 min e nunca deu uma volta
    assert runtime.health(NOW)["stale"] is True


# ----------------------------------------------------------------------------- rotas


def test_agent_routes():
    events.emit("job_terminou", {"kind": "render"}, dedupe_key="job:a")
    events.emit("relogio", {"hour": "x"}, dedupe_key="relogio:x")
    with TestClient(create_app()) as client:
        assert client.get("/api/health").json() == {"status": "ok"}  # a saúde antiga não mudou
        st = client.get("/api/agent/status").json()
        assert set(st) == {"runtime", "heartbeat", "heartbeat_age_s", "last_error", "last_error_at", "events_today",
                           "recent_events", "brain"}
        assert st["runtime"]["enabled"] is False and st["runtime"]["running"] is False
        assert st["runtime"]["pid"] == os.getpid()
        assert [e["kind"] for e in st["recent_events"]] == ["job_terminou"]  # o relógio fica de fora
        assert st["events_today"] == {"job_terminou": 1, "relogio": 1}

        assert len(client.get("/api/agent/events?limit=10").json()) == 2
        assert [e["kind"] for e in client.get("/api/agent/events?kind=relogio").json()] == ["relogio"]
        assert client.get("/api/agent/events?limit=0").status_code == 422

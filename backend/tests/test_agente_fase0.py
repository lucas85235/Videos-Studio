"""Agente sempre ligado, fase 0 (ADR 0006): eventos, batida, laço, rotas, energia, linha de comando e supervisor."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from studio import supervisor as sup
from studio.api import routes_agent
from studio.api.app import create_app
from studio.config import set_settings
from studio.db import session_scope
from studio.ids import new_id
from studio.models import Channel, Job, Project
from studio.workers.agent import events, files, handlers, install, power, runtime, state
from studio.workers.ops import lock

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def awake_calls(monkeypatch):
    """Nada de mexer na energia do Windows nos testes: o pedido de ficar acordado só é anotado."""
    calls: list[bool] = []
    monkeypatch.setattr(power, "on_ac_power", lambda: True)
    monkeypatch.setattr(power, "keep_awake", lambda on: calls.append(on) or True)
    runtime._rt.reset(None)
    yield calls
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


# ----------------------------------------------------------------------------- batida e tempo no ar


def test_beat_gaps_and_uptime():
    p1 = NOW
    assert state.beat(NOW, 100, p1) is None
    assert state.beat(NOW + timedelta(minutes=1), 100, p1) is None
    gap = state.beat(NOW + timedelta(minutes=31), 100, p1)  # o mesmo processo 30 min sem bater
    assert gap == {"start": (NOW + timedelta(minutes=1)).isoformat(), "end": (NOW + timedelta(minutes=31)).isoformat(),
                   "minutes": 30, "kind": "suspenso"}
    p2 = NOW + timedelta(hours=2, minutes=31)  # outro processo 2 h depois: o app estava fechado
    gap = state.beat(p2, 200, p2)
    assert gap["kind"] == "parado" and gap["minutes"] == 120
    p3 = p2 + timedelta(minutes=5)  # reinício rápido não conta
    assert state.beat(p3, 300, p3) is None

    up = state.uptime(p3)
    assert up["since"] == NOW.isoformat() and up["window_h"] == 2.6 and up["down_min"] == 150 and up["gaps"] == 2
    assert up["pct"] == round(100 * (1 - 150 / 156), 1)
    # parado agora há 30 min: entra na conta
    later = state.uptime(p3 + timedelta(minutes=30))
    assert later["down_min"] == 180 and later["gaps"] == 3
    assert [g["kind"] for g in state.recent_gaps()] == ["parado", "suspenso"]
    st = state.get_state()
    assert st["first_beat"] == NOW.isoformat() and st["pid"] == 300
    assert state.heartbeat_age_s(p3 + timedelta(seconds=42), st) == 42
    # janela de 7 dias: o que passou dela não pesa
    week = state.uptime(NOW + timedelta(days=30))
    assert week["since"] == (NOW + timedelta(days=23)).isoformat() and week["pct"] == 0.0


def test_uptime_without_beats():
    assert state.uptime(NOW) == {"since": None, "window_h": 0.0, "down_min": 0, "pct": None, "gaps": 0}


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


def test_round_beats_announces_and_runs_routines_on_cadence(awake_calls):
    submitted: list[str] = []
    runtime._rt.reset(NOW)  # como o start_agent faz
    first = runtime.run_round(NOW, _submit_stub(submitted))
    assert first["errors"] == [] and first["rotinas"] is None  # as rotinas esperam 30 s depois de subir
    up = events.recent(kind="app_subiu")
    assert len(up) == 1 and up[0]["payload"]["pid"] == os.getpid() and up[0]["payload"]["down_minutes"] is None
    second = runtime.run_round(NOW + timedelta(seconds=31), _submit_stub(submitted))
    assert "backup" in second["rotinas"] and "backup" in submitted
    assert lock.read_lock()["owner"] == "app"  # a trava das rotinas renovada pelo laço
    third = runtime.run_round(NOW + timedelta(seconds=90), _submit_stub(submitted))
    assert third["rotinas"] is None  # a próxima só depois de 5 min
    fourth = runtime.run_round(NOW + timedelta(seconds=31 + runtime.ROUTINES_EVERY_S), _submit_stub(submitted))
    assert fourth["rotinas"] == []  # já rodou hoje: o tick não submete de novo
    assert len(events.recent(kind="app_subiu")) == 1
    assert awake_calls == [True]  # pediu para ficar acordado uma vez só
    assert state.get_state()["heartbeat"] == (NOW + timedelta(seconds=331)).isoformat()
    assert runtime.health()["rounds"] == 4
    assert all(e["status"] != "novo" for e in events.recent())  # despachados na mesma volta


def test_broken_part_does_not_stop_the_round(monkeypatch):
    def broken(_now):
        raise RuntimeError("banco ocupado")

    monkeypatch.setattr(runtime, "scan_jobs", broken)
    report = runtime.run_round(NOW, _submit_stub())
    assert report["errors"] == ["tarefas"]
    assert report["batida"] == {"gap": None} and "eventos" in report and "limpeza" in report
    st = state.get_state()
    assert st["last_error"] == "tarefas: RuntimeError: banco ocupado" and st["last_error_at"] == NOW.isoformat()


def test_keep_awake_follows_the_setting_and_the_power(monkeypatch, awake_calls):
    runtime.run_round(NOW, _submit_stub())
    state.update_state(keep_awake=False)
    runtime.run_round(NOW + timedelta(minutes=1), _submit_stub())
    assert awake_calls == [True, False]
    state.update_state(keep_awake=True)
    monkeypatch.setattr(power, "on_ac_power", lambda: False)  # na bateria: deixa o Windows decidir
    runtime.run_round(NOW + timedelta(minutes=2), _submit_stub())
    assert awake_calls == [True, False]
    monkeypatch.setattr(power, "on_ac_power", lambda: True)
    runtime.run_round(NOW + timedelta(minutes=3), _submit_stub())
    assert awake_calls == [True, False, True]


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
        assert health["pid"] == os.getpid() and health["service"] is False
        server = files.read_json(files.SERVER_FILE)
        assert server["pid"] == os.getpid() and server["port"] == isolated_settings.port
        assert len(files.read_token() or "") >= 32
        assert lock.read_lock()["owner"] == "app"
        runtime.wake()  # acorda já: a próxima volta não espera o intervalo
    finally:
        runtime.stop_agent()
    assert not runtime.health()["running"]
    assert files.read_json(files.SERVER_FILE) is None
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
    runtime._rt.last_round_at = None  # subiu há 30 min e nunca deu uma volta
    assert runtime.health(NOW)["stale"] is True


# ----------------------------------------------------------------------------- rotas


@pytest.fixture
def quiet_os(monkeypatch):
    """O Agendador de Tarefas e o powercfg não são consultados nos testes."""
    monkeypatch.setattr(install, "tasks", lambda refresh=False: {
        "supported": True, "agent_task": False, "watch_task": False, "error": None})
    monkeypatch.setattr(power, "check", lambda keep_awake_on=True, refresh=False: {
        "supported": True, "on_ac": True, "sleep_ac_s": 0, "hibernate_ac_s": 0, "lid_ac": 1,
        "items": power.assess(0, 0, 1, keep_awake_on)})


def test_agent_routes(quiet_os, isolated_settings):
    events.emit("job_terminou", {"kind": "render"}, dedupe_key="job:a")
    events.emit("relogio", {"hour": "x"}, dedupe_key="relogio:x")
    with TestClient(create_app()) as client:
        health = client.get("/api/agent/health").json()
        assert health["ok"] and health["enabled"] is False and health["running"] is False
        assert health["pid"] == os.getpid()
        assert client.get("/api/health").json() == {"status": "ok"}  # a saúde antiga não mudou

        st = client.get("/api/agent/status").json()
        assert set(st) >= {"runtime", "heartbeat", "heartbeat_age_s", "uptime", "gaps", "events_today",
                           "recent_events", "power", "install", "keep_awake", "last_error"}
        assert [e["kind"] for e in st["recent_events"]] == ["job_terminou"]  # o relógio fica de fora
        assert st["events_today"] == {"job_terminou": 1, "relogio": 1}
        commands = st["install"]["commands"]
        data_arg = f'-DataDir "{isolated_settings.data_dir}"'  # a pasta dos testes não é a padrão: vai no comando
        assert "agente-sempre-ligado.ps1" in commands["install"] and commands["install"].endswith(data_arg)
        assert commands["stop"].endswith(f"-Parar {data_arg}") and commands["start"].endswith(f"-Ligar {data_arg}")
        assert st["install"]["paused"] is False and st["install"]["supervisor"]["running"] is False
        assert [i["state"] for i in st["power"]["items"]] == ["warn", "ok", "ok"]

        assert len(client.get("/api/agent/events?limit=10").json()) == 2
        assert [e["kind"] for e in client.get("/api/agent/events?kind=relogio").json()] == ["relogio"]
        assert client.get("/api/agent/events?limit=0").status_code == 422

        changed = client.put("/api/agent/settings", json={"keep_awake": False}).json()
        assert changed["keep_awake"] is False and state.get_state()["keep_awake"] is False
        assert client.put("/api/agent/settings", json={}).json()["keep_awake"] is False


def test_shutdown_needs_the_secret(monkeypatch, quiet_os):
    called: list[bool] = []
    monkeypatch.setattr(routes_agent, "_request_exit", lambda: called.append(True))
    with TestClient(create_app()) as client:
        assert client.post("/api/agent/shutdown").status_code == 403  # ainda sem segredo
        token = files.ensure_token()
        assert client.post("/api/agent/shutdown", headers={"X-Offscreen-Token": "errado"}).status_code == 403
        assert called == []
        assert client.post("/api/agent/shutdown", headers={"X-Offscreen-Token": token}).json() == {"ok": True}
        assert called == [True]
        assert client.get("/files/agente/.token").status_code == 403  # o segredo não sai pela rota de arquivos


# ----------------------------------------------------------------------------- energia

POWERCFG_PT = """GUID do Esquema de Energia: ab6534a3-bc02-4c44-94d1-a8535b2eb070  (SAMSUNG MODE)
  GUID de Subgrupos: 4f971e89-eebd-4455-a8de-9e59040e7347  (Botões de energia e tampa)
    GUID de Configuração de Energia: 5ca83367-6e45-459f-a27b-476b1d01c936  (Ação de fechamento da tampa)
      Índice de Configurações Possíveis: 000
      Nome Amigável de Configuração Possível: Nada a fazer
      Índice de Configurações Possíveis: 001
    Índice de Configurações de Correntes Alternadas Atuais: 0x00000001
    Índice de Configurações de Correntes Contínuas Atuais: 0x00000003
"""
POWERCFG_EN = """    Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Sleep after)
      Minimum Possible Setting: 0x00000000
      Maximum Possible Setting: 0xffffffff
      Possible Settings increment: 0x00000001
    Current AC Power Setting Index: 0x00000708
    Current DC Power Setting Index: 0x00000384
"""


def test_powercfg_parse_and_assess():
    assert power.parse_query(POWERCFG_PT) == (1, 3)
    assert power.parse_query(POWERCFG_EN) == (1800, 900)
    assert power.parse_query("sem números") == (None, None)
    items = {i["key"]: i for i in power.assess(sleep_ac=900, hibernate_ac=0, lid_ac=1, keep_awake_on=False)}
    assert items["lid"]["state"] == "warn" and "suspende" in items["lid"]["text"]
    assert items["sleep"]["state"] == "warn" and "15 min" in items["sleep"]["text"]
    assert items["hibernate"]["state"] == "ok"
    items = {i["key"]: i for i in power.assess(sleep_ac=900, hibernate_ac=None, lid_ac=0, keep_awake_on=True)}
    assert items["sleep"]["state"] == "ok" and "impede" in items["sleep"]["text"]
    assert items["hibernate"]["state"] == "unknown" and items["lid"]["state"] == "ok"
    assert "30 dias" in power.assess(None, 2_592_000, None, False)[2]["text"]


def test_install_status(monkeypatch):
    monkeypatch.setattr(install, "_cache", None)
    monkeypatch.setattr(install, "_task_exists", lambda name: name == install.TASK_AGENT)
    st = install.status(refresh=True)
    if sys.platform == "win32":
        assert st["supported"] and st["agent_task"] and not st["watch_task"]
    else:
        assert not st["supported"]
    assert set(st["commands"]) == {"install", "status", "stop", "start", "remove"}
    files.agent_dir().joinpath(files.STOP_FLAG).write_text("x", encoding="utf-8")
    assert install.status()["paused"] is True
    sup.write_json(files.agent_dir() / files.SUPERVISOR_FILE,
                   {"pid": os.getpid(), "created": sup.process_created(os.getpid()), "restarts": 3, "message": "no ar"})
    sv = install.supervisor()
    assert sv["running"] and sv["restarts"] == 3 and sv["message"] == "no ar"


# ----------------------------------------------------------------------------- linha de comando


def test_serve_background_logs_to_a_file_without_access_log(isolated_settings, monkeypatch):
    import uvicorn

    from studio import cli

    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.update(k))
    monkeypatch.setenv(files.SERVICE_ENV, "0")  # o monkeypatch apaga a variável no fim
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        cli.main(["serve", "--background", "--port", "8799"])
        assert os.environ[files.SERVICE_ENV] == "1"
    finally:
        for handler in root.handlers:
            if handler not in saved[0]:
                handler.close()
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])
    assert seen["log_config"] is None and seen["access_log"] is False and seen["port"] == 8799
    assert (isolated_settings.data_dir / "logs" / cli.BACKGROUND_LOG).exists()


# ----------------------------------------------------------------------------- supervisor e vigia


def test_backoff_grows_on_quick_crashes_and_resets_when_healthy():
    assert sup.next_backoff(1, sup.BACKOFF_MIN_S) == 10
    assert sup.next_backoff(1, 10) == 20
    assert sup.next_backoff(1, 250) == sup.BACKOFF_MAX_S
    assert sup.next_backoff(sup.HEALTHY_S + 1, 80) == sup.BACKOFF_MIN_S


def test_supervisor_config_from_env_and_dotenv(tmp_path, monkeypatch):
    monkeypatch.setenv("VS_DATA_DIR", str(tmp_path / "dados"))
    monkeypatch.setenv("VS_PORT", "8790")
    cfg = sup.config_from(None)
    assert cfg.data_dir == tmp_path / "dados" and cfg.port == 8790 and cfg.host == "127.0.0.1"
    assert sup.config_from(str(tmp_path / "outra")).data_dir == tmp_path / "outra"
    monkeypatch.delenv("VS_PORT")
    monkeypatch.setattr(sup, "_dotenv", lambda: {"VS_PORT": "9000", "VS_HOST": "0.0.0.0"})
    cfg = sup.config_from(None)
    assert cfg.port == 9000 and cfg.host == "127.0.0.1"  # 0.0.0.0 escuta em tudo; para conferir, o localhost


def test_dotenv_reader(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text('# comentário\nvs_port=8123\nexport VS_DATA_DIR="C:/dados"\nlixo\n', encoding="utf-8")
    monkeypatch.setattr(sup, "REPO_ROOT", tmp_path)
    assert sup._dotenv() == {"VS_PORT": "8123", "VS_DATA_DIR": "C:/dados"}


def test_write_json_waits_for_a_reader(tmp_path):
    target = tmp_path / "estado.json"
    sup.write_json(target, {"a": 1})
    reader = open(target, encoding="utf-8")  # noqa: SIM115 - no Windows, a troca falha com o arquivo aberto
    timer = threading.Timer(0.2, reader.close)
    timer.start()
    try:
        sup.write_json(target, {"a": 2})
    finally:
        timer.join()
        reader.close()
    assert sup.read_json(target) == {"a": 2}
    assert not list(tmp_path.glob("*.tmp"))


def test_status_text(tmp_path, monkeypatch):
    cfg = sup.Config(data_dir=tmp_path / "dados")
    cfg.ensure_dirs()
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: None)
    monkeypatch.setattr(sup, "port_open", lambda cfg: True)
    text = sup.status_text(cfg)
    assert "Supervisor: parado" in text and "versão antiga" in text
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True, "pid": 7, "service": True, "running": True,
                                                               "stale": False, "round_age_s": 12})
    sup.write_json(cfg.agent_dir / sup.SUPERVISOR_FILE, {"pid": os.getpid(), "created": sup.process_created(os.getpid()),
                                                         "started_at": "x", "restarts": 2, "message": "servidor no ar"})
    text = sup.status_text(cfg)
    assert "Supervisor: rodando" in text and "2 reinícios" in text and "segundo plano, laço ok" in text


def test_file_lock_is_single_instance(tmp_path):
    first, second = sup.FileLock(tmp_path / "x.lock"), sup.FileLock(tmp_path / "x.lock")
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


@pytest.fixture
def fast_supervisor(tmp_path, monkeypatch):
    cfg = sup.Config(data_dir=tmp_path / "dados", port=1)
    cfg.ensure_dirs()
    monkeypatch.setattr(sup, "POLL_S", 0.02)
    monkeypatch.setattr(sup, "BACKOFF_MIN_S", 0.02)
    monkeypatch.setattr(sup, "BACKOFF_MAX_S", 0.1)
    monkeypatch.setattr(sup, "WAIT_FOREIGN_S", 0.05)
    monkeypatch.setattr(sup, "port_open", lambda cfg: False)
    monkeypatch.setattr(sup, "request_shutdown", lambda cfg: False)
    return cfg


def _pause_when(cfg, ready, timeout=20.0) -> threading.Thread:
    def worker():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not ready():
            time.sleep(0.02)
        cfg.stop_flag.write_text("x", encoding="utf-8")

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread


def test_supervisor_restarts_the_server_and_stops_when_paused(fast_supervisor, monkeypatch):
    cfg = fast_supervisor
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: None)
    monkeypatch.setattr(sup, "server_command", lambda: [sys.executable, "-c", "import time; time.sleep(0.1)"])

    def restarted_twice():
        return int((sup.read_json(cfg.agent_dir / sup.SUPERVISOR_FILE) or {}).get("restarts") or 0) >= 2

    pauser = _pause_when(cfg, restarted_twice)
    assert sup.Supervisor(cfg, sync=False).run() == 0
    pauser.join()
    data = sup.read_json(cfg.agent_dir / sup.SUPERVISOR_FILE)
    assert data["restarts"] >= 2 and data["message"] == "pausado por você"
    assert data["server_pid"] is None and data["last_exit_code"] == 0 and data["pid"] == os.getpid()
    assert (cfg.logs_dir / "servidor-saida.log").exists()
    assert sup.FileLock(cfg.agent_dir / sup.SUPERVISOR_LOCK).acquire()  # a trava foi solta


def test_supervisor_stops_its_server_when_paused(fast_supervisor, monkeypatch):
    cfg = fast_supervisor
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: None)
    monkeypatch.setattr(sup, "server_command", lambda: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(sup, "STOP_WAIT_S", 0.2)  # o pedido de desligar não chega (sem servidor de verdade): derruba
    pauser = _pause_when(cfg, lambda: (sup.read_json(cfg.agent_dir / sup.SUPERVISOR_FILE) or {}).get("server_pid"))
    started = time.monotonic()
    assert sup.Supervisor(cfg, sync=False).run() == 0
    pauser.join()
    assert time.monotonic() - started < 30
    data = sup.read_json(cfg.agent_dir / sup.SUPERVISOR_FILE)
    assert data["restarts"] == 0 and data["message"] == "pausado por você" and data["last_exit_code"] not in (None, 0)


def test_supervisor_waits_for_a_server_opened_by_hand(fast_supervisor, monkeypatch):
    cfg = fast_supervisor
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True, "pid": 1, "instance": None})

    def no_spawn(cfg, instance):
        raise AssertionError("não devia subir outro servidor")

    monkeypatch.setattr(sup, "spawn_server", no_spawn)
    seen: list[str] = []
    original_note = sup.Supervisor.note

    def note(self, message):
        seen.append(message)
        original_note(self, message)

    monkeypatch.setattr(sup.Supervisor, "note", note)
    pauser = _pause_when(cfg, lambda: any("esperando" in m for m in seen))
    assert sup.Supervisor(cfg, sync=False).run() == 0
    pauser.join()
    assert any("outro servidor do Offscreen" in m for m in seen)


def test_vigia(tmp_path, monkeypatch):
    cfg = sup.Config(data_dir=tmp_path / "dados")
    cfg.ensure_dirs()
    started: list[int] = []
    killed: list[int] = []
    monkeypatch.setattr(sup, "start_supervisor", lambda cfg: started.append(1))
    monkeypatch.setattr(sup, "kill_tree", lambda pid: killed.append(pid))
    monkeypatch.setattr(sup, "RECHECK_S", 0)

    cfg.stop_flag.write_text("x", encoding="utf-8")
    assert sup.vigia(cfg) == "pausado"
    cfg.stop_flag.unlink()
    assert sup.vigia(cfg) == "supervisor" and started == [1]  # sem supervisor: sobe um

    me = {"pid": os.getpid(), "created": sup.process_created(os.getpid())}
    sup.write_json(cfg.agent_dir / sup.SUPERVISOR_FILE, me)
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True, "enabled": True, "running": True,
                                                               "stale": False})
    assert sup.vigia(cfg) == "ok"

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        sup.write_json(cfg.agent_dir / sup.SERVER_FILE, {"pid": child.pid, "created": sup.process_created(child.pid)})
        monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True, "enabled": True, "running": True,
                                                                   "stale": True})
        assert sup.vigia(cfg) == "reiniciado" and killed == [child.pid]
        monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True, "enabled": True, "running": False})
        assert sup.vigia(cfg) == "reiniciado"  # laço parado também derruba
        sup.write_json(cfg.agent_dir / sup.SERVER_FILE, {"pid": child.pid, "created": 12345})  # pid reaproveitado
        monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: None)
        assert sup.vigia(cfg) == "sem_servidor" and len(killed) == 2
    finally:
        child.kill()
        child.wait()


def test_parar_e_ligar(tmp_path, monkeypatch):
    cfg = sup.Config(data_dir=tmp_path / "dados")
    started: list[int] = []
    monkeypatch.setattr(sup, "start_supervisor", lambda cfg: started.append(1))
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: None)
    assert "já estava parado" in sup.parar(cfg) and cfg.stop_flag.exists()
    assert sup.ligar(cfg).startswith("ligado") and not cfg.stop_flag.exists() and started == [1]

    up = {"on": True}
    asked: list[int] = []
    monkeypatch.setattr(sup, "health", lambda cfg, timeout=0: {"ok": True} if up["on"] else None)

    def shutdown(cfg):
        asked.append(1)
        up["on"] = False
        return True

    monkeypatch.setattr(sup, "request_shutdown", shutdown)
    assert sup.parar(cfg) == "pausado e servidor desligado" and asked == [1]  # sem supervisor: o comando desliga

    sup.write_json(cfg.agent_dir / sup.SUPERVISOR_FILE, {"pid": os.getpid(), "created": sup.process_created(os.getpid())})
    assert sup.ligar(cfg) == "o agente já estava ligado" and started == [1]


def test_sync_dependencies(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "backend" / "uv.lock").write_text("versão 1", encoding="utf-8")
    venv = tmp_path / "venv"
    venv.mkdir()
    monkeypatch.setattr(sup, "REPO_ROOT", repo)
    monkeypatch.setattr(sup, "_venv_dir", lambda cfg: venv)
    cfg = sup.Config(data_dir=tmp_path / "dados")
    stamp = venv / ".uv-lock-sincronizado"
    import hashlib

    stamp.write_text(hashlib.sha256("versão 1".encode()).hexdigest().upper(), encoding="ascii")
    assert sup.sync_dependencies(cfg) is None  # nada mudou
    (repo / "backend" / "uv.lock").write_text("versão 2", encoding="utf-8")
    monkeypatch.setattr(sup.shutil, "which", lambda name: None)
    assert "uv não está no PATH" in sup.sync_dependencies(cfg)
    ran: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sup.shutil, "which", lambda name: "uv")
    monkeypatch.setattr(sup.subprocess, "run", fake_run)
    assert sup.sync_dependencies(cfg) == "dependências atualizadas"
    assert ran[0][:4] == ["uv", "sync", "--project", "backend"] and "--inexact" in ran[0]
    assert stamp.read_text(encoding="ascii") == hashlib.sha256("versão 2".encode()).hexdigest().upper()
    assert sup.sync_dependencies(cfg) is None and len(ran) == 1

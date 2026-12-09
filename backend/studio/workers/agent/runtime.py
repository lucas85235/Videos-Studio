"""O laço do agente (ADR 0006, fase 0): um só, ligado enquanto o servidor estiver de pé.

Substitui o laço das rotinas (ADR 0002, decisão 5): a cópia do banco e a manhã continuam sendo submetidas por
`routines.tick`, agora daqui. A cada volta (`TICK_S`):

1. batida (`state.beat`): grava a hora; uma batida atrasada fecha uma janela parada (app fechado ou PC suspenso);
   na primeira volta do processo, o evento `app_subiu` (com o tempo parado antes, se houve);
2. energia: na tomada, pede ao Windows para não suspender por inatividade (`power.keep_awake`), se ligado;
3. rotinas do dia (`routines.tick`) a cada `ROUTINES_EVERY_S`, renovando a trava das rotinas (o comando `rotinas`,
   da tarefa agendada, não roda junto com o app);
4. relógio: um evento `relogio` por hora (local);
5. tarefas terminadas desde a volta anterior viram `job_terminou`; a manhã concluída vira também `manha`;
6. despacha os eventos novos (`handlers.dispatch`);
7. uma vez por dia (local), apaga os eventos com mais de 30 dias.

Cada parte é isolada: uma quebrada fica registrada (`last_error`) e não derruba as outras nem o laço. `wake()` faz a
próxima volta acontecer já. `health()` só lê a memória (nada de banco): o vigia usa para saber se o laço travou.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.config import get_settings
from studio.db import session_scope
from studio.models import Job, Project
from studio.workers.agent import events, files, handlers, power, state

log = logging.getLogger(__name__)

TICK_S = 60.0  # uma volta por minuto
FIRST_WAIT_S = 2.0  # a primeira volta logo depois de subir: a batida aparece rápido
ROUTINES_FIRST_S = 30  # como no laço antigo: as rotinas esperam 30 s depois de o app subir
ROUTINES_EVERY_S = 300
STALE_S = 600  # sem volta há mais que isto: o laço travou (o vigia confere duas vezes antes de reiniciar)
JOB_OVERLAP = timedelta(minutes=5)  # tarefas gravadas fora de ordem entram na volta seguinte
JOB_BATCH = 500
MORNING_LINES_MAX = 40


class _Runtime:
    def __init__(self) -> None:
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.reset(None)

    def reset(self, started_at: datetime | None) -> None:
        self.started_at = started_at
        self.last_round_at: datetime | None = None
        self.rounds = 0
        self.next_routines_at: datetime | None = None
        self.announced = False
        self.awake: bool | None = None


_rt = _Runtime()


# ----------------------------------------------------------------------------- partes de uma volta


def _beat(now: datetime) -> dict[str, Any]:
    started = _rt.started_at or now
    gap = state.beat(now, os.getpid(), started)
    if not _rt.announced:
        _rt.announced = True
        events.emit(events.APP_SUBIU, {
            "pid": os.getpid(), "service": files.service_mode(),
            "down_minutes": gap["minutes"] if gap else None, "gap_kind": gap["kind"] if gap else None,
        }, dedupe_key=f"app_subiu:{os.getpid()}:{started.isoformat()}", now=now)
    elif gap:
        log.info("agente: voltou depois de %s min sem bater (%s)", gap["minutes"], gap["kind"])
    return {"gap": gap}


def _energy() -> bool:
    want = bool(state.get_state()["keep_awake"]) and power.on_ac_power() is True
    if want != _rt.awake:
        power.keep_awake(want)
        _rt.awake = want
        log.info("agente: %s", "na tomada, o Windows não suspende por inatividade" if want
                 else "sem pedido para ficar acordado")
    return want


def _routines(now: datetime, submit: Callable[..., dict[str, Any]] | None) -> Any:
    if _rt.next_routines_at is None:
        _rt.next_routines_at = (_rt.started_at or now) + timedelta(seconds=ROUTINES_FIRST_S)
    if now < _rt.next_routines_at:
        return None
    _rt.next_routines_at = now + timedelta(seconds=ROUTINES_EVERY_S)
    from studio.workers.ops import lock, routines

    other = lock.acquire("app", lock.APP_TTL)  # renova a trava; o comando `rotinas` rodando: fica para ele
    if other is not None:
        log.info("agente: rotinas puladas nesta volta, %s", lock.describe(other))
        return "pulada"
    return routines.tick(now, submit)


def clock(now: datetime) -> str | None:
    """Um evento `relogio` por hora local."""
    hour = now.astimezone().strftime("%Y-%m-%dT%H")
    return events.emit(events.RELOGIO, {"hour": hour}, dedupe_key=f"relogio:{hour}", now=now)


def scan_jobs(now: datetime) -> int:
    """Tarefas terminadas desde a última olhada viram eventos. Na primeira vez, só marca o ponto de partida."""
    st = state.get_state()
    cursor = state.parse(st["jobs_cursor"])
    if cursor is None:
        state.update_state(jobs_cursor=now.isoformat())
        return 0
    with session_scope() as s:
        rows = (s.query(Job).filter(Job.finished_at.isnot(None), Job.finished_at >= cursor - JOB_OVERLAP)
                .order_by(Job.finished_at, Job.id).limit(JOB_BATCH).all())
        found = [(r.id, r.kind, r.status, r.project_id, r.error, r.started_at, r.finished_at, r.result) for r in rows]
        project_ids = {f[3] for f in found if f[3]}
        channels: dict[str, str | None] = (
            dict(s.query(Project.id, Project.channel_id).filter(Project.id.in_(project_ids)).all())
            if project_ids else {}
        )
    emitted = 0
    newest = cursor
    for job_id, kind, status, project_id, error, started, finished, result in found:
        newest = max(newest, finished)
        seconds = round((finished - started).total_seconds(), 1) if started else None
        payload = {"job_id": job_id, "kind": kind, "status": status, "project_id": project_id,
                   "error": (error or "")[:300], "seconds": seconds}
        if events.emit(events.JOB_TERMINOU, payload, channel_id=channels.get(project_id) if project_id else None,
                       dedupe_key=f"job:{job_id}", now=now):
            emitted += 1
        if kind == "routine_morning" and status == "done":
            day = finished.astimezone().date().isoformat()
            lines = [str(line) for line in ((result or {}).get("lines") or [])][:MORNING_LINES_MAX]
            events.emit(events.MANHA, {"job_id": job_id, "day": day, "lines": lines}, dedupe_key=f"manha:{day}",
                        now=now)
    if newest > cursor:
        state.update_state(jobs_cursor=newest.isoformat())
    return emitted


def _prune(now: datetime) -> int | None:
    day = now.astimezone().date().isoformat()
    if state.get_state()["prune_day"] == day:
        return None
    removed = events.prune(now)
    state.update_state(prune_day=day)
    return removed


def run_round(now: datetime | None = None, submit: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Uma volta do laço. Devolve o que cada parte fez e a lista das que quebraram."""
    now = now or datetime.now(UTC)
    report: dict[str, Any] = {"errors": []}

    def part(name: str, fn: Callable[[], Any]) -> None:
        try:
            report[name] = fn()
        except Exception as exc:  # noqa: BLE001 - uma parte quebrada não derruba as outras
            log.exception("agente: a parte '%s' falhou", name)
            report["errors"].append(name)
            try:
                state.record_error(name, exc, now)
            except Exception:  # noqa: BLE001 - o banco pode ser o problema
                log.exception("agente: não deu para registrar o erro")

    part("batida", lambda: _beat(now))
    part("energia", _energy)
    part("rotinas", lambda: _routines(now, submit))
    part("relogio", lambda: clock(now))
    part("tarefas", lambda: scan_jobs(now))
    part("eventos", handlers.dispatch)
    part("limpeza", lambda: _prune(now))
    _rt.rounds += 1
    _rt.last_round_at = datetime.now(UTC)
    return report


# ----------------------------------------------------------------------------- thread


def _run() -> None:
    wait = FIRST_WAIT_S
    try:
        while not _rt.stop.is_set():
            _rt.wake.wait(wait)
            _rt.wake.clear()
            if _rt.stop.is_set():
                break
            wait = TICK_S
            try:
                run_round()
            except Exception:  # noqa: BLE001 - o laço não pode morrer
                log.exception("agente: falha numa volta do laço")
    finally:
        if _rt.awake:
            power.keep_awake(False)
            _rt.awake = False


def start_agent() -> None:
    """Liga o laço (no `lifespan`, depois do `recover()`). Só age com os workers ligados (os testes desligam)."""
    if not get_settings().workers_enabled:
        return
    if _rt.thread is not None and _rt.thread.is_alive():
        return
    from studio.workers.ops import lock

    lock.acquire("app", lock.APP_TTL)  # já na abertura: o comando `rotinas` não roda junto com o app
    now = datetime.now(UTC)
    _rt.reset(now)
    try:
        files.write_server_file(now)
        files.ensure_token()
    except OSError:
        log.exception("agente: não deu para gravar os arquivos do servidor")
    _rt.stop.clear()
    _rt.wake.clear()
    _rt.thread = threading.Thread(target=_run, name="agente", daemon=True)
    _rt.thread.start()


def stop_agent() -> None:
    """Para o laço (no fim do `lifespan`)."""
    _rt.stop.set()
    _rt.wake.set()
    thread = _rt.thread
    if thread is not None:
        thread.join(timeout=10)
        from studio.workers.ops import lock

        lock.release()
        try:
            files.remove_server_file()
        except OSError:
            log.exception("agente: não deu para apagar o servidor.json")
    _rt.thread = None


def wake() -> None:
    """A próxima volta acontece já (sem esperar o minuto)."""
    _rt.wake.set()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def health(now: datetime | None = None) -> dict[str, Any]:
    """Como está o laço, só pela memória do processo."""
    now = now or datetime.now(UTC)
    enabled = get_settings().workers_enabled
    running = _rt.thread is not None and _rt.thread.is_alive()
    age = (now - _rt.last_round_at).total_seconds() if _rt.last_round_at else None
    since_start = (now - _rt.started_at).total_seconds() if _rt.started_at else None
    late = age if age is not None else since_start
    return {
        "ok": True,
        "pid": os.getpid(),
        "instance": files.instance(),
        "service": files.service_mode(),
        "enabled": enabled,
        "running": running,
        "started_at": _iso(_rt.started_at),
        "last_round_at": _iso(_rt.last_round_at),
        "round_age_s": round(age, 1) if age is not None else None,
        "rounds": _rt.rounds,
        "stale": bool(enabled and running and late is not None and late > STALE_S),
        "awake": bool(_rt.awake),
    }

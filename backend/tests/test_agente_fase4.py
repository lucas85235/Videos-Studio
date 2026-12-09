"""Agente, fase 4 (ADR 0006): proposta de canal, montagem no app depois da sua aprovação, metas e critério de parada."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentGoal,
    AgentMemory,
    Channel,
    ChannelProposal,
    Idea,
    PendingTask,
    Series,
    VideoMetric,
)
from studio.workers.agent import brain, channels, chat, context, journal
from studio.workers.business import ideas

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Submit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(self, kind: str, payload: dict[str, Any] | None = None, project_id: str | None = None,
                 **_kw: Any) -> dict[str, Any]:
        self.calls.append((kind, payload or {}, project_id))
        return {"id": new_id("job"), "kind": kind, "status": "queued"}


def _channel(name: str = "Canal Teste") -> str:
    cid = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=cid, name=name, niche="curiosidades", min_stock=2, stock_format="short"))
    return cid


def _ready(niche: str = "curiosidades de animais") -> dict[str, Any]:
    submit = Submit()
    started = channels.start(niche, submit=submit, now=NOW)
    assert started["status"] == "gerando" and submit.calls[0][:2] == ("channel_proposal", {"proposal_id": started["id"]})
    return channels.generate(started["id"], now=NOW)


def _views(cid: str, youtube_id: str, views: int) -> None:
    with session_scope() as s:
        s.add(VideoMetric(youtube_id=youtube_id, day="2026-12-08", channel_id=cid, age_hours=200, views=views,
                          source="manual"))


# ----------------------------------------------------------------------------- proposta


def test_proposal_is_generated_and_waits_for_you():
    with pytest.raises(channels.ChannelError, match="apostas"):
        channels.start("apostas esportivas", submit=Submit())
    ready = _ready()
    data = ready["data"]
    assert ready["status"] == "pronta" and len(data["nomes"]) == 3 and len(data["ideias"]) == 30
    assert data["ideias"][0]["nota"] >= data["ideias"][-1]["nota"]  # as melhores primeiro
    assert data["meta"]["tipo"] == "views" and data["referencias"] == []  # sem radar, sem referência
    assert "sem coleta do radar" in ready["evidence"]["aviso"]
    styles = {st["id"]: st for st in channels._styles()}
    assert not data["estilo_id"] or styles[data["estilo_id"]]["formato"] == "short"
    action = journal.get_action(ready["action_id"])
    assert (action["kind"], action["status"], action["category"]) == ("montar_canal", "proposta", "canais")
    assert action["args"] == {"proposal_id": ready["id"], "nome": data["nomes"][0]}
    assert action["subject"].startswith("Canal novo: ")
    assert "Proposta de canal pronta" in chat.list_messages()[-1]["text"]
    again = channels.start("Curiosidades de Animais", submit=Submit())
    assert again["duplicate"] and again["id"] == ready["id"]


def test_approval_assembles_the_channel_in_the_app():
    ready = _ready()
    done = journal.approve(ready["action_id"], args={"nome": "Bichos em 1 Minuto"}, submit=Submit(), now=NOW)
    assert done["status"] == "executada", done
    result = done["result"]
    cid = result["channel_id"]
    with session_scope() as s:
        channel = s.get(Channel, cid)
        assert channel.name == "Bichos em 1 Minuto" and channel.min_stock == 3 and channel.stock_format == "short"
        assert channel.settings["posting"]["slots"][0]["time"] == "18:00"
        assert len(result["idea_ids"]) == 30
        approved = s.query(Idea).filter(Idea.channel_id == cid, Idea.status == "aprovada").all()
        assert len(approved) == channels.APPROVE_MAX and min(i.score for i in approved) >= channels.APPROVE_SCORE
        series = s.get(Series, result["series_id"])
        assert series.source == "ideas" and series.autopilot is False and series.channel_id == cid
        goal = s.get(AgentGoal, result["goal_id"])
        assert (goal.kind, goal.target, goal.floor, goal.status) == ("views", 300000, 20000, "ativa")
        assert goal.checkpoint_at.replace(tzinfo=UTC) == NOW + timedelta(days=60)
        texts = [p.text for p in s.query(PendingTask).filter(PendingTask.channel_id == cid).all()]
        assert any("no YouTube" in t for t in texts) and any(t.startswith("Banner e avatar") for t in texts)
        assert s.query(AgentMemory).filter(AgentMemory.scope == f"canal:{cid}",
                                           AgentMemory.kind == "estrategia").count() == 1
        proposal = s.get(ChannelProposal, ready["id"])
        assert (proposal.status, proposal.channel_id, proposal.chosen_name) == ("montada", cid, "Bichos em 1 Minuto")
    with pytest.raises(journal.ActionStateError):
        journal.approve(ready["action_id"], submit=Submit())
    data = context.build("livre", now=NOW)
    mine = next(c for c in data["canais"] if c["id"] == cid)
    assert mine["meta"]["alvo"] == 300000 and mine["pausado"] is False
    assert data["propostas_de_canal"][0]["status"] == "montada"


def test_rejecting_marks_the_proposal_and_open_cap():
    ready = _ready()
    journal.reject(ready["action_id"], reason="nicho saturado")
    assert channels.get_proposal(ready["id"])["status"] == "recusada"
    for niche in ("astronomia", "história antiga", "mitologia"):
        channels.start(niche, submit=Submit())
    with pytest.raises(channels.ChannelError, match="já há 3 propostas"):
        channels.start("geografia", submit=Submit())


def test_chat_can_ask_for_a_new_channel():
    msg = chat.post_user("Crie um canal novo: astronomia para leigos", channel_id=None, submit=Submit())
    submit = Submit()
    run = brain.run_cycle("chat", message_id=msg["message"]["id"], submit=submit, now=NOW)
    made = next(a for a in run["actions"] if a["kind"] == "propor_canal")
    assert made["status"] == "executada" and made["subject"] == "Nicho: astronomia para leigos"
    assert [c[0] for c in submit.calls] == ["channel_proposal"]
    assert channels.list_proposals()[0]["niche"] == "astronomia para leigos"


# ----------------------------------------------------------------------------- metas e parada


def test_goal_below_floor_at_checkpoint_asks_to_pause_and_pause_blocks_projects():
    cid = _channel("Canal Lento")
    channels.create_goal(cid, {"tipo": "views", "alvo": 1000, "piso": 500}, now=NOW - timedelta(days=61))
    _views(cid, "yt_a", 100)
    notes = channels.check_goals(NOW)
    assert notes == ["Canal Lento: proposta de pausar (proposta)"]
    assert channels.check_goals(NOW) == []  # a proposta aberta não se repete
    review = journal.list_actions(status="proposta")[0]
    assert review["kind"] == "revisar_canal" and review["args"]["decisao"] == "pausar"
    series = ideas.create({"channel_id": cid, "title": "Tema qualquer", "format": "short"})
    ideas.decide([series["id"]], "aprovada")
    journal.approve(review["id"], submit=Submit(), now=NOW)
    assert channels.paused(cid)
    assert channels.list_goals(cid)[0]["status"] == "pausada"
    blocked = journal.record("ideia_para_projeto", {"idea_id": series["id"]}, submit=Submit(), now=NOW)
    assert blocked["status"] == "bloqueada" and "canal pausado" in blocked["decision_note"]


def test_goal_met_pivot_and_continue():
    hit = _channel("Canal Bom")
    channels.create_goal(hit, {"tipo": "views", "alvo": 1000, "piso": 100}, now=NOW - timedelta(days=10))
    _views(hit, "yt_b", 2500)
    assert channels.check_goals(NOW) == ["meta batida em Canal Bom: 2500 de 1000 views"]
    assert channels.list_goals(hit)[0]["status"] == "batida"

    slow = _channel("Canal Pivô")
    channels.create_goal(slow, {"tipo": "views", "alvo": 1000, "piso": 500}, now=NOW - timedelta(days=61))
    out = channels.review(slow, "pivotar", "o nicho não pegou", "astronomia", now=NOW)
    assert out["texto"] == "Canal Pivô: pivotou para astronomia"
    goals = channels.list_goals(slow)
    assert [g["status"] for g in goals] == ["ativa", "abandonada"]
    with session_scope() as s:
        assert s.get(Channel, slow).niche == "astronomia"
    with pytest.raises(channels.ChannelError, match="nicho novo"):
        channels.review(slow, "pivotar", "sem nicho")
    channels.review(slow, "continuar", "mais um mês", now=NOW)
    goal = channels.list_goals(slow, status="ativa")[0]
    assert goal["checkpoint_at"].startswith((NOW + timedelta(days=30)).date().isoformat())


def test_definir_meta_waits_for_you():
    cid = _channel()
    out = journal.record("definir_meta", {"channel_id": cid, "tipo_meta": "inscritos", "alvo": 1000, "piso": 100},
                         submit=Submit(), now=NOW)
    assert out["status"] == "proposta" and out["category"] == "estrategia"
    done = journal.approve(out["id"], submit=Submit(), now=NOW)
    assert done["status"] == "executada" and channels.active_goal(cid)["kind"] == "inscritos"


def test_radar_evidence_without_a_radar_run():
    assert "sem coleta do radar" in channels.radar_evidence("astronomia")["aviso"]
    assert channels.suggestions() == []


# ----------------------------------------------------------------------------- rotas


@pytest.fixture
def client(monkeypatch):
    from studio.workers.jobs import get_runner

    monkeypatch.setattr(get_runner(), "submit", Submit())
    with TestClient(create_app()) as c:
        yield c


def test_agent_routes_phase4(client):
    assert client.post("/api/agent/proposals", json={"niche": "cassino online"}).status_code == 422
    r = client.post("/api/agent/proposals", json={"niche": "curiosidades do espaço", "note": "Shorts"})
    assert r.status_code == 200 and r.json()["status"] == "gerando"
    pid = r.json()["id"]
    assert client.post(f"/api/agent/proposals/{pid}/assemble", json={"name": "Espaço"}).status_code == 409
    channels.generate(pid)
    assert [p["id"] for p in client.get("/api/agent/proposals").json()] == [pid]
    assert client.get("/api/agent/proposals/suggestions").json() == []
    assert client.get(f"/api/agent/proposals/{pid}").json()["status"] == "pronta"
    assert client.get("/api/agent/proposals/cpr_nada").status_code == 404
    r = client.post(f"/api/agent/proposals/{pid}/assemble", json={"name": "Espaço em 1 Minuto"})
    assert r.status_code == 200 and r.json()["status"] == "executada", r.json()
    assert client.post(f"/api/agent/proposals/{pid}/reject", json={"reason": "x"}).status_code == 409
    goals = client.get("/api/agent/goals").json()
    assert len(goals) == 1 and goals[0]["channel_id"] == r.json()["result"]["channel_id"]

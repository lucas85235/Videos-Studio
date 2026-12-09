"""Agente, fase 1 (ADR 0006): ajustes, governador, catálogo, diário, cérebro offline, regras e rotas."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentAction,
    AgentFeedback,
    AgentMessage,
    AgentPrediction,
    AgentRun,
    Channel,
    Idea,
    Project,
)
from studio.providers import registry
from studio.workers.agent import brain, catalog, chat, events, governor, handlers, journal, rules, settings
from studio.workers.business import ideas

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Submit:
    """Fila de jobs de mentira: guarda o que foi pedido."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(self, kind: str, payload: dict[str, Any] | None = None, project_id: str | None = None,
                 **_kw: Any) -> dict[str, Any]:
        self.calls.append((kind, payload or {}, project_id))
        return {"id": new_id("job"), "kind": kind, "status": "queued"}

    def kinds(self) -> list[str]:
        return [k for k, _, _ in self.calls]


def _channel(name: str = "Canal Teste", min_stock: int = 2) -> str:
    cid = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=cid, name=name, niche="curiosidades", min_stock=min_stock, stock_format="short"))
    return cid


def _approved_idea(cid: str, title: str = "Por que o céu é azul") -> str:
    row = ideas.create({"channel_id": cid, "title": title, "format": "short", "score": 8})
    ideas.decide([row["id"]], "aprovada")
    return row["id"]


# ----------------------------------------------------------------------------- ajustes


def test_settings_defaults_floor_and_channel_override():
    assert settings.mode_for("ideias", 0) == "livre"
    assert settings.mode_for("producao", 1) == "avisar"
    assert settings.mode_for("publicacao", 2) == "aprovar"
    with pytest.raises(settings.SettingsError, match="sempre pede a sua aprovação"):
        settings.update({"autonomy": {"publicacao": "livre"}})
    with pytest.raises(settings.SettingsError, match="categoria desconhecida"):
        settings.update({"autonomy": {"nada": "livre"}})
    with pytest.raises(settings.SettingsError, match="fora do limite"):
        settings.update({"cycles_per_day": 999})
    settings.set_category_mode("producao", "aprovar")
    settings.set_category_mode("producao", "livre", channel_id="chn_x")
    assert settings.mode_for("producao", 1) == "aprovar"
    assert settings.mode_for("producao", 1, "chn_x") == "livre"
    settings.set_category_mode("producao", None)
    assert settings.mode_for("producao", 1) == "avisar"
    # O piso vale mesmo se o valor gravado à mão for mais solto.
    with session_scope() as s:
        from studio.models import AppSetting

        s.get(AppSetting, settings.KEY).value = {"autonomy": {"publicacao": "livre"}}
    assert settings.mode_for("publicacao", 2) == "aprovar"
    described = settings.describe()
    assert {c["id"] for c in described["categories"]} == set(settings.CATEGORIES)


# ----------------------------------------------------------------------------- governador


def test_governor_hard_rules_modes_and_budget():
    spec = catalog.get("criar_ideia")
    cid = _channel()
    ok = spec.parse({"channel_id": cid, "titulo": "Curiosidades do mar"})
    assert governor.decide(spec, ok, now=NOW).status == governor.EXECUTE
    bad = spec.parse({"channel_id": cid, "titulo": "Lucro garantido com isso"})
    decision = governor.decide(spec, bad, now=NOW)
    assert decision.status == governor.BLOCK and "regra dura" in decision.note
    assert governor.hard_rule({"texto": "Ganhe R$ 5000 por mês"})
    assert governor.hard_rule({"texto": "últimas vagas!"})
    assert governor.hard_rule({"texto": "Um vídeo sobre vagas de emprego"}) is None
    settings.set_category_mode("ideias", "desligado")
    assert governor.decide(spec, ok, now=NOW).status == governor.BLOCK
    settings.set_category_mode("ideias", "aprovar")
    assert governor.decide(spec, ok, now=NOW).status == governor.APPROVE
    settings.set_category_mode("ideias", None)
    # Teto de projetos novos por dia: passou, pede aprovação em vez de fazer.
    settings.update({"projects_per_day": 0})
    project_spec = catalog.get("ideia_para_projeto")
    decision = governor.decide(project_spec, project_spec.parse({"idea_id": "ide_x"}), now=NOW)
    assert decision.status == governor.APPROVE and "projetos novos" in decision.note


def test_aplicar_licao_level_depends_on_origin():
    from studio.models import Lesson

    with session_scope() as s:
        s.add(Lesson(id="lic_exp", scope="canal:chn_a", text="Títulos curtos", origin="experimento"))
        s.add(Lesson(id="lic_man", scope="global", text="Mudar o nicho", origin="manual"))
    spec = catalog.get("aplicar_licao")
    assert spec.category_level(spec.parse({"lesson_id": "lic_exp"})) == ("aprendizado", 1)
    assert spec.category_level(spec.parse({"lesson_id": "lic_man"})) == ("estrategia", 2)


# ----------------------------------------------------------------------------- catálogo e diário


def test_record_blocks_unknown_actions_and_bad_args():
    unknown = journal.record("comprar_anuncio", {"valor": 100})
    assert unknown["status"] == "bloqueada" and "desconhecida" in unknown["decision_note"]
    missing = journal.record("criar_ideia", {"titulo": "Sem canal"})
    assert missing["status"] == "bloqueada" and "channel_id" in missing["decision_note"]
    extra = journal.record("dar_nota", {"idea_id": "ide_x", "nota": 5, "senha": "123"})
    assert extra["status"] == "bloqueada"
    never = {s.name for s in catalog.all_specs()}
    assert not never & {"criar_conta", "comprar_anuncio", "pagar", "digitar_senha"}


def test_record_executes_free_actions_and_dedupes_proposals():
    cid = _channel()
    submit = Submit()
    made = journal.record("criar_ideia", {"channel_id": cid, "titulo": "Mistérios do oceano", "nota": 7},
                          reason="tendência no radar", submit=submit)
    assert made["status"] == "executada" and made["decided_by"] == "agente"
    with session_scope() as s:
        assert s.query(Idea).filter(Idea.channel_id == cid, Idea.origin == "agente").count() == 1
    again = journal.record("criar_ideia", {"channel_id": cid, "titulo": "Mistérios do oceano"}, submit=submit)
    assert again["status"] == "executada" and again["result"]["duplicada"] is True
    first = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 3}, reason="crescer")
    assert first["status"] == "proposta" and first["channel_id"] == cid
    second = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 3})
    assert second["duplicate"] is True and second["id"] == first["id"]
    assert journal.pending_count() == 1


def test_approve_with_edit_and_reject_leave_feedback():
    cid = _channel()
    proposal = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 3}, reason="crescer")
    done = journal.approve(proposal["id"], args={"posts_por_dia": 2}, reason="3 é demais")
    assert done["status"] == "executada" and done["decided_by"] == "voce"
    with session_scope() as s:
        assert s.get(Channel, cid).posts_per_day == 2
        fb = s.query(AgentFeedback).filter(AgentFeedback.action_id == proposal["id"]).one()
        assert fb.kind == "editou" and fb.before["posts_por_dia"] == 3 and fb.after["posts_por_dia"] == 2
    with pytest.raises(journal.ActionStateError):
        journal.approve(proposal["id"])
    other = journal.record("mudar_estrategia", {"channel_id": cid, "cadencia": "diária"})
    refused = journal.reject(other["id"], reason="não agora")
    assert refused["status"] == "recusada"
    with session_scope() as s:
        assert s.query(AgentFeedback).filter(AgentFeedback.kind == "recusou").count() == 1
    with pytest.raises(journal.ActionNotFound):
        journal.reject("act_nada")


def test_prediction_gets_the_target_after_execution():
    cid = _channel()
    idea_id = _approved_idea(cid)
    submit = Submit()
    out = journal.record("ideia_para_projeto", {"idea_id": idea_id}, reason="estoque baixo", submit=submit,
                         prediction={"metrica": "views", "horizonte_h": 72, "baixo": 500, "meio": 1500, "alto": 4000})
    assert out["status"] == "executada", out
    assert submit.kinds() == ["autopilot"]
    with session_scope() as s:
        pred = s.query(AgentPrediction).filter(AgentPrediction.action_id == out["id"]).one()
        assert pred.target_kind == "project" and pred.target_id == out["result"]["project_id"]
        assert s.get(Project, pred.target_id).channel_id == cid
    bad = journal.record("criar_ideia", {"channel_id": cid, "titulo": "Outra ideia"},
                         prediction={"baixo": 10, "meio": 5, "alto": 1})
    with session_scope() as s:
        assert s.query(AgentPrediction).filter(AgentPrediction.action_id == bad["id"]).count() == 0


# ----------------------------------------------------------------------------- cérebro


def test_flat_schema_is_strict_and_split_item_keeps_known_fields():
    sch = brain.schema()
    item = sch["properties"]["acoes"]["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == set(item["properties"])
    assert "idea_id" in item["properties"] and "prev_meio" in item["properties"]
    kind, args, reason, pred = brain.split_item({"tipo": "dar_nota", "motivo": "boa", "idea_id": "ide_1", "nota": 7,
                                                 "titulo": None, "channel_id": "chn_x", "prev_baixo": None})
    assert (kind, args, reason, pred) == ("dar_nota", {"idea_id": "ide_1", "nota": 7}, "boa", None)


def test_cycle_offline_fills_the_stock_and_talks():
    cid = _channel()
    idea_id = _approved_idea(cid)
    submit = Submit()
    run = brain.run_cycle("manha", submit=submit, now=NOW)
    assert run["status"] == "ok", run
    kinds = {a["kind"]: a for a in run["actions"]}
    assert kinds["ideia_para_projeto"]["status"] == "executada"
    assert kinds["ideia_para_projeto"]["args"] == {"idea_id": idea_id, "explorar": False}
    assert "autopilot" in submit.kinds()
    with session_scope() as s:
        msg = s.query(AgentMessage).filter(AgentMessage.run_id == run["id"]).one()
        assert msg.role == "agente" and "Fiz:" in msg.text
        assert s.get(AgentRun, run["id"]).llm_calls == 1


def test_chat_cycle_reads_then_answers():
    _channel()
    submit = Submit()
    posted = chat.post_user("Como estão as métricas?", submit=submit)
    assert submit.calls[0][0] == "agent_cycle" and submit.calls[0][1]["message_id"] == posted["message"]["id"]
    run = brain.run_cycle("chat", message_id=posted["message"]["id"], submit=Submit(), now=NOW)
    assert run["llm_calls"] == 2
    msgs = chat.list_messages()
    assert [m["role"] for m in msgs] == ["voce", "agente"]
    assert msgs[-1]["text"].startswith("Recebi: Como estão as métricas?")
    with session_scope() as s:
        assert s.query(AgentAction).filter(AgentAction.kind == "ler_metricas").count() == 1
    assert journal.list_actions() == [] or all(not a["read"] for a in journal.list_actions())


def test_can_think_respects_switch_budget_and_plan_limit(monkeypatch):
    assert brain.can_think("manha", NOW) == (True, "")
    settings.update({"active": False})
    assert brain.can_think("manha", NOW)[0] is False
    assert brain.can_think("chat", NOW) == (True, "")
    settings.update({"active": True, "cycles_per_day": 0})
    assert "teto" in brain.can_think("manha", NOW)[1]
    with pytest.raises(brain.CycleSkipped):
        brain.run_cycle("manha", submit=Submit(), now=NOW)
    settings.update({"cycles_per_day": 24})

    def limited(*_a, **_kw):
        raise registry.ChainFailed("llm", [registry.ChainAttempt("claude_code", "TransientError",
                                                                 "limite de uso do plano do Claude atingido")])

    monkeypatch.setattr(brain.registry, "run_chain", limited)
    now = datetime.now(UTC)
    run = brain.run_cycle("livre", submit=Submit(), now=now)
    assert run["status"] == "sem_cota"
    assert brain.can_think("manha", now + timedelta(minutes=5))[0] is False
    assert "limite de uso" in chat.list_messages()[-1]["text"]


# ----------------------------------------------------------------------------- regras


def test_morning_event_asks_for_the_day_plan(monkeypatch):
    submit = Submit()
    monkeypatch.setattr(rules, "_submit", lambda: submit)
    events.emit(events.MANHA, {"day": "2026-12-09"}, dedupe_key="manha:2026-12-09")
    assert handlers.dispatch() == {"tratado": 1, "ignorado": 0, "falhou": 0}
    assert submit.calls[0][0] == "agent_cycle" and submit.calls[0][1]["kind"] == "manha"


def test_render_of_a_long_suggests_shorts_and_asks_to_publish(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_record(kind, args, **kw):
        calls.append((kind, args))
        status = "proposta" if kind == "agendar_publicacao" else "executada"
        return {"id": new_id("act"), "kind": kind, "label": kind, "status": status, "reason": kw.get("reason", ""),
                "result": {}, "error": None, "mode": "livre"}

    long_row = {"id": "prj_long", "title": "Longo", "style_id": "x", "settings": {}, "parent_id": None}
    monkeypatch.setattr(rules, "_project", lambda pid: long_row)
    monkeypatch.setattr(rules, "_format", lambda row: "long")
    monkeypatch.setattr(rules, "_ready_to_publish", lambda pid: True)
    monkeypatch.setattr(rules.journal, "record", fake_record)
    note = rules.on_job_finished({"payload": {"kind": "render", "status": "done", "project_id": "prj_long"}})
    assert [k for k, _ in calls] == ["sugerir_shorts", "agendar_publicacao"]
    assert "agendar_publicacao: proposta" in note
    assert "esperando você" in chat.list_messages()[-1]["text"]
    calls.clear()
    short_row = {**long_row, "id": "prj_short", "parent_id": "prj_long"}
    monkeypatch.setattr(rules, "_project", lambda pid: short_row)
    rules.on_job_finished({"payload": {"kind": "render", "status": "done", "project_id": "prj_short"}})
    assert [k for k, _ in calls] == ["agendar_publicacao"]
    calls.clear()
    assert rules.on_job_finished({"payload": {"kind": "render", "status": "failed", "project_id": "x"}}) == \
        "nada a fazer"
    settings.update({"active": False})
    assert rules.on_job_finished({"payload": {"kind": "render", "status": "done", "project_id": "prj_short"}}) == \
        "agente desligado nos ajustes"
    assert calls == []


def test_suggestions_ready_cut_and_render_shorts(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_record(kind, args, **kw):
        calls.append((kind, args))
        result = {"project_id": f"prj_child{args.get('indice', '')}"} if kind == "cortar_short" else {}
        return {"id": new_id("act"), "kind": kind, "label": kind, "status": "executada", "reason": "",
                "result": result, "error": None, "mode": "avisar"}

    row = {"id": "prj_long", "title": "Longo", "style_id": "x", "parent_id": None,
           "settings": {"shorts_suggestions": {"items": [{"title": "A"}, {"title": "B"}, {"title": "C"}]}}}
    monkeypatch.setattr(rules, "_project", lambda pid: row)
    monkeypatch.setattr(rules.journal, "record", fake_record)
    monkeypatch.setattr("studio.workers.shorts.derive.children_of", lambda pid: [])
    rules.on_job_finished({"payload": {"kind": "shorts_suggest", "status": "done", "project_id": "prj_long"}})
    assert calls == [("cortar_short", {"project_id": "prj_long", "indice": 0}),
                     ("renderizar_short", {"project_id": "prj_child0"}),
                     ("cortar_short", {"project_id": "prj_long", "indice": 1}),
                     ("renderizar_short", {"project_id": "prj_child1"})]


def test_renderizar_short_only_for_cut_shorts():
    cid = _channel()
    idea_id = _approved_idea(cid)
    out = journal.record("ideia_para_projeto", {"idea_id": idea_id}, submit=Submit())
    failed = journal.record("renderizar_short", {"project_id": out["result"]["project_id"]}, submit=Submit())
    assert failed["status"] == "falhou" and "Shorts cortados" in failed["error"]


# ----------------------------------------------------------------------------- rotas


@pytest.fixture
def client(monkeypatch):
    from studio.workers.jobs import get_runner

    submit = Submit()
    monkeypatch.setattr(get_runner(), "submit", submit)
    with TestClient(create_app()) as c:
        c.submitted = submit  # type: ignore[attr-defined]
        yield c


def test_agent_routes_phase1(client):
    cid = _channel()
    r = client.post("/api/agent/messages", json={"text": "Bom dia, o que você planeja hoje?", "channel_id": cid})
    assert r.status_code == 200 and r.json()["message"]["refs"]["job_id"]
    assert client.submitted.kinds() == ["agent_cycle"]
    assert client.post("/api/agent/messages", json={"text": "oi", "channel_id": "chn_nada"}).status_code == 422
    assert [m["role"] for m in client.get("/api/agent/messages").json()] == ["voce"]
    proposal = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 4})
    listed = client.get("/api/agent/actions", params={"status": "proposta"}).json()
    assert [a["id"] for a in listed] == [proposal["id"]]
    assert client.get(f"/api/agent/actions/{proposal['id']}").json()["predictions"] == []
    r = client.post(f"/api/agent/actions/{proposal['id']}/reject", json={"reason": "não"})
    assert r.status_code == 200 and r.json()["status"] == "recusada"
    assert client.post(f"/api/agent/actions/{proposal['id']}/approve").status_code == 409
    assert client.post("/api/agent/actions/act_nada/approve").status_code == 404
    r = client.put("/api/agent/settings/mode", json={"category": "publicacao", "mode": "livre"})
    assert r.status_code == 422
    r = client.put("/api/agent/settings/mode", json={"category": "ideias", "mode": "aprovar"})
    assert r.status_code == 200
    assert next(c for c in r.json()["categories"] if c["id"] == "ideias")["mode"] == "aprovar"
    assert client.put("/api/agent/settings", json={"cycles_per_day": -1}).status_code == 422
    assert client.put("/api/agent/settings", json={"active": False}).json()["settings"]["active"] is False
    assert client.post("/api/agent/think", json={"kind": "livre"}).status_code == 409
    client.put("/api/agent/settings", json={"active": True})
    assert client.post("/api/agent/think", json={"kind": "livre"}).status_code == 200
    names = {a["name"] for a in client.get("/api/agent/catalog").json()}
    assert {"criar_ideia", "agendar_publicacao", "cortar_short", "ler_metricas"} <= names
    status = client.get("/api/agent/status").json()
    assert status["brain"]["pending_approvals"] == 0 and status["brain"]["active"] is True
    assert client.get("/api/agent/runs").json() == []
    assert client.get("/api/agent/runs/run_nada").status_code == 404

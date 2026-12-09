"""Agente, fase 2 (ADR 0006): memória, reflexão sobre as suas decisões, previsões, lições com revisão e retros."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentFeedback, AgentMemory, AgentPrediction, Channel, Lesson, Project, VideoMetric
from studio.workers.agent import brain, chat, context, journal, learning, memory, rules
from studio.workers.analytics import lessons as analytics_lessons
from studio.workers.business import ideas

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Submit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(self, kind: str, payload: dict[str, Any] | None = None, project_id: str | None = None,
                 **_kw: Any) -> dict[str, Any]:
        self.calls.append((kind, payload or {}, project_id))
        return {"id": new_id("job"), "kind": kind, "status": "queued"}


def _channel(name: str = "Canal Teste", min_stock: int = 2) -> str:
    cid = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=cid, name=name, niche="curiosidades", min_stock=min_stock, stock_format="short"))
    return cid


def _approved_idea(cid: str, title: str = "Por que o céu é azul") -> str:
    row = ideas.create({"channel_id": cid, "title": title, "format": "short", "score": 8})
    ideas.decide([row["id"]], "aprovada")
    return row["id"]


def _feedback(kind: str, action_kind: str, channel_id: str | None = None, *, before: dict[str, Any] | None = None,
              after: dict[str, Any] | None = None, reason: str = "") -> str:
    fid = new_id("fbk")
    with session_scope() as s:
        s.add(AgentFeedback(id=fid, kind=kind, category="estrategia", action_kind=action_kind, channel_id=channel_id,
                            before=before or {}, after=after or {}, reason=reason))
    return fid


def _lesson(*, origin: str = "manual", scope: str = "global", decided_days_ago: int = 61) -> str:
    lid = new_id("lic")
    with session_scope() as s:
        s.add(Lesson(id=lid, scope=scope, text="Títulos com número rendem mais", evidence="12 vídeos", origin=origin,
                     status="aplicada", decided_at=NOW - timedelta(days=decided_days_ago)))
    return lid


# ----------------------------------------------------------------------------- memória


def test_memory_dedupes_and_activates_with_three_signals():
    text = "Você costuma recusar 'Agendar no YouTube'."
    first = memory.remember("preferencia", text, origin="reflexao", feedback_ids=["fbk_1"], now=NOW)
    assert first["status"] == "candidata" and first["signals"] == 1
    again = memory.remember("preferencia", text.upper(), origin="reflexao", feedback_ids=["fbk_1", "fbk_2"], now=NOW)
    assert again["id"] == first["id"] and again["signals"] == 2 and again["status"] == "candidata"
    third = memory.remember("preferencia", text, origin="reflexao", feedback_ids=["fbk_3"], now=NOW)
    assert third["id"] == first["id"] and third["signals"] == 3 and third["status"] == "ativa"

    taught = memory.remember("preferencia", "Nunca use a palavra insano", origin="voce", now=NOW)
    fact = memory.remember("fato", "O canal ainda não tem horários de postagem", scope="canal:chn_a", now=NOW)
    assert taught["status"] == "ativa" and fact["status"] == "ativa"
    with pytest.raises(memory.AgentMemoryError):
        memory.remember("opiniao", "qualquer coisa")
    with pytest.raises(memory.AgentMemoryError):
        memory.remember("fato", "escopo ruim", scope="estilo:x")

    items, ids = memory.for_context(["chn_b"], NOW)
    assert fact["id"] not in ids and {first["id"], taught["id"]} <= set(ids)
    assert all(i["texto"] for i in items)
    with session_scope() as s:
        assert s.get(AgentMemory, taught["id"]).uses == 1
    assert [p["id"] for p in memory.preferences_for(None, origin="voce")] == [taught["id"]]

    gone = memory.set_status(taught["id"], "descartada", "mudei de ideia")
    assert gone["status"] == "descartada" and gone["reason"] == "mudei de ideia"
    assert memory.preferences_for(None, origin="voce") == []


def test_taught_preference_goes_into_the_script_prompt():
    cid = _channel()
    other = _channel("Outro")
    out = journal.record("anotar_preferencia", {"texto": "Nunca use a palavra insano"}, submit=Submit(), now=NOW)
    assert out["status"] == "executada" and out["result"]["memory_id"]
    journal.record("anotar_preferencia", {"texto": "Só no outro canal", "channel_id": other}, submit=Submit(), now=NOW)
    with session_scope() as s:
        row = s.get(AgentMemory, out["result"]["memory_id"])
        assert row.origin == "voce" and row.status == "ativa" and row.feedback_ids == [out["result"]["feedback_id"]]
    texts = [item["text"] for item in analytics_lessons.applied_lessons(cid, None, "short")]
    assert texts == ["Preferência do dono do canal: Nunca use a palavra insano"]
    assert len(analytics_lessons.applied_lessons(other, None, "short")) == 2


# ----------------------------------------------------------------------------- reflexão


def test_reflection_turns_your_decisions_into_preferences():
    cid = _channel()
    rejected = []
    for posts in (2, 3):
        prop = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": posts})
        rejected.append(journal.reject(prop["id"], reason="ainda é cedo")["id"])
    assert memory.reflect_feedback() == {"candidatas": 1, "ativas": 0, "vencidas": 0}
    prop = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 4})
    journal.reject(prop["id"], reason="")
    for _ in range(3):
        _feedback("editou", "dar_nota", before={"nota": 8}, after={"nota": 6})
    found = memory.reflect_feedback()
    assert found["ativas"] == 2
    prefs = {m["text"]: m for m in memory.list_memories(kind="preferencia")}
    refuse = prefs["Você costuma recusar 'Mudar a estratégia do canal' no canal Canal Teste."]
    assert refuse["status"] == "ativa" and refuse["signals"] == 3 and "ainda é cedo" in refuse["evidence"]
    assert prefs["Em 'Dar nota a uma ideia', você costuma trocar o campo nota para 6."]["status"] == "ativa"

    for _ in range(4):
        _feedback("aprovou", "mudar_estrategia", cid)
    assert memory.reflect_feedback()["vencidas"] == 1
    assert memory.list_memories(status="vencida")[0]["id"] == refuse["id"]


def test_guardar_memoria_and_esquecer_memoria():
    cid = _channel()
    no_proof = journal.record("guardar_memoria", {"tipo_memoria": "preferencia", "texto": "Prefere Shorts curtos"},
                              submit=Submit(), now=NOW)
    assert no_proof["status"] == "falhou" and "feedback_ids" in no_proof["error"]
    ids = [_feedback("recusou", "rodar_serie", cid) for _ in range(3)]
    pref = journal.record("guardar_memoria", {"tipo_memoria": "preferencia", "texto": "Prefere menos episódios por vez",
                                              "channel_id": cid, "feedback_ids": [*ids, "fbk_falso"]},
                          submit=Submit(), now=NOW)
    assert pref["status"] == "executada" and "valendo" in pref["result"]["texto"]
    weak = journal.record("guardar_memoria", {"tipo_memoria": "preferencia", "texto": "Gosta de temas de espaço",
                                              "feedback_ids": ids[:1]}, submit=Submit(), now=NOW)
    assert "candidata (1 de 3 sinais)" in weak["result"]["texto"]
    plan = journal.record("guardar_memoria", {"tipo_memoria": "estrategia", "texto": "Testar um tema novo por semana",
                                              "channel_id": cid}, submit=Submit(), now=NOW)
    with session_scope() as s:
        row = s.get(AgentMemory, plan["result"]["memory_id"])
        assert row.origin == "agente" and row.status == "ativa" and row.scope == f"canal:{cid}"

    forget_own = journal.record("esquecer_memoria", {"memory_id": plan["result"]["memory_id"],
                                                     "motivo": "o plano mudou"}, submit=Submit(), now=NOW)
    assert forget_own["status"] == "executada" and forget_own["category"] == "aprendizado"
    taught = memory.remember("preferencia", "Nunca use a palavra insano", origin="voce")
    forget_yours = journal.record("esquecer_memoria", {"memory_id": taught["id"], "motivo": "não serve mais"},
                                  submit=Submit(), now=NOW)
    assert forget_yours["status"] == "proposta" and forget_yours["category"] == "estrategia"


# ----------------------------------------------------------------------------- previsões


def _metric(project_id: str, day: str, age_h: float, views: int) -> None:
    with session_scope() as s:
        s.add(VideoMetric(youtube_id=f"yt_{project_id[-6:]}", day=day, project_id=project_id, age_hours=age_h,
                          views=views, source="manual"))


def test_predictions_close_when_the_metric_matures():
    from studio.workers.ops.stock import project_format

    cid = _channel()
    idea_id = _approved_idea(cid)
    out = journal.record("ideia_para_projeto", {"idea_id": idea_id}, submit=Submit(), now=NOW,
                         prediction={"metrica": "views", "baixo": 100, "meio": 500, "alto": 1000})
    pid = out["result"]["project_id"]
    with session_scope() as s:
        pred = s.query(AgentPrediction).filter(AgentPrediction.action_id == out["id"]).one()
        project = s.get(Project, pid)
        expected = 72 if project_format(pid, project.style_id, project.settings) == "short" else 168
        assert (pred.target_kind, pred.target_id, pred.horizon_h) == ("project", pid, expected)
        stale = AgentPrediction(id=new_id("prv"), action_id=None, channel_id=cid, target_kind="project",
                                target_id="prj_nada", metric="views", horizon_h=168, low=1, mid=2, high=3,
                                created_at=NOW - timedelta(days=60))
        s.add(stale)
        stale_id = stale.id

    _metric(pid, "2026-12-10", 24, 50)
    assert learning.close_predictions(NOW)["sem_dado"] == 1  # o vídeo ainda não chegou ao horizonte
    with session_scope() as s:
        assert s.query(AgentPrediction).filter(AgentPrediction.target_id == pid).one().evaluated_at is None
        assert s.get(AgentPrediction, stale_id).verdict == "sem_dado"
    _metric(pid, "2026-12-18", 200, 1500)
    assert learning.close_predictions(NOW) == {"abaixo": 0, "dentro": 0, "acima": 1, "sem_dado": 0}

    cal = learning.calibration(now=NOW)
    assert (cal["n"], cal["within"], cal["share"], cal["bias"]) == (1, 0, 0.0, 3.0)
    assert cal["by_kind"]["ideia_para_projeto"]["n"] == 1
    assert "200% acima" in learning.bias_hint(cal)
    recent = learning.recent_predictions()
    closed = next(p for p in recent if p["target_id"] == pid)
    assert closed["verdict_label"] == "Acima da faixa" and closed["title"] and closed["actual"] == 1500


def test_explore_and_feedback_stats():
    cid = _channel()
    journal.record("ideia_para_projeto", {"idea_id": _approved_idea(cid), "explorar": True}, submit=Submit())
    journal.record("ideia_para_projeto", {"idea_id": _approved_idea(cid, "Outro tema")}, submit=Submit())
    assert learning.explore_stats() == {"projetos": 2, "exploracao": 1, "share": 0.5}
    prop = journal.record("mudar_estrategia", {"channel_id": cid, "posts_por_dia": 2})
    journal.reject(prop["id"])
    stats = learning.feedback_stats()
    assert stats == [{"category": "estrategia", "channel_id": cid, "aprovou": 0, "editou": 0, "recusou": 1,
                      "total": 1, "clean_rate": 0.0}]


# ----------------------------------------------------------------------------- lições


def test_lessons_get_a_review_date_and_the_agent_reviews_them():
    from studio.api.routes_analytics import DecideBody, decide_lesson

    lid = _lesson()
    assert learning.schedule_reviews(NOW) == 1
    assert [d["id"] for d in learning.lessons_due(NOW)] == [lid]
    kept = journal.record("revisar_licao", {"lesson_id": lid, "manter": True, "motivo": "segue valendo"},
                          submit=Submit(), now=NOW)
    assert kept["status"] == "executada" and kept["level"] == 0
    with session_scope() as s:
        row = s.get(Lesson, lid)
        assert row.n_evidence == 1 and row.review_at.replace(tzinfo=UTC) == NOW + timedelta(days=60)
    assert learning.lessons_due(NOW) == []

    drop = journal.record("revisar_licao", {"lesson_id": lid, "manter": False, "motivo": "os números mudaram"},
                          submit=Submit(), now=NOW)
    assert drop["status"] == "proposta" and drop["category"] == "estrategia"  # lição sua: pede aprovação
    journal.approve(drop["id"], submit=Submit(), now=NOW)
    with session_scope() as s:
        row = s.get(Lesson, lid)
        assert row.status == "descartada" and row.review_at is None and row.reason == "Revisão: os números mudaram"

    exp = _lesson(origin="experimento", scope="canal:chn_x")
    auto = journal.record("revisar_licao", {"lesson_id": exp, "manter": False, "motivo": "o teste novo contrariou"},
                          submit=Submit(), now=NOW)
    assert auto["status"] == "executada" and auto["category"] == "aprendizado"

    fresh = new_id("lic")
    with session_scope() as s:
        s.add(Lesson(id=fresh, scope="global", text="Ganchos curtos", evidence="x", status="proposta"))
    applied = decide_lesson(fresh, DecideBody(status="aplicada"))
    review = datetime.fromisoformat(applied["review_at"])
    assert timedelta(days=59) < review.replace(tzinfo=UTC) - datetime.now(UTC) <= timedelta(days=60)
    assert decide_lesson(fresh, DecideBody(status="descartada"))["review_at"] is None


def test_propor_licao_keeps_confidence_and_evidence_count():
    out = journal.record("propor_licao", {"texto": "Shorts de 30 s retêm mais", "evidencia": "8 vídeos, +20%",
                                          "confianca": 0.7, "n_evidencias": 8}, submit=Submit(), now=NOW)
    with session_scope() as s:
        row = s.get(Lesson, out["result"]["lesson_id"])
        assert (row.confidence, row.n_evidence, row.origin) == (0.7, 8, "agente")


# ----------------------------------------------------------------------------- cérebro


def test_cycle_cites_memories_and_shows_why():
    cid = _channel()
    _approved_idea(cid)
    taught = memory.remember("preferencia", "Nunca use a palavra insano", origin="voce")
    data = context.build("manha", now=NOW)
    assert {"memoria", "placar", "exploracao"} <= set(data) and "retro" not in data
    assert data["memoria"][0]["id"] == taught["id"] and data["exploracao"]["meta"] == 0.2
    run = brain.run_cycle("manha", submit=Submit(), now=NOW)
    assert run["status"] == "ok" and run["memory_used"] == [taught["id"]]
    made = next(a for a in run["actions"] if a["kind"] == "ideia_para_projeto")
    assert made["memory_used"] == [taught["id"]]
    assert made["why"] == [{"id": taught["id"], "kind": "preferencia", "kind_label": "Preferência sua",
                            "text": "Nunca use a palavra insano", "status": "ativa"}]
    schema = brain.schema()["properties"]["acoes"]["items"]
    assert schema["properties"]["memorias"]["type"] == ["array", "null"]
    assert schema["properties"]["manter"]["type"] == ["boolean", "null"]
    kind, args, _, _ = brain.split_item({"tipo": "ideia_para_projeto", "motivo": "x", "idea_id": "ide_1",
                                         "memorias": [taught["id"]], "explorar": True})
    assert (kind, args) == ("ideia_para_projeto", {"idea_id": "ide_1", "explorar": True})
    assert brain.memories_of({"memorias": [taught["id"], "mem_inventada"]}, {taught["id"]}) == [taught["id"]]
    # Nenhum argumento pode ter o nome de um campo do item achatado (tipo, motivo é o porquê, memorias, prev_*).
    from studio.workers.agent import catalog

    for spec in catalog.all_specs():
        clash = {f for f in spec.args.model_fields if f in ("tipo", "memorias", "args") or f.startswith("prev_")}
        assert not clash, (spec.name, clash)
    _, args, reason, _ = brain.split_item({"tipo": "revisar_licao", "motivo": "os números mudaram",
                                          "lesson_id": "lic_1", "manter": False})
    assert args == {"lesson_id": "lic_1", "manter": False, "motivo": "os números mudaram"}


def test_weekly_retro_offline():
    cid = _channel()
    lid = _lesson()
    learning.schedule_reviews(NOW)
    fid = _feedback("recusou", "agendar_publicacao", cid, reason="thumb fraca")
    data = context.build("semana", now=NOW)
    retro = data["retro"]
    assert retro["periodo_dias"] == 7 and [d["id"] for d in retro["licoes_para_revisar"]] == [lid]
    assert retro["suas_decisoes"][0]["feedback_id"] == fid
    run = brain.run_cycle("semana", submit=Submit(), now=NOW)
    assert run["status"] == "ok" and run["kind_label"] == "Retro da semana"
    kinds = {a["kind"]: a for a in run["actions"]}
    assert kinds["revisar_licao"]["status"] == "executada"
    assert kinds["guardar_memoria"]["status"] == "executada"
    assert memory.list_memories(kind="estrategia")[0]["scope"] == f"canal:{cid}"
    assert chat.list_messages()[-1]["text"].startswith("Retro:")


def test_morning_picks_the_retro_and_learns(monkeypatch):
    assert rules.morning_kind(datetime(2026, 12, 7, 12, tzinfo=UTC)) == "semana"  # segunda-feira
    assert rules.morning_kind(datetime(2026, 12, 1, 12, tzinfo=UTC)) == "mes"
    assert rules.morning_kind(NOW) == "manha"  # quarta-feira
    submit = Submit()
    monkeypatch.setattr(rules, "_submit", lambda: submit)
    _lesson()
    note = rules.on_morning({"id": "evt_1", "payload": {}})
    assert submit.calls[0][0] == "agent_cycle"
    assert submit.calls[0][1]["kind"] == rules.morning_kind(datetime.now(UTC))
    assert "1 lição(ões) com data de revisão" in note
    note = rules.on_job_finished({"payload": {"kind": "metrics_collect", "status": "done"}})
    assert note == "previsões fechadas: nenhuma"


# ----------------------------------------------------------------------------- rotas


@pytest.fixture
def client(monkeypatch):
    from studio.workers.jobs import get_runner

    monkeypatch.setattr(get_runner(), "submit", Submit())
    with TestClient(create_app()) as c:
        yield c


def test_agent_routes_phase2(client):
    r = client.post("/api/agent/memory", json={"text": "Prefiro títulos curtos"})
    assert r.status_code == 200 and r.json()["origin"] == "voce" and r.json()["status"] == "ativa"
    mem_id = r.json()["id"]
    assert client.post("/api/agent/memory", json={"text": "x"}).status_code == 422
    assert [m["id"] for m in client.get("/api/agent/memory").json()] == [mem_id]
    r = client.post(f"/api/agent/memory/{mem_id}/status", json={"status": "descartada", "reason": "mudou"})
    assert r.status_code == 200 and r.json()["status"] == "descartada"
    assert client.post("/api/agent/memory/mem_nada/status", json={"status": "ativa"}).status_code == 404
    data = client.get("/api/agent/learning").json()
    assert set(data) == {"calibration", "hint", "predictions", "lessons_due", "feedback", "explore"}
    assert data["explore"]["target"] == 0.2 and data["hint"] == "nenhuma previsão fechada ainda"
    lid = _lesson()
    assert client.post("/api/agent/lessons/lic_nada/review", json={"keep": True}).status_code == 404
    r = client.post(f"/api/agent/lessons/{lid}/review", json={"keep": True, "reason": "segue"})
    assert r.status_code == 200 and r.json()["status"] == "aplicada"
    r = client.post(f"/api/agent/lessons/{lid}/review", json={"keep": False, "reason": "caiu"})
    assert r.json()["status"] == "descartada"
    assert client.post(f"/api/agent/lessons/{lid}/review", json={"keep": True}).status_code == 409
    lesson = client.get("/api/analytics/lessons").json()
    row = next(x for x in (lesson if isinstance(lesson, list) else lesson["items"]) if x["id"] == lid)
    assert {"confidence", "n_evidence", "review_at"} <= set(row)


def test_experiments_close_only_when_mature():
    from studio.api.routes_analytics import ExperimentBody, create_experiment

    cid = _channel()
    exp = create_experiment(ExperimentBody(channel_id=cid, hypothesis="Shorts de 30 s rendem mais",
                                           variable="faixa_duracao", variants=["curto", "medio"], metric="views"))
    read = journal.record("ler_experimentos", {"channel_id": cid}, submit=Submit(), now=NOW)
    assert read["status"] == "executada"
    assert read["result"]["dados"][0]["id"] == exp["id"] and read["result"]["dados"][0]["maduro"] is False
    early = journal.record("fechar_experimento", {"experiment_id": exp["id"], "resultado": "x vs y",
                                                  "aprendizado": "curto ganha"}, submit=Submit(), now=NOW)
    assert early["status"] == "falhou" and "ainda cedo" in early["error"]
    gone = journal.record("fechar_experimento", {"experiment_id": "exp_nada", "resultado": "x vs y",
                                                 "aprendizado": "curto ganha"}, submit=Submit(), now=NOW)
    assert gone["status"] == "falhou" and "não está aberto" in gone["error"]
    assert context.build("semana", now=NOW)["retro"]["experimentos_abertos"][0]["id"] == exp["id"]

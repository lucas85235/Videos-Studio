"""Agente, fase 6 (ADR 0006): mais autonomia com os seus dados e publicação automática pela regra de cada canal."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentFeedback, Channel, Project
from studio.workers.agent import autonomy, brain, catalog, chat, context, governor, journal, rules, settings
from studio.workers.agent.settings import SettingsError
from studio.workers.finalcheck import report
from studio.workers.pipeline import mock_content
from studio.workers.publish import schedule

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Submit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(self, kind: str, payload: dict[str, Any] | None = None, project_id: str | None = None,
                 **_kw: Any) -> dict[str, Any]:
        self.calls.append((kind, payload or {}, project_id))
        return {"id": new_id("job"), "kind": kind, "status": "queued"}


class Studio:
    """O que fica em volta do agendamento (vídeo final pronto, conferência, formato e envio), no lugar do pipeline."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ready: dict[str, dict[str, Any]] = {}
        self.checks: dict[str, dict[str, Any]] = {}
        self.formats: dict[str, str] = {}
        monkeypatch.setattr(schedule, "ready_for_youtube", lambda: list(self.ready.values()))
        monkeypatch.setattr(schedule, "plan_youtube_batch", self._plan)
        monkeypatch.setattr(report, "preflight", lambda pid, lang=None: self.checks.get(pid) or {"fresh": False})
        monkeypatch.setattr(autonomy, "_format_of", lambda pid: self.formats.get(pid, "short"))
        monkeypatch.setattr(autonomy, "_label_problem", lambda pid: None)

    def video(self, pid: str, cid: str, *, fmt: str = "short", fresh: bool = True,
              items: list[dict[str, Any]] | None = None, preview_only: bool = False) -> None:
        self.ready[pid] = {"project_id": pid, "title": f"Vídeo {pid[-4:]}", "lang": "pt-BR", "channel_id": cid,
                           "channel_name": "", "duration": 30, "preview_only": preview_only}
        self.formats[pid] = fmt
        self.checks[pid] = {"fresh": fresh, "items": items or []}

    def _plan(self, items: list[dict[str, str]], submit: Any) -> list[dict[str, Any]]:
        out = []
        for item in items:
            job = submit("publish_youtube", {"lang": item["lang"], "privacy": "scheduled"}, item["project_id"])
            self.ready.pop(item["project_id"], None)
            out.append({**item, "title": "Short do polvo", "publish_at": "2026-12-10T18:00:00-03:00",
                        "job_id": job["id"]})
        return out


def _channel(name: str = "Canal Polvo") -> str:
    cid = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=cid, name=name, niche="curiosidades do oceano"))
    return cid


def _project(cid: str, title: str = "Short do polvo") -> str:
    pid = new_id("prj")
    with session_scope() as s:
        s.add(Project(id=pid, title=title, channel_id=cid, style_id="x"))
    return pid


def _decisions(cid: str, n: int, *, kind: str = "agendar_publicacao", category: str = "publicacao",
               feedback: str = "aprovou", at: datetime = NOW) -> None:
    """`n` decisões suas, da mais velha para a mais nova, terminando em `at`."""
    with session_scope() as s:
        for i in range(n):
            s.add(AgentFeedback(id=new_id("fbk"), kind=feedback, category=category, action_kind=kind, channel_id=cid,
                                created_at=at - timedelta(minutes=n - i)))


def _asks() -> list[dict[str, Any]]:
    return [a for a in journal.list_actions(status="proposta") if a["kind"] == "liberar_autonomia"]


# ----------------------------------------------------------------------------- a regra de publicação


def test_publish_rule_starts_off_and_is_checked():
    cid = _channel()
    assert settings.get()["publish_rules"] == {}
    assert autonomy.rule(cid) is None and autonomy.publish_check("prj_x", None, cid) == (None, "")
    with pytest.raises(LookupError):
        autonomy.set_publish_rule("chn_nada", ligada=True)
    with pytest.raises(SettingsError):
        autonomy.set_publish_rule(cid, ligada=True, formatos=["reels"])
    with pytest.raises(SettingsError):
        autonomy.set_publish_rule(cid, ligada=True, por_dia=0)
    on = autonomy.set_publish_rule(cid, ligada=True, now=NOW)
    assert (on["ligada"], on["formatos"], on["por_dia"], on["aceitar_avisos"]) == (True, ["short"], 1, False)
    assert on["desde"].startswith("2026-12-09") and on["origem"] == "ligada por você em Ajustes"
    off = autonomy.set_publish_rule(cid, ligada=False)
    assert off["ligada"] is False and off["desde"]
    # O piso continua: publicar não vira "avisar" pelo ajuste da categoria, e o pedido de autonomia sempre espera você.
    with pytest.raises(SettingsError):
        settings.set_category_mode("publicacao", "avisar")
    with pytest.raises(SettingsError):
        settings.set_category_mode("autonomia", "livre")
    assert settings.mode_for("autonomia", 2) == "aprovar"


def test_rule_schedules_a_clean_video_by_itself(monkeypatch):
    studio = Studio(monkeypatch)
    cid = _channel()
    pid = _project(cid)
    studio.video(pid, cid)
    waiting = journal.record("agendar_publicacao", {"project_id": pid}, submit=Submit(), now=NOW)
    assert (waiting["status"], waiting["decision_note"]) == ("proposta", "espera a sua aprovação")
    journal.reject(waiting["id"], now=NOW)

    # O vídeo que você recusou agendar nunca sai sozinho: com a regra ligada, o pedido novo espera você.
    autonomy.set_publish_rule(cid, ligada=True, now=NOW)
    again = journal.record("agendar_publicacao", {"project_id": pid}, submit=Submit(), now=NOW)
    assert (again["status"], again["decision_note"]) == \
        ("proposta", "pede aprovação: você recusou agendar este vídeo em 09/12/2026")

    clean = _project(cid, "Short limpo")
    studio.video(clean, cid)
    submit = Submit()
    done = journal.record("agendar_publicacao", {"project_id": clean}, submit=submit, now=NOW)
    assert (done["status"], done["decided_by"], done["mode"]) == ("executada", "agente", "avisar")
    assert done["decision_note"] == autonomy.RULE_NOTE
    assert "agendado para 10/12/2026 às 18:00" in done["result"]["texto"]
    assert submit.calls[0][0] == "publish_youtube"
    assert autonomy.scheduled_today(cid, NOW) == 1

    # O limite por dia: o segundo do dia espera você; a rotina da manhã seguinte o reavalia, e ele sai sozinho.
    pid2 = _project(cid, "Outro Short")
    studio.video(pid2, cid)
    second = journal.record("agendar_publicacao", {"project_id": pid2}, submit=Submit(), now=NOW)
    assert second["status"] == "proposta" and "a regra deixa 1" in second["decision_note"]
    assert autonomy.retry_waiting(NOW) == []  # no mesmo dia, nada muda
    monkeypatch.setattr(journal, "_default_submit", lambda: Submit())
    note = rules._learn(NOW + timedelta(days=1))
    assert "1 agendamento(s) reavaliado(s) pela regra" in note
    assert "Pela regra de publicação do canal:" in chat.list_messages()[-1]["text"]
    assert {second["id"], done["id"]} <= {a["id"] for a in journal.list_actions(status="executada")}
    # O recusado continua esperando você, com o motivo.
    still = next(a for a in journal.list_actions(status="proposta") if a["id"] == again["id"])
    assert "você recusou agendar este vídeo" in still["decision_note"]


def test_what_does_not_pass_the_rule_waits_for_you_with_the_reason(monkeypatch):
    studio = Studio(monkeypatch)
    cid = _channel()
    autonomy.set_publish_rule(cid, ligada=True, now=NOW)
    spec = catalog.get("agendar_publicacao")

    def decide(pid: str) -> tuple[str, str]:
        d = governor.decide(spec, spec.parse({"project_id": pid}), channel_id=cid, now=NOW)
        return d.status, d.note

    cases = [
        ({"fresh": False}, "a conferência do vídeo final ainda não rodou neste vídeo"),
        ({"items": [{"code": "black", "level": "erro", "title": "Tela preta"}]}, "a conferência achou problema: Tela preta"),
        ({"items": [{"code": "novelty", "level": "aviso", "title": "Parecido com vídeo recente do canal",
                     "detail": "mesmo tema de 'Polvo 2'"}]}, "parecido com vídeo recente do canal: mesmo tema"),
        ({"items": [{"code": "loudness", "level": "aviso", "title": "Volume baixo"}]},
         "a conferência tem avisos: Volume baixo"),
        ({"fmt": "long"}, "a regra do canal não libera longos"),
        ({"preview_only": True}, "provedores só de prévia"),
    ]
    for opts, expected in cases:
        pid = _project(cid)
        studio.video(pid, cid, **opts)
        status, note = decide(pid)
        assert status == governor.APPROVE and note.startswith("pede aprovação: ") and expected in note, (opts, note)

    warned = _project(cid)
    studio.video(warned, cid, items=[{"code": "loudness", "level": "aviso", "title": "Volume baixo"}])
    autonomy.set_publish_rule(cid, aceitar_avisos=True)
    assert decide(warned) == (governor.EXECUTE, autonomy.RULE_NOTE)  # avisos aceitos na regra
    assert "sem vídeo final novo" in decide("prj_nada")[1]

    monkeypatch.setattr(autonomy, "_label_problem", lambda pid: "o estilo pede para nunca declarar o rótulo de IA")
    assert "rótulo de IA" in decide(warned)[1]
    monkeypatch.setattr(autonomy, "_label_problem", lambda pid: None)

    autonomy.pause_rule(cid, "teste")
    assert "pausada (teste)" in decide(warned)[1]
    autonomy.set_publish_rule(cid, ligada=True)
    with session_scope() as s:
        s.get(Channel, cid).settings = {"agent": {"paused": True}}
    assert "o canal está pausado" in decide(warned)[1]


def test_with_the_rule_the_agent_runs_the_check_before_scheduling(monkeypatch):
    studio = Studio(monkeypatch)
    cid = _channel()
    pid = _project(cid)
    studio.video(pid, cid, fresh=False)
    autonomy.set_publish_rule(cid, ligada=True, por_dia=2, now=NOW)
    submit = Submit()
    monkeypatch.setattr(rules, "_submit", lambda: submit)
    monkeypatch.setattr(journal, "_default_submit", lambda: submit)
    row = {"id": pid, "title": "Short do polvo", "style_id": "x", "settings": {}, "parent_id": None, "channel_id": cid}
    monkeypatch.setattr(rules, "_project", lambda project_id: row)
    monkeypatch.setattr(rules, "_format", lambda r: "short")

    note = rules.on_job_finished({"payload": {"kind": "render", "status": "done", "project_id": pid}})
    assert note == "conferir_video: executada"
    assert submit.calls[-1] == ("final_check", {"lang": "pt-BR"}, pid)

    studio.checks[pid] = {"fresh": True, "items": []}  # a conferência terminou limpa
    note = rules.on_job_finished({"payload": {"kind": "final_check", "status": "done", "project_id": pid}})
    assert note == "agendar_publicacao: executada"
    assert submit.calls[-1][0] == "publish_youtube"
    assert "agendado para 10/12/2026 às 18:00" in chat.list_messages()[-1]["text"]

    # O pedido que já esperava você (de antes da regra) é reavaliado quando a conferência termina.
    old = _project(cid, "Short antigo")
    studio.video(old, cid, fresh=False)
    autonomy.set_publish_rule(cid, ligada=False)
    waiting = journal.record("agendar_publicacao", {"project_id": old}, submit=submit, now=NOW)
    assert waiting["status"] == "proposta"
    autonomy.set_publish_rule(cid, ligada=True)
    studio.checks[old] = {"fresh": True, "items": []}
    row = {**row, "id": old, "title": "Short antigo"}
    rules.on_job_finished({"payload": {"kind": "final_check", "status": "done", "project_id": old}})
    after = journal.get_action(waiting["id"])
    assert (after["status"], after["decided_by"], after["decision_note"]) == ("executada", "agente", autonomy.RULE_NOTE)

    # Sem a regra, a conferência pronta não agenda nada (o pedido de agendar sai depois do vídeo final, como antes).
    autonomy.set_publish_rule(cid, ligada=False)
    third = _project(cid, "Mais um")
    studio.video(third, cid)
    assert rules.on_job_finished({"payload": {"kind": "final_check", "status": "done", "project_id": third}}) == \
        "nada a fazer"

    # Com a produção desligada, a conferência não roda: o pedido de agendar vai para você, com o motivo.
    autonomy.set_publish_rule(cid, ligada=True, por_dia=3)  # os 2 de hoje já foram
    settings.set_category_mode("producao", "desligado")
    fourth = _project(cid, "Quarto")
    studio.video(fourth, cid, fresh=False)
    row = {**row, "id": fourth, "title": "Quarto"}
    note = rules.on_job_finished({"payload": {"kind": "render", "status": "done", "project_id": fourth}})
    assert note == "conferir_video: bloqueada; agendar_publicacao: proposta"
    asked = next(a for a in journal.list_actions(status="proposta") if a["args"].get("project_id") == fourth)
    assert asked["decision_note"] == "pede aprovação: a conferência do vídeo final ainda não rodou neste vídeo"


def test_failed_upload_pauses_the_rule(monkeypatch):
    studio = Studio(monkeypatch)
    cid = _channel()
    pid = _project(cid)
    studio.video(pid, cid)
    autonomy.set_publish_rule(cid, ligada=True, now=NOW)
    done = journal.record("agendar_publicacao", {"project_id": pid}, submit=Submit(), now=NOW)
    assert done["status"] == "executada" and done["job_id"]

    failed = {"kind": "publish_youtube", "status": "failed", "project_id": pid, "error": "quotaExceeded"}
    assert rules.on_job_finished({"payload": {**failed, "job_id": "job_seu"}}) == "nada a fazer"  # envio seu
    note = rules.on_job_finished({"payload": {**failed, "job_id": done["job_id"]}})
    assert note.startswith("publicação automática pausada")
    paused = autonomy.rule(cid)
    assert paused["ligada"] and "quotaExceeded" in paused["pausada"]
    assert "Pausei a publicação automática de Canal Polvo" in chat.list_messages()[-1]["text"]
    assert autonomy.publish_check(pid, None, cid)[0] is False
    assert autonomy.set_publish_rule(cid, ligada=True)["pausada"] == ""


# ----------------------------------------------------------------------------- pedir mais autonomia


def test_agent_asks_to_publish_alone_after_clean_approvals():
    cid = _channel()
    _decisions(cid, autonomy.PUBLISH_STREAK - 1)
    assert autonomy.suggest(NOW) == []
    _decisions(cid, 1, at=NOW + timedelta(minutes=1))
    [note] = autonomy.suggest(NOW + timedelta(minutes=2))
    assert f"{autonomy.PUBLISH_STREAK} agendamentos seguidos de Canal Polvo" in note
    [ask] = _asks()
    assert ask["args"]["categoria"] == "publicacao" and ask["args"]["formatos"] == ["short"]
    assert ask["origin"] == "regra" and ask["subject"] == "Canal: Canal Polvo"
    assert "Quer me dar mais autonomia?" in chat.list_messages()[-1]["text"]
    assert autonomy.suggest(NOW + timedelta(minutes=3)) == []  # já pediu: não repete

    done = journal.approve(ask["id"], args={"por_dia": 2, "formatos": ["short", "long"]}, submit=Submit(), now=NOW)
    assert done["status"] == "executada" and "publicação automática ligada em Canal Polvo" in done["result"]["texto"]
    rule = autonomy.rule(cid)
    assert (rule["ligada"], rule["por_dia"], rule["formatos"]) == (True, 2, ["short", "long"])
    assert rule["origem"] == "você aprovou o pedido do agente"


def test_refusal_waits_and_an_edit_breaks_the_streak():
    cid = _channel()
    _decisions(cid, 12)
    [_note] = autonomy.suggest(NOW)
    [ask] = _asks()
    journal.reject(ask["id"], reason="ainda não", now=NOW)
    _decisions(cid, 3, at=NOW + timedelta(days=5))
    assert autonomy.suggest(NOW + timedelta(days=10)) == []  # recusou há pouco
    assert len(autonomy.suggest(NOW + timedelta(days=autonomy.COOLDOWN_DAYS + 1))) == 1

    other = _channel("Canal Outro")
    _decisions(other, 15)
    _decisions(other, 1, feedback="editou", at=NOW + timedelta(minutes=5))
    row = next(r for r in autonomy.streaks(NOW + timedelta(minutes=6))
               if r["channel_id"] == other and r["por"] == "acao")
    assert (row["seguidas"], row["aprovou"], row["editou"]) == (0, 15, 1)
    assert autonomy.suggest(NOW + timedelta(minutes=6)) == []
    assert not [a for a in _asks() if a["channel_id"] == other]


def test_category_request_only_where_you_asked_for_approval():
    cid = _channel()
    _decisions(cid, 25, kind="aprovar_ideia", category="ideias")
    assert autonomy.suggest(NOW) == []  # ideias já é "faz e avisa" por padrão: nada a pedir
    settings.set_category_mode("ideias", "aprovar", cid)
    [note] = autonomy.suggest(NOW)
    assert "25 ações seguidas de 'Ideias" in note
    [ask] = _asks()
    assert ask["args"] == {"channel_id": cid, "categoria": "ideias", "modo": "avisar", "formatos": ["short"],
                           "por_dia": 1, "aceitar_avisos": False}
    assert journal.approve(ask["id"], submit=Submit(), now=NOW)["status"] == "executada"
    assert settings.mode_for("ideias", 1, cid) == "avisar"

    # Comentários, dinheiro e o resto com piso nunca: nem pelo pedido da manhã, nem pelo cérebro.
    _decisions(cid, 30, kind="responder_comentario", category="comentarios", at=NOW + timedelta(hours=1))
    assert autonomy.suggest(NOW + timedelta(hours=2)) == []
    blocked = journal.record("liberar_autonomia", {"channel_id": cid, "categoria": "comentarios"}, now=NOW)
    assert blocked["status"] == "bloqueada" and "sempre pede a sua aprovação" in blocked["decision_note"]

    # Com a categoria "Pedir mais autonomia" desligada, ele não pede.
    third = _channel("Canal Três")
    _decisions(third, 11)
    settings.set_category_mode("autonomia", "desligado")
    assert autonomy.suggest(NOW) == []


# ----------------------------------------------------------------------------- cérebro, tela e rotas


def test_context_offline_brain_and_routes(monkeypatch):
    studio = Studio(monkeypatch)
    cid = _channel()
    pid = _project(cid)
    studio.video(pid, cid, fresh=False)
    autonomy.set_publish_rule(cid, ligada=True, now=NOW)
    mine = next(c for c in context.build("livre", now=NOW)["canais"] if c["id"] == cid)
    assert mine["publicacao_automatica"] == {"ligada": True, "formatos": ["short"], "por_dia": 1, "hoje": 0,
                                             "aceitar_avisos": False, "pausada": None}
    assert mine["prontos_para_agendar"][0]["conferido"] is False
    out = mock_content.mock_agent_cycle({"canais": [mine]})
    assert [a["tipo"] for a in out["acoes"]] == ["conferir_video"]
    assert {"conferir_video", "liberar_autonomia"} <= {s.name for s in catalog.all_specs()}
    assert {"formatos", "por_dia", "aceitar_avisos", "categoria", "modo"} <= set(brain.flat_fields())

    client = TestClient(create_app())
    data = client.get("/api/agent/autonomy").json()
    row = next(c for c in data["canais"] if c["channel_id"] == cid)
    assert row["regra"]["ligada"] is True and row["hoje"] == 0
    assert data["limiares"]["agendar"] == autonomy.PUBLISH_STREAK and data["formatos"]["long"] == "Longos"
    r = client.put(f"/api/agent/autonomy/publish/{cid}", json={"formatos": ["short", "long"], "por_dia": 3,
                                                               "aceitar_avisos": True})
    assert r.status_code == 200
    row = next(c for c in r.json()["canais"] if c["channel_id"] == cid)
    assert (row["regra"]["formatos"], row["regra"]["por_dia"], row["regra"]["aceitar_avisos"]) == \
        (["short", "long"], 3, True)
    assert client.put(f"/api/agent/autonomy/publish/{cid}", json={"por_dia": 99}).status_code == 422
    assert client.put("/api/agent/autonomy/publish/chn_nada", json={"ligada": True}).status_code == 404
    assert "autonomia" in {c["id"] for c in client.get("/api/agent/settings").json()["categories"]}

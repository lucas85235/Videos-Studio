"""Agente, fase 5 (ADR 0006): info produtos, da demanda à venda, com a sua aprovação no que é dinheiro."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentMemory,
    Channel,
    Idea,
    PendingTask,
    ProductSale,
    Project,
    Publication,
    VideoMetric,
    YouTubeComment,
)
from studio.workers.agent import brain, chat, context, journal, products
from studio.workers.business import monetization

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


class Submit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(self, kind: str, payload: dict[str, Any] | None = None, project_id: str | None = None,
                 **_kw: Any) -> dict[str, Any]:
        self.calls.append((kind, payload or {}, project_id))
        return {"id": new_id("job"), "kind": kind, "status": "queued"}


def _channel(name: str = "Canal Grana") -> str:
    cid = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=cid, name=name, niche="finanças pessoais"))
    return cid


def _questions(cid: str, texts: list[str]) -> None:
    with session_scope() as s:
        for n, text in enumerate(texts):
            s.add(YouTubeComment(id=f"cmt_{cid}_{n}", channel_id=cid, video_id="yt_v1", video_title="Planilha de gastos",
                                 text=text, like_count=n, is_question=True, published_at=NOW - timedelta(days=3)))


def _hypothesis(cid: str) -> dict[str, Any]:
    submit = Submit()
    started = products.start(cid, theme="planilha de orçamento", submit=submit, now=NOW)
    assert started["status"] == "gerando"
    assert submit.calls[0][:2] == ("product_proposal", {"product_id": started["id"]})
    return products.generate(started["id"], now=NOW)


def _validated(cid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    hyp = _hypothesis(cid)
    done = journal.approve(hyp["waiting"]["id"], submit=Submit(), now=NOW)
    assert done["status"] == "executada", done
    return hyp, done["result"]


# ----------------------------------------------------------------------------- demanda e hipótese


def test_demand_signals_group_repeated_questions():
    cid = _channel()
    _questions(cid, ["Como montar uma planilha de orçamento?", "Tem modelo de planilha pra baixar?",
                     "A planilha serve pra casal?", "Qual banco usar?"])
    sig = products.signals(cid, now=NOW)
    assert sig["perguntas_lidas"] == 4
    assert (sig["perguntas"][0]["tema"], sig["perguntas"][0]["vezes"]) == ("planilha", 3)
    mine = next(c for c in context.build("livre", now=NOW)["canais"] if c["id"] == cid)
    assert mine["demanda"][0]["tema"] == "planilha"


def test_hypothesis_waits_for_your_price():
    cid = _channel()
    hyp = _hypothesis(cid)
    assert (hyp["status"], hyp["format"], hyp["price_brl"]) == ("hipotese", "guia", 47.0)
    assert hyp["waiting"]["kind"] == "validar_produto"
    assert hyp["waiting"]["args"] == {"product_id": hyp["id"], "preco_brl": 47.0}
    action = journal.get_action(hyp["waiting"]["id"])
    assert (action["status"], action["category"]) == ("proposta", "produtos")
    assert action["subject"] == f"Produto: {hyp['name']}"
    assert "Hipótese de produto pronta" in chat.list_messages()[-1]["text"]
    again = products.start(cid, theme="Planilha de Orçamento", submit=Submit())
    assert again["duplicate"] and again["id"] == hyp["id"]
    products.start(cid, theme="outro tema", submit=Submit())
    with pytest.raises(products.ProductError, match="já tem 2 produtos"):
        products.start(cid, theme="terceiro tema", submit=Submit())
    rows = {p["id"]: p for p in context.build("livre", now=NOW)["produtos"]}
    assert rows[hyp["id"]]["esperando_voce"] is True and rows[again["id"]]["status"] == "hipotese"


def test_rejecting_the_hypothesis_discards_it():
    cid = _channel()
    hyp = _hypothesis(cid)
    journal.reject(hyp["waiting"]["id"], reason="caro demais")
    product = products.get_product(hyp["id"])
    assert product["status"] == "descartado" and "caro demais" in product["reason"]
    with session_scope() as s:
        assert s.query(AgentMemory).filter(AgentMemory.scope == f"canal:{cid}",
                                           AgentMemory.text.like("%descartado%")).count() == 1


# ----------------------------------------------------------------------------- validação


def test_validation_opens_with_a_video_and_closes_when_the_goal_is_met():
    cid = _channel()
    hyp = _hypothesis(cid)
    done = journal.approve(hyp["waiting"]["id"], args={"preco_brl": 57}, submit=Submit(), now=NOW)
    assert done["status"] == "executada", done
    detail = products.get_product(hyp["id"])
    assert (detail["status"], detail["price_brl"]) == ("validando", 57)
    launch = detail["launches"][0]
    assert (launch["kind"], launch["goal"], launch["status"]) == ("validacao", 50, "ativo")
    with session_scope() as s:
        idea = s.get(Idea, done["result"]["idea_id"])
        assert idea.status == "aprovada" and idea.channel_id == cid
        texts = [p.text for p in s.query(PendingTask).filter(PendingTask.channel_id == cid).all()]
        assert any(t.startswith("Lista de espera") and "LGPD" in t for t in texts)
    products.record_launch(launch["id"], signups=20, now=NOW)
    assert products.get_launch(launch["id"])["status"] == "ativo"
    assert products.record_launch(launch["id"], signups=55, clicks=300, now=NOW)["status"] == "passou"
    assert products.get_product(hyp["id"])["waiting"]["kind"] == "produzir_produto"


def test_validation_without_numbers_asks_then_proposes_discarding():
    cid = _channel()
    hyp, _ = _validated(cid)
    later = NOW + timedelta(days=15)
    assert products.check_validations(later) == [f"{hyp['name']}: pedi os números da validação"]
    assert "não tenho os números" in chat.list_messages()[-1]["text"]
    assert products.check_validations(later + timedelta(days=1)) == []  # ainda no prazo extra
    notes = products.check_validations(later + timedelta(days=4))
    assert notes == [f"{hyp['name']}: validação não passou (0 de 50 inscritos)"]
    waiting = products.get_product(hyp["id"])["waiting"]
    assert waiting["kind"] == "descartar_produto" and "sem os números" in waiting["args"]["motivo"]
    done = journal.approve(waiting["id"], submit=Submit(), now=later)
    assert done["status"] == "executada" and products.get_product(hyp["id"])["status"] == "descartado"


# ----------------------------------------------------------------------------- produção e lançamento


def test_production_page_approval_and_launch():
    cid = _channel()
    hyp, _ = _validated(cid)
    submit = Submit()
    proposed = journal.record("produzir_produto", {"product_id": hyp["id"]}, submit=submit, now=NOW)
    assert proposed["status"] == "proposta"
    assert journal.approve(proposed["id"], submit=submit, now=NOW)["status"] == "executada"
    assert submit.calls[-1][:2] == ("product_assets", {"product_id": hyp["id"]})
    detail = products.generate_assets(hyp["id"], now=NOW)
    assert sorted(a["kind"] for a in detail["assets"]) == ["conteudo", "divulgacao", "email", "email", "email", "pagina"]
    page = next(a for a in detail["assets"] if a["kind"] == "pagina")
    html = products.page_html(page["id"], preview=True)
    assert "Garantia de 7 dias" in html and "R$ 47,00" in html and "<script" not in html and "Prévia" in html
    products.edit_asset(page["id"], data={"titulo": "<script>alert(1)</script> Guia"})
    html = products.page_html(page["id"])
    assert "&lt;script&gt;" in html and "<script>" not in html and "Prévia" not in html
    with pytest.raises(products.ProductError, match="Produzindo"):
        products.launch(hyp["id"])
    for a in detail["assets"]:
        if a["kind"] in ("pagina", "email"):
            products.decide_asset(a["id"], True, now=NOW)
    assert products.get_product(hyp["id"])["status"] == "pronto"
    with session_scope() as s:
        assert any(p.text.startswith("Cadastre") for p in s.query(PendingTask).filter(PendingTask.channel_id == cid))
    with pytest.raises(products.ProductError, match="https"):
        products.set_platform(hyp["id"], checkout_url="http://pay.exemplo.com/guia")
    first = journal.record("lancar_produto", {"product_id": hyp["id"]}, submit=Submit(), now=NOW)
    failed = journal.approve(first["id"], submit=Submit(), now=NOW)
    assert failed["status"] == "falhou" and "checkout" in failed["error"]
    waiting = products.set_platform(hyp["id"], platform="Kiwify", checkout_url="https://pay.exemplo.com/guia")["waiting"]
    assert waiting["kind"] == "lancar_produto"  # com o link colado, o lançamento vai para a fila sozinho
    assert products.set_platform(hyp["id"], platform="Kiwify")["waiting"]["id"] == waiting["id"]  # uma vez só
    assert journal.approve(waiting["id"], submit=Submit(), now=NOW)["status"] == "executada"
    detail = products.get_product(hyp["id"])
    assert detail["status"] == "a_venda"
    email = next(a for a in detail["assets"] if a["kind"] == "email" and a["order"] == 1)
    assert products.LINK in email["body"] and "https://pay.exemplo.com/guia" in email["filled"]
    front = monetization.channel_config(cid)["fronts"][0]
    assert (front["id"], front["status"]) == (hyp["id"], "ativa")


def test_sales_texts_with_invented_urgency_are_blocked(monkeypatch):
    from studio.workers.pipeline import mock_content

    assert products.sales_rule({"t": "Não garantimos que você vai ganhar dinheiro."}) is None
    assert products.sales_rule({"t": "Mais de 10 mil alunos já compraram"}) == "número de alunos ou vendas sem prova"
    assert products.sales_rule({"t": "Ganhe R$ 5000 por mês"}) == "promessa de ganho em dinheiro"
    cid = _channel()
    hyp, _ = _validated(cid)
    products.produce(hyp["id"], submit=Submit(), now=NOW)
    original = mock_content.mock_product_assets

    def urgent(ctx: dict[str, Any]) -> dict[str, Any]:
        out = original(ctx)
        out["emails"][1]["texto"] = "Últimas horas para entrar!"
        return out

    monkeypatch.setattr(mock_content, "mock_product_assets", urgent)
    out = products.generate_assets(hyp["id"], now=NOW)
    assert "urgência inventada" in out["error"] and out["status"] == "produzindo"
    assert products.get_product(hyp["id"])["assets"] == []


# ----------------------------------------------------------------------------- vendas


def test_sales_import_keeps_no_buyer_data_and_measures_conversion():
    cid = _channel()
    hyp, _ = _validated(cid)
    pid = new_id("prj")
    with session_scope() as s:
        s.add(Project(id=pid, title="Planilha em 5 minutos", channel_id=cid, style_id="x"))
        s.flush()
        s.add(Publication(id=new_id("pub"), project_id=pid, platform="youtube", language="pt-BR", driver="youtube",
                          status="published", external_id="yt_abc"))
        s.add(VideoMetric(youtube_id="yt_abc", day="2026-12-08", channel_id=cid, project_id=pid, views=1000,
                          source="manual"))
    products.set_platform(hyp["id"], checkout_url="https://pay.exemplo.com/guia?ref=1")
    text = ("Transação;Data de aprovação;Valor da venda;Status;Nome do comprador;Email do comprador;src\n"
            "HP001;05/12/2026 10:30;R$ 47,00;Aprovada;Maria Silva;maria@exemplo.com;yt_abc\n"
            "HP002;06/12/2026;47,00;Reembolsada;João;joao@exemplo.com;yt_abc\n"
            "HP003;07/12/2026;1.047,50;Completo;Ana;ana@exemplo.com;\n"
            ";;;;;;\n")
    out = products.import_sales(hyp["id"], text, platform="Hotmart", now=NOW)
    assert (out["novas"], out["atualizadas"], out["ignoradas"]) == (3, 0, 1)
    stats = out["stats"]
    assert (stats["vendas"], stats["receita"], stats["reembolsos"], stats["reembolso_pct"]) == (2, 1094.5, 1, 33.3)
    by = {x["source"]: x for x in stats["por_origem"]}
    assert by["yt_abc"]["video"] == "Planilha em 5 minutos" and by["yt_abc"]["conversao_pct"] == 0.1
    again = products.import_sales(hyp["id"], "Transação;Status\nHP001;Reembolsada\nHP003;Completo\n", now=NOW)
    assert (again["novas"], again["atualizadas"], again["ignoradas"]) == (0, 1, 1)
    assert again["stats"]["vendas"] == 1
    with session_scope() as s:
        for sale in s.query(ProductSale).all():
            values = " ".join(str(getattr(sale, c.name)) for c in ProductSale.__table__.columns)
            assert "@" not in values and "Maria" not in values
            assert sale.platform == "Hotmart"
        sold = s.query(ProductSale).filter(ProductSale.external_id == "HP001").one()
        assert sold.sold_at.replace(tzinfo=UTC) == datetime(2026, 12, 5, 13, 30, tzinfo=UTC)  # 10:30 em Brasília
    links = products.get_product(hyp["id"])["links"]
    assert links == [{"youtube_id": "yt_abc", "title": "Planilha em 5 minutos",
                      "url": "https://pay.exemplo.com/guia?ref=1&src=yt_abc"}]
    with pytest.raises(products.ProductError, match="id da transação"):
        products.import_sales(hyp["id"], "Nome;Email\nA;a@b.c\n")


def test_chat_can_ask_for_a_product():
    _channel()
    msg = chat.post_user("Quero um produto: planilha de gastos", channel_id=None, submit=Submit())
    submit = Submit()
    run = brain.run_cycle("chat", message_id=msg["message"]["id"], submit=submit, now=NOW)
    made = next(a for a in run["actions"] if a["kind"] == "propor_produto")
    assert made["status"] == "executada" and made["result"]["product_id"]
    assert "product_proposal" in [c[0] for c in submit.calls]
    assert not any(a["kind"] == "propor_canal" for a in run["actions"])


# ----------------------------------------------------------------------------- rotas


@pytest.fixture
def client(monkeypatch):
    from studio.workers.jobs import get_runner

    monkeypatch.setattr(get_runner(), "submit", Submit())
    with TestClient(create_app()) as c:
        yield c


def test_agent_routes_phase5(client):
    cid = _channel()
    assert client.post("/api/agent/products", json={"channel_id": "chn_nada"}).status_code == 422
    r = client.post("/api/agent/products", json={"channel_id": cid, "theme": "orçamento"})
    assert r.status_code == 200 and r.json()["status"] == "gerando"
    pid = r.json()["id"]
    products.generate(pid)
    assert [p["id"] for p in client.get("/api/agent/products").json()] == [pid]
    assert client.get("/api/agent/products/prd_nada").status_code == 404
    assert "perguntas" in client.get(f"/api/agent/products/signals?channel_id={cid}").json()
    assert client.post(f"/api/agent/products/{pid}/platform", json={"checkout_url": "ftp://x"}).status_code == 422
    r = client.post(f"/api/agent/products/{pid}/platform", json={"platform": "Hotmart",
                                                                  "checkout_url": "https://pay.exemplo.com/x"})
    assert r.json()["platform"] == "Hotmart"
    waiting = client.get(f"/api/agent/products/{pid}").json()["waiting"]
    assert client.post(f"/api/agent/actions/{waiting['id']}/approve", json={}).json()["status"] == "executada"
    launch = client.get(f"/api/agent/products/{pid}").json()["launches"][0]
    assert client.post("/api/agent/products/launches/pla_nada/result", json={"signups": 1}).status_code == 404
    r = client.post(f"/api/agent/products/launches/{launch['id']}/result", json={"signups": 60})
    assert r.json()["status"] == "passou"
    waiting = client.get(f"/api/agent/products/{pid}").json()["waiting"]
    assert client.post(f"/api/agent/actions/{waiting['id']}/approve", json={}).json()["status"] == "executada"
    products.generate_assets(pid)
    detail = client.get(f"/api/agent/products/{pid}").json()
    page = next(a for a in detail["assets"] if a["kind"] == "pagina")
    r = client.get(f"/api/agent/products/assets/{page['id']}/page.html")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    r = client.get(f"/api/agent/products/assets/{page['id']}/page.html?download=1")
    assert "attachment" in r.headers["content-disposition"] and "https://pay.exemplo.com/x" in r.text
    email = next(a for a in detail["assets"] if a["kind"] == "email")
    assert client.put(f"/api/agent/products/assets/{email['id']}", json={"body": "Texto novo"}).json()["body"] == \
        "Texto novo"
    assert client.post(f"/api/agent/products/assets/{email['id']}/approve").json()["status"] == "aprovado"
    assert client.post("/api/agent/products/assets/pas_nada/approve").status_code == 404
    assert client.post(f"/api/agent/products/{pid}/sales", json={"csv": "Nome;Email\nA;a@b.c"}).status_code == 422
    r = client.post(f"/api/agent/products/{pid}/sales", json={"csv": "id,valor,status\nT1,47,paid\n"})
    assert r.json()["novas"] == 1 and r.json()["stats"]["vendas"] == 1

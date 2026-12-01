from __future__ import annotations

from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.workers.jobs import get_job, get_runner


def _client() -> TestClient:
    return TestClient(create_app())


def _inline(kind: str, project_id: str) -> None:
    job = get_runner().submit(kind, {}, project_id, run_inline=True)
    final = get_job(job["id"])
    assert final and final["status"] == "done", final and final["error"]


def test_styles_and_meta():
    with _client() as client:
        styles = client.get("/api/styles").json()
        ids = {item["style"]["id"] for item in styles}
        assert "misterios-short" in ids
        meta = client.get("/api/styles/meta").json()
        assert any(f["id"] == "motion_graphics" and f["implemented"] for f in meta["families"])
        dup = client.post("/api/styles/misterios-short/duplicate", json={"new_id": "meu-misterio", "name": "Meu mistério"})
        assert dup.status_code == 200, dup.text
        bad = client.post("/api/styles", json={"style": {**dup.json()["style"], "id": "x-bad", "edit": {"camera": {"voar": 1}}}})
        assert bad.status_code == 422
        from_text = client.post(
            "/api/styles/from-text",
            json={"description": "documentário de jornal antigo, lento, sépia, máquina de escrever", "base_style_id": "documentario-sombrio"},
        )
        assert from_text.status_code == 200, from_text.text
        data = from_text.json()
        assert data["style"]["edit"]["text_cards"]["animation"] == "typewriter"
        assert data["applied"]


def test_project_flow_and_edit_agent():
    with _client() as client:
        created = client.post("/api/projects", json={"title": "Farol", "style_id": "misterios-short", "topic": "o farol"})
        assert created.status_code == 200, created.text
        project_id = created.json()["project"]["id"]
        _inline("script", project_id)
        _inline("storyboard", project_id)
        detail = client.get(f"/api/projects/{project_id}").json()
        scenes = detail["doc"]["scenes"]
        assert scenes and detail["versions"][0]["number"] == 3

        proposal = client.post(f"/api/projects/{project_id}/edit/propose", json={"instruction": "deixa a cena 2 mais escura e a legenda maior"})
        assert proposal.status_code == 200, proposal.text
        body = proposal.json()
        kinds = [op["op"] for op in body["ops"]]
        assert "set_scene_look" in kinds and "set_style" in kinds
        assert body["estimate"]["images_missing"] is not None

        applied = client.post(f"/api/projects/{project_id}/edit/apply", json={"ops": body["ops"], "summary": body["summary"], "rebuild": False})
        assert applied.status_code == 200, applied.text
        doc = client.get(f"/api/projects/{project_id}").json()["doc"]
        assert doc["style_overrides"]["edit"]["captions"]["size"] > 84

        undo = client.post(f"/api/projects/{project_id}/checkout", json={"number": 3})
        assert undo.status_code == 200
        assert client.get(f"/api/projects/{project_id}").json()["doc"]["style_overrides"] == {}

        bad = client.post(f"/api/projects/{project_id}/ops", json={"ops": [{"op": "regenerate_scene", "scene_id": "nao_existe"}]})
        assert bad.status_code == 422


class _InlineRunner:
    """Roda o job enviado pela rota na hora (sem a fila em segundo plano)."""

    def __init__(self) -> None:
        self.jobs: list[dict] = []

    def submit(self, kind, payload=None, project_id=None, **_kw):
        job = get_runner().submit(kind, payload, project_id, run_inline=True)
        self.jobs.append(job)
        return job


def test_approve_storyboard_continues_to_preview(monkeypatch):
    from studio.api import routes_projects

    runner = _InlineRunner()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: runner)
    with _client() as client:
        created = client.post("/api/projects", json={"title": "Farol", "style_id": "misterios-short", "topic": "o farol"})
        project_id = created.json()["project"]["id"]
        assert created.json()["project"]["settings"]["gates"]["storyboard"] is True
        empty = client.post(f"/api/projects/{project_id}/approve", json={"stage": "storyboard"})
        assert empty.status_code == 400 and empty.json()["detail"] == "não há cenas para aprovar"
        bad = client.post(f"/api/projects/{project_id}/approve", json={"stage": "cenas"})
        assert bad.status_code == 400 and "storyboard, images ou video" in bad.json()["detail"]

        _inline("script", project_id)
        # aprovar o roteiro roda as cenas e para no portão, antes de qualquer imagem
        approved = client.post(f"/api/projects/{project_id}/approve", json={"stage": "script"})
        assert approved.status_code == 200, approved.text
        stopped = get_job(runner.jobs[-1]["id"])
        assert stopped["result"]["stopped_at"] == "storyboard"
        detail = client.get(f"/api/projects/{project_id}").json()
        assert detail["doc"]["storyboard_approved"] is False and detail["doc"]["art"]["genre"]
        assert detail["project"]["settings"]["storyboard_review"]["provider"] == "mock_llm"

        approved = client.post(f"/api/projects/{project_id}/approve", json={"stage": "storyboard"})
        assert approved.status_code == 200, approved.text
        body = approved.json()
        job = get_job(body["job"]["id"])
        assert job["status"] == "done", job["error"]
        assert job["result"]["stopped_at"] == "preview" and job["result"]["steps"] == ["preview"]
        detail = client.get(f"/api/projects/{project_id}").json()
        assert detail["doc"]["storyboard_approved"] is True
        assert any(v["message"] == "Cenas aprovadas" and v["number"] == body["version"] for v in detail["versions"])

        # refazer as cenas usa o job que já existe e desmarca a aprovação
        redo = client.post(f"/api/projects/{project_id}/jobs", json={"kind": "storyboard", "payload": {}})
        assert redo.status_code == 200
        assert get_job(redo.json()["id"])["status"] == "done"
        assert client.get(f"/api/projects/{project_id}").json()["doc"]["storyboard_approved"] is False


def test_edits_wait_for_scene_check_and_style_switch_waits_for_new_scenes(monkeypatch):
    from studio.api import routes_projects
    from studio.workers.pipeline.build import DIRECTION_MISSING

    runner = _InlineRunner()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: runner)
    with _client() as client:
        created = client.post("/api/projects", json={"title": "Farol", "style_id": "misterios-short", "topic": "o farol"})
        project_id = created.json()["project"]["id"]
        _inline("script", project_id)
        _inline("storyboard", project_id)
        doc = client.get(f"/api/projects/{project_id}").json()["doc"]
        look = [{"op": "set_scene_look", "scene_id": doc["scenes"][1]["id"], "brightness": 0.2}]
        # cenas esperando a conferência: a edição fica salva e a prévia não roda (não gasta imagens)
        applied = client.post(f"/api/projects/{project_id}/edit/apply", json={"ops": look, "summary": "mais claro"})
        assert applied.status_code == 200, applied.text
        assert applied.json()["job"] is None and "Gerar imagens" in applied.json()["notice"]
        ops = client.post(f"/api/projects/{project_id}/ops", json={"ops": look, "rebuild": True}).json()
        assert ops["job"] is None and ops["notice"] and not runner.jobs
        # cenas aprovadas: a edição atualiza a prévia
        client.post(f"/api/projects/{project_id}/approve", json={"stage": "storyboard", "continue_pipeline": False})
        assert client.get(f"/api/projects/{project_id}").json()["project"]["status"] == "storyboard"
        ops = client.post(f"/api/projects/{project_id}/ops", json={"ops": look, "rebuild": True}).json()
        assert ops["notice"] is None and get_job(ops["job"]["id"])["status"] == "done"
        # trocar o estilo apaga a direção: a prévia espera as cenas novas
        switch = [{"op": "set_style_id", "style_id": "games-cultura-pop-short"}]
        switched = client.post(f"/api/projects/{project_id}/ops", json={"ops": switch, "rebuild": True}).json()
        assert switched["job"] is None and switched["notice"] == DIRECTION_MISSING
        estimate = client.get(f"/api/projects/{project_id}/plan?mode=preview").json()
        assert estimate["images_missing"] == [] and estimate["direction_missing"]
        job = get_runner().submit("preview", {}, project_id, run_inline=True)
        failed = get_job(job["id"])
        assert failed["status"] == "failed" and "refaça as cenas" in failed["error"]


def test_scene_gate_on_old_project_and_preview_approval_keep_scenes_approved(monkeypatch):
    from studio.api import routes_projects
    from studio.core.project import service

    monkeypatch.setattr(routes_projects, "get_runner", lambda: _InlineRunner())
    with _client() as client:
        created = client.post("/api/projects", json={"title": "Farol", "style_id": "misterios-short", "topic": "o farol"})
        project_id = created.json()["project"]["id"]
        # projeto de antes da curadoria: sem a chave da parada das cenas, com cenas e prévia
        service.update_settings(project_id, {"gates": {"script": True, "preview": True, "publish": True}})
        _inline("script", project_id)
        _inline("storyboard", project_id)
        fresh = client.patch(f"/api/projects/{project_id}/settings", json={"gates": {"storyboard": True}})
        assert fresh.status_code == 200
        assert client.get(f"/api/projects/{project_id}").json()["doc"]["storyboard_approved"] is False  # sem prévia
        client.patch(f"/api/projects/{project_id}/settings", json={"gates": {"storyboard": False}})
        service.update_settings(project_id, {"last_preview": {"mode": "preview"}})
        on = client.patch(f"/api/projects/{project_id}/settings", json={"gates": {"storyboard": True}})
        assert on.json()["gates"]["storyboard"] is True
        detail = client.get(f"/api/projects/{project_id}").json()
        assert detail["doc"]["storyboard_approved"] is True and detail["versions"][0]["message"] == "Cenas aprovadas"

        # aprovar a prévia aprova as cenas que estão nela
        _inline("storyboard", project_id)
        assert client.get(f"/api/projects/{project_id}").json()["doc"]["storyboard_approved"] is False
        approved = client.post(f"/api/projects/{project_id}/approve", json={"stage": "preview", "continue_pipeline": False})
        assert approved.status_code == 200
        doc = client.get(f"/api/projects/{project_id}").json()["doc"]
        assert doc["preview_approved"] is True and doc["storyboard_approved"] is True


def _scenes_ready(client, title: str = "Farol") -> str:
    created = client.post("/api/projects", json={"title": title, "style_id": "misterios-short", "topic": "o farol"})
    project_id = created.json()["project"]["id"]
    _inline("script", project_id)
    _inline("storyboard", project_id)
    return project_id


class _Queue:
    """Guarda o que a rota mandou fazer, sem rodar."""

    def __init__(self) -> None:
        self.jobs: list[tuple] = []

    def submit(self, kind, payload=None, project_id=None, **_kw):
        self.jobs.append((kind, payload or {}))
        return {"id": f"job_{len(self.jobs)}", "kind": kind, "project_id": project_id}


def test_create_video_waits_for_the_images_then_renders(monkeypatch):
    from studio.api import routes_projects

    queue = _Queue()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: queue)
    with _client() as client:
        empty = client.post("/api/projects", json={"title": "Vazio", "style_id": "misterios-short"})
        refused = client.post(f"/api/projects/{empty.json()['project']['id']}/approve", json={"stage": "video"})
        assert refused.status_code == 400 and "não há cenas" in refused.json()["detail"]

        pid = _scenes_ready(client)
        n = len(client.get(f"/api/projects/{pid}/plan?mode=preview").json()["images_missing"])
        assert n > 1
        # imagem de IA por gerar: a voz (que pode ser paga) não é gasta com cena que o usuário ainda não viu
        refused = client.post(f"/api/projects/{pid}/approve", json={"stage": "video"})
        assert refused.status_code == 409 and f"Faltam {n} imagens de IA" in refused.json()["detail"]
        doc = client.get(f"/api/projects/{pid}").json()["doc"]
        assert not queue.jobs and not doc["preview_approved"] and not doc["storyboard_approved"]

        _inline("preview", pid)
        done = client.post(f"/api/projects/{pid}/approve", json={"stage": "video"})
        assert done.status_code == 200, done.text
        assert queue.jobs == [("render", {})] and done.json()["job"]["kind"] == "render"
        detail = client.get(f"/api/projects/{pid}").json()
        assert detail["doc"]["preview_approved"] and detail["doc"]["storyboard_approved"]
        assert detail["versions"][0]["message"] == "Vídeo aprovado"
        # criar de novo não grava versão à toa
        again = client.post(f"/api/projects/{pid}/approve", json={"stage": "video"})
        assert again.json()["version"] == done.json()["version"] == detail["project"]["current_version"]
        assert len(queue.jobs) == 2


def test_drawing_the_images_approves_the_scenes_and_leaves_the_editing_free(monkeypatch):
    from studio.api import routes_projects
    from studio.workers.pipeline.build import DIRECTION_MISSING

    queue = _Queue()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: queue)
    with _client() as client:
        empty = client.post("/api/projects", json={"title": "Vazio", "style_id": "misterios-short"}).json()["project"]["id"]
        assert client.post(f"/api/projects/{empty}/approve", json={"stage": "images"}).status_code == 400

        pid = _scenes_ready(client)
        done = client.post(f"/api/projects/{pid}/approve", json={"stage": "images"})
        assert done.status_code == 200, done.text
        # só as imagens e o rascunho: o piloto grava o documento e travaria a edição enquanto elas saem
        assert queue.jobs == [("preview", {})]
        detail = client.get(f"/api/projects/{pid}").json()
        assert detail["doc"]["storyboard_approved"] and not detail["doc"]["preview_approved"]
        assert detail["versions"][0]["message"] == "Cenas aprovadas" and detail["project"]["status"] == "storyboard"
        # uma imagem trocada depois: gera de novo sem gravar versão à toa
        again = client.post(f"/api/projects/{pid}/approve", json={"stage": "images"})
        assert again.json()["version"] == detail["project"]["current_version"] and len(queue.jobs) == 2

        # sem a parada antes do vídeo, o piloto segue; com tradução por fazer, ele traduz antes
        client.patch(f"/api/projects/{pid}/settings", json={"gates": {"preview": False}})
        client.post(f"/api/projects/{pid}/approve", json={"stage": "images"})
        assert queue.jobs[-1] == ("autopilot", {})
        client.patch(f"/api/projects/{pid}/settings", json={"gates": {"preview": True}})
        doc = client.get(f"/api/projects/{pid}").json()["doc"]
        client.put(f"/api/projects/{pid}/doc", json={"doc": {**doc, "languages": ["pt-BR", "en-US"]}, "message": "idiomas"})
        client.post(f"/api/projects/{pid}/approve", json={"stage": "images"})
        assert queue.jobs[-1] == ("autopilot", {})

        client.post(f"/api/projects/{pid}/ops",
                    json={"ops": [{"op": "set_style_id", "style_id": "games-cultura-pop-short"}]})
        refused = client.post(f"/api/projects/{pid}/approve", json={"stage": "images"})
        assert refused.status_code == 409 and refused.json()["detail"] == DIRECTION_MISSING


def test_create_video_without_the_stop_makes_the_images_on_the_way(monkeypatch):
    from studio.api import routes_projects

    queue = _Queue()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: queue)
    with _client() as client:
        pid = _scenes_ready(client)
        client.patch(f"/api/projects/{pid}/settings", json={"gates": {"preview": False}})
        done = client.post(f"/api/projects/{pid}/approve", json={"stage": "video"})
        assert done.status_code == 200, done.text
        assert queue.jobs == [("autopilot", {"finish": True})]


def test_create_video_after_a_style_switch_waits_for_new_scenes(monkeypatch):
    from studio.api import routes_projects
    from studio.workers.pipeline.build import DIRECTION_MISSING

    queue = _Queue()
    monkeypatch.setattr(routes_projects, "get_runner", lambda: queue)
    with _client() as client:
        pid = _scenes_ready(client)
        client.post(f"/api/projects/{pid}/ops",
                    json={"ops": [{"op": "set_style_id", "style_id": "games-cultura-pop-short"}]})
        refused = client.post(f"/api/projects/{pid}/approve", json={"stage": "video"})
        assert refused.status_code == 409 and refused.json()["detail"] == DIRECTION_MISSING and not queue.jobs


def test_providers_and_files_security(isolated_settings):
    with _client() as client:
        providers = client.get("/api/providers").json()
        assert any(p["id"] == "gemini_tts" for p in providers)
        assert client.get("/files/%2e%2e/%2e%2e/Windows/win.ini").status_code == 404
        (isolated_settings.data_dir / "x.txt").write_text("oi", encoding="utf-8")
        assert client.get("/files/x.txt").text == "oi"
        assert client.get("/files/studio.db").status_code == 403
        status = client.get("/api/status").json()
        assert "renderer_version" in status

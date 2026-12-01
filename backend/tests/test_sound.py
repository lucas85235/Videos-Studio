"""Som de rascunho: a Timeline e a revisão das cenas tocam antes de a prévia existir, sem gerar imagem."""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.config import get_settings
from studio.core.graph.store import ArtifactStore
from studio.core.project import service
from studio.core.project.document import Scene, Segment, Visual
from studio.providers.tts import MockTTS
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline import editor_view, sound
from studio.workers.pipeline.build import Builder

FIRST = "O gato viu o rato e o rato fugiu para o buraco da parede."
SECOND = "Depois disso a casa ficou em silêncio."


def _project(approved: bool = False) -> str:
    doc = service.create_project(title="Som", style_id="curiosidades-short")
    segs = [Segment(id="seg_1", role="hook", text={"pt-BR": FIRST}), Segment(id="seg_2", text={"pt-BR": SECOND})]
    scenes = [Scene(id="scn_a", segment_id="seg_1", part=0, parts=1, span=13, visual=Visual(prompt="a cat", seed=1)),
              Scene(id="scn_b", segment_id="seg_2", part=0, parts=1, span=7, visual=Visual(prompt="a house", seed=2))]
    service.commit(doc.id, doc.model_copy(update={"segments": segs, "scenes": scenes, "storyboard_approved": approved}),
                   "roteiro")
    return doc.id


def _folder(pid: str):
    return get_settings().outputs_dir / pid / "pt-BR"


def _say(pid: str, text: str) -> None:
    doc = service.get_doc(pid)
    segs = [s.model_copy(update={"text": {"pt-BR": text}}) if s.id == "seg_2" else s for s in doc.segments]
    service.commit(pid, doc.model_copy(update={"segments": segs}), "fala")


def _later(path) -> None:
    """O arquivo como se tivesse sido gravado depois (o relógio do disco pode empatar)."""
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


@pytest.fixture()
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def test_sound_plays_before_any_preview_and_makes_no_image(isolated_settings):
    pid = _project()
    before = editor_view.editor_view(draft_mod.build_draft(pid))
    assert before["audio"]["voice"] == "estimada" and before["audio"]["stale"] == ["preview"]
    status = service.get_project_row(pid)["status"]
    out = sound.build_sound(pid)
    assert (get_settings().data_dir / out["mix"]).is_file()
    view = editor_view.editor_view(draft_mod.build_draft(pid))
    assert view["audio"]["synced"] and view["audio"]["sound_only"] and view["audio"]["stale"] == []
    assert view["audio"]["mix"] == out["mix"] and view["audio"]["estimated"] == []
    assert view["pending"]["images"] == 2  # nenhuma imagem foi gerada
    row = service.get_project_row(pid)
    assert row["status"] == status and "last_preview" not in (row["settings"] or {})
    assert not (_folder(pid) / draft_mod.SAVED_FILE).exists()
    assert not list((get_settings().data_dir / "cache").glob("image/*"))


def test_second_sound_reuses_the_recordings(isolated_settings):
    pid = _project()
    sound.build_sound(pid)
    again = sound.build_sound(pid)
    assert "tts" not in again["generated"] and again["reused"].get("tts") == 2


def test_two_jobs_at_once_record_each_narration_only_once(isolated_settings, monkeypatch):
    # O som de rascunho ainda gravando e o usuário aprova as cenas: a prévia grava as mesmas narrações.
    pid = _project()
    spoken: list[str] = []
    real = MockTTS.synthesize

    def slow(self, **kw):
        spoken.append(kw["text"])
        time.sleep(0.3)
        return real(self, **kw)

    monkeypatch.setattr(MockTTS, "synthesize", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _i: sound.build_sound(pid), range(2))
    assert sorted(spoken) == sorted([FIRST, SECOND])
    assert first["mix"] == second["mix"] and first["duration"] == second["duration"]


def test_one_artifact_at_a_time(isolated_settings):
    store, other = ArtifactStore(), ArtifactStore()
    seen: list[str] = []

    def make(who: ArtifactStore, name: str, key: str) -> None:
        with who.building("tts", key):
            seen.append(f"{name} entra")
            time.sleep(0.15)
            with who.building("tts", key):  # a mesma vez, dentro dela: não trava
                seen.append(f"{name} sai")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for f in [pool.submit(make, store, "a", "h1"), pool.submit(make, other, "b", "h1")]:
            f.result(timeout=10)
    assert seen[0].split()[0] == seen[1].split()[0] and seen[2].split()[0] == seen[3].split()[0]
    with store.building("tts", "h1"), ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(make, other, "c", "h2").result(timeout=10)  # outro artefato não espera


def test_preview_made_later_takes_over(isolated_settings):
    pid = _project(approved=True)
    sound.build_sound(pid)
    Builder(pid, mode="preview").run()
    _later(_folder(pid) / draft_mod.SAVED_FILE)
    view = editor_view.editor_view(draft_mod.build_draft(pid))
    assert view["audio"]["synced"] and not view["audio"]["sound_only"] and view["pending"]["images"] == 0


def test_new_text_asks_for_a_new_sound_and_undo_brings_the_preview_back(isolated_settings):
    pid = _project(approved=True)
    Builder(pid, mode="preview").run()
    version = service.get_project_row(pid)["current_version"]
    _say(pid, "Depois disso a casa inteira ficou em silêncio por anos.")
    assert "voice" in editor_view.editor_view(draft_mod.build_draft(pid))["audio"]["stale"]
    sound.build_sound(pid)
    _later(_folder(pid) / draft_mod.SOUND_FILE)
    audio = editor_view.editor_view(draft_mod.build_draft(pid))["audio"]
    assert audio["synced"] and audio["sound_only"]
    service.checkout(pid, version)
    audio = editor_view.editor_view(draft_mod.build_draft(pid))["audio"]
    assert audio["synced"] and not audio["sound_only"]  # a fala voltou a ser a da prévia


def test_paid_voice_is_never_recorded_by_the_draft_sound(isolated_settings, monkeypatch):
    pid = _project()
    monkeypatch.setattr(sound, "free_voice", lambda b, lang: False)
    with pytest.raises(sound.SoundUnavailable, match="voz paga"):
        sound.build_sound(pid)
    assert not (_folder(pid) / draft_mod.SOUND_FILE).exists()


def test_free_voice_rule(isolated_settings, monkeypatch):
    pid = _project()
    b = Builder(pid, mode="preview", langs=["pt-BR"])
    assert sound.free_voice(b, "pt-BR")  # offline: a voz é a de teste
    monkeypatch.setattr(b, "settings", type("S", (), {"offline": False})())
    monkeypatch.setattr(b, "local_preview", lambda lang: False)
    assert not sound.free_voice(b, "pt-BR")
    monkeypatch.setattr(b, "narrations_to_record", lambda: [])
    assert sound.free_voice(b, "pt-BR")  # tudo já gravado: nada a gastar


def test_no_scenes_says_why(isolated_settings):
    doc = service.create_project(title="Vazio", style_id="curiosidades-short")
    with pytest.raises(draft_mod.DraftUnavailable):
        sound.build_sound(doc.id)


def test_half_written_file_is_ignored(isolated_settings):
    pid = _project()
    sound.build_sound(pid)
    (_folder(pid) / draft_mod.SOUND_FILE).write_text("{", encoding="utf-8")
    assert draft_mod.saved_timeline(pid, "pt-BR") is None


def test_job_route_and_editor_route(client, isolated_settings):
    pid = _project()
    started = client.post(f"/api/projects/{pid}/jobs", json={"kind": "sound", "payload": {"quiet": True}})
    assert started.status_code == 200, started.text
    from studio.workers.jobs import JobContext
    from studio.workers.tasks import run_sound

    class Sink(JobContext):
        def __init__(self) -> None:
            self.project_id = pid

        @property
        def job_id(self) -> str:
            return "job_test"

        def cancelled(self) -> bool:
            return False

        def progress(self, fraction: float, message: str = "") -> None:
            return None

    result = run_sound(Sink(), {"lang": "xx-XX"})  # idioma que o projeto não tem: o principal
    assert result["lang"] == "pt-BR"
    view = client.get(f"/api/projects/{pid}/editor").json()
    assert view["audio"]["synced"] and view["timeline"]["mix"] == result["mix"]
    saved = json.loads((_folder(pid) / draft_mod.SOUND_FILE).read_text(encoding="utf-8"))
    assert saved["sound_only"] and saved["version"] == service.get_project_row(pid)["current_version"]

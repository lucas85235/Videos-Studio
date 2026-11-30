"""Vídeo de fundo (gameplay, clipes próprios) atrás do texto e da narração (QA dos testadores, 26/11)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import BackgroundOverride, BackgroundVideo, effective_background
from studio.db import session_scope
from studio.media import background_video
from studio.models import Channel

FPS = 30


def _scene(sid: str, kind: str = "image", seconds: float = 2.0, **extra) -> dict:
    return {"id": sid, "kind": kind, "durationInFrames": int(seconds * FPS), **extra}


def _video(path: Path, seconds: float, size: str = "320x180") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([get_settings().ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc=duration={seconds}:size={size}:rate=30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(path)], check=True)
    return path


def test_project_overrides_the_channel_and_off_or_empty_means_none():
    bible = {"background": {"mode": "cards", "files": ["library/background/ch_a/gameplay.mp4"], "dim": 0.4}}
    assert effective_background(BackgroundOverride(), bible) == BackgroundVideo(
        mode="cards", files=["library/background/ch_a/gameplay.mp4"], dim=0.4)
    own = BackgroundOverride(mode="all", files=["uploads/prj_1/background/minha.mp4"], dim=0.1)
    assert effective_background(own, bible) == BackgroundVideo(mode="all", files=own.files, dim=0.1)
    assert effective_background(BackgroundOverride(mode="off"), bible) is None
    assert effective_background(BackgroundOverride(mode="all"), {}) is None  # ligado sem arquivo: nada
    assert BackgroundVideo.from_bible({"background": {"mode": "loud"}}) == BackgroundVideo()  # inválido: padrão
    with pytest.raises(ValueError):
        BackgroundOverride(files=["../../etc/passwd"])


def test_window_steps_and_start_offset_are_stable():
    assert background_video.window_for(57.0, 600.0) == 120.0  # prévia e final (vozes de durações diferentes)
    assert background_video.window_for(65.4, 600.0) == 120.0  # caem no mesmo proxy
    assert background_video.window_for(610.0, 400.0) == 400.0  # nunca passa do arquivo
    a = background_video.start_offset(900.0, 120.0, "prj_1:x.mp4")
    assert a == background_video.start_offset(900.0, 120.0, "prj_1:x.mp4") and 0 <= a <= 780 and a == int(a)
    assert background_video.start_offset(100.0, 100.0, "s") == 0.0


def test_assign_keeps_the_pointer_running_and_only_fills_plain_cards():
    scenes = [_scene("s1", "title", 2.0), _scene("s2", "image", 3.0, src="a.jpg"), _scene("s3", "text", 2.0),
              _scene("s4", "image", 1.0), _scene("s5", "stat", 1.0, src="b.jpg", bg_detail=0.02),
              _scene("s6", "image", 1.0, video="clip.mp4", src="c.jpg"), _scene("end", "endscreen", 5.0)]
    proxies = [{"path": "uploads/p/clips/bg-1.mp4", "seconds": 120.0}]
    assert background_video.assign(scenes, proxies, "cards", 0.2, FPS) == 4
    got = {s["id"]: s.get("bg") for s in scenes}
    assert got["s1"] == {"video": "uploads/p/clips/bg-1.mp4", "clipIn": 0.0, "seconds": 120.0, "dim": 0.5}
    assert got["s2"] is None and got["s6"] is None and got["end"] is None  # imagem, clipe e tela final ficam
    assert got["s3"]["clipIn"] == 5.0  # o ponteiro andou também na cena da imagem (2 s + 3 s)
    assert got["s4"] == {"video": "uploads/p/clips/bg-1.mp4", "clipIn": 7.0, "seconds": 113.0, "dim": 0.2}
    assert got["s5"]["clipIn"] == 8.0  # imagem lisa demais (o cartão trocaria pelo fundo do estilo)


def test_assign_all_mode_switches_files_at_the_cut():
    scenes = [_scene(f"s{i}", "image", 4.0, src="x.jpg") for i in range(4)]
    proxies = [{"path": "a.mp4", "seconds": 10.0}, {"path": "b.mp4", "seconds": 30.0}]
    assert background_video.assign(scenes, proxies, "all", 0.3, FPS) == 4
    assert [(s["bg"]["video"], s["bg"]["clipIn"]) for s in scenes] == [("a.mp4", 0.0), ("a.mp4", 4.0),
                                                                       ("b.mp4", 0.0), ("b.mp4", 4.0)]
    assert background_video.assign([_scene("x")], [], "all", 0.3, FPS) == 0


def test_prepare_makes_a_looping_proxy_for_short_clips_and_warns_on_missing(isolated_settings):
    data = isolated_settings.data_dir
    _video(data / "uploads/prj_bg/background/curto.mp4", 2.0)
    bg = BackgroundVideo(mode="all", files=["uploads/prj_bg/background/curto.mp4",
                                            "uploads/prj_bg/background/sumiu.mp4"])
    proxies, warnings = background_video.prepare(bg, "prj_bg", "seed", 20.0, width=180, height=320, fps=FPS)
    assert len(proxies) == 1 and proxies[0]["seconds"] == background_video.MIN_LOOP_S
    out = data / proxies[0]["path"]
    assert out.is_file() and proxies[0]["path"].startswith("uploads/prj_bg/clips/bg-")
    from studio.media import reference_video

    info = reference_video.probe(out)
    assert (info["w"], info["h"]) == (180, 320) and info["dur"] >= background_video.MIN_LOOP_S - 0.5
    assert any("sumiu.mp4" in w for w in warnings)
    again, _ = background_video.prepare(bg, "prj_bg", "seed", 20.0, width=180, height=320, fps=FPS)
    assert again == proxies  # mesmo proxy (não refaz)


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def test_upload_turns_the_background_on_and_delete_takes_it_out(isolated_settings, client, tmp_path):
    with session_scope() as s:
        s.add(Channel(id="ch_bg", name="Canal", settings={}))
    doc = service.create_project(title="Gameplay", style_id="curiosidades-longo", channel_id="ch_bg")
    clip = _video(tmp_path / "src" / "Minha gameplay!.mp4", 1.0).read_bytes()
    resp = client.post(f"/api/projects/{doc.id}/background/files",
                       files=[("files", ("Minha gameplay!.mp4", clip, "video/mp4"))])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["saved"] == ["Minha_gameplay.mp4"]
    assert body["override"] == {"mode": "all", "files": [f"uploads/{doc.id}/background/Minha_gameplay.mp4"],
                                "dim": None}
    assert body["effective"]["mode"] == "all"
    assert service.get_doc(doc.id).background.mode == "all"
    bad = client.post(f"/api/projects/{doc.id}/background/files", files=[("files", ("x.mp4", b"nada", "video/mp4"))])
    assert bad.status_code == 422
    assert client.put(f"/api/projects/{doc.id}/background",
                      json={"mode": "cards", "files": ["uploads/x/background/nao.mp4"]}).status_code == 422
    put = client.put(f"/api/projects/{doc.id}/background", json={**body["override"], "mode": "cards", "dim": 0.5})
    assert put.status_code == 200 and put.json()["effective"]["dim"] == 0.5
    gone = client.delete(f"/api/projects/{doc.id}/background/files/Minha_gameplay.mp4")
    assert gone.status_code == 200 and gone.json()["override"]["files"] == [] and gone.json()["effective"] is None


def test_channel_library_is_used_by_projects_without_their_own(isolated_settings, client, tmp_path):
    with session_scope() as s:
        s.add(Channel(id="ch_lib", name="Canal", settings={}))
    clip = _video(tmp_path / "src" / "parkour.mp4", 1.0).read_bytes()
    resp = client.post("/api/channels/ch_lib/background/files", files=[("files", ("parkour.mp4", clip, "video/mp4"))])
    assert resp.status_code == 200, resp.text
    assert resp.json()["background"] == {"mode": "all", "files": ["library/background/ch_lib/parkour.mp4"],
                                         "dim": 0.25}
    doc = service.create_project(title="Short", style_id="curiosidades-longo", channel_id="ch_lib")
    view = client.get(f"/api/projects/{doc.id}/background").json()
    assert view["effective"]["files"] == ["library/background/ch_lib/parkour.mp4"]
    assert [f["name"] for f in view["channel_files"]] == ["parkour.mp4"]
    assert client.get("/api/channels/nao/background").status_code == 404


def test_preview_with_background_on_every_scene_generates_no_ai_image(isolated_settings, monkeypatch):
    """Ponta a ponta (prévia offline): o gameplay entra em todas as cenas, nenhuma imagem de IA é pedida e o proxy
    é o mesmo para a prévia e o final."""
    import json

    from studio.core.project.document import Scene, Segment, Visual
    from studio.providers import registry
    from studio.workers.jobs import get_job, get_runner

    original = registry.run_chain
    asked: list[str] = []

    def guarded(kind, *args, **kwargs):
        asked.append(kind)
        if kind == "image":
            raise AssertionError("o vídeo de fundo no vídeo todo não gera imagem de IA")
        return original(kind, *args, **kwargs)

    monkeypatch.setattr(registry, "run_chain", guarded)
    doc = service.create_project(title="Gameplay", style_id="misterios-short")
    seg = Segment(id="seg_1", text={"pt-BR": "O chefe tem três fases. Na última, ele cura. Corte a cura primeiro."})
    scenes = [Scene(id=f"scn_{i}", segment_id="seg_1", part=i, parts=3, visual=Visual(prompt="boss", seed=i), span=4)
              for i in range(3)]
    data = isolated_settings.data_dir
    _video(data / f"uploads/{doc.id}/background/run.mp4", 12.0, size="640x360")
    doc = doc.model_copy(update={"segments": [seg], "scenes": scenes, "background": BackgroundOverride(
        mode="all", files=[f"uploads/{doc.id}/background/run.mp4"])})
    service.commit(doc.id, doc, "cenas")
    job = get_runner().submit("preview", {}, doc.id, run_inline=True)
    final = get_job(job["id"])
    assert final and final["status"] == "done", final and final["error"]
    timeline = json.loads((data / final["result"]["langs"]["pt-BR"]["timeline"]).read_text(encoding="utf-8"))
    bgs = [s.get("bg") for s in timeline["scenes"]]
    assert all(bgs) and len({b["video"] for b in bgs}) == 1
    assert [b["clipIn"] for b in bgs] == sorted(b["clipIn"] for b in bgs)  # o ponteiro só anda
    assert (data / bgs[0]["video"]).is_file() and "image" not in asked

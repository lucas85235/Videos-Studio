"""Meus vídeos: a biblioteca do usuário (gameplay, gravações próprias) por canal. Tudo offline.

Os vídeos são gerados com o `lavfi` do ffmpeg (com textura: cor lisa é quadro morto e sai dos planos). O job da análise
fica na fila (`queued`) nos testes de rota e roda na hora (`run_inline`) nos testes do job.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import threading
from collections import namedtuple
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio.api.app import create_app
from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import (
    BackgroundOverride,
    BackgroundVideo,
    MediaRef,
    ProjectDoc,
    Scene,
    SceneCard,
    Segment,
    SubShot,
    Visual,
)
from studio.core.project.pool import Pool, PoolItem, load_pool, save_pool
from studio.core.sources import prov_of_item, prov_of_media
from studio.core.styles.library import get_style
from studio.db import session_scope
from studio.media import clips, own_videos
from studio.media.ffmpeg import probe, run_ffmpeg
from studio.models import Channel
from studio.workers import video_library
from studio.workers.jobs import JobRunner, get_job, get_runner
from studio.workers.pipeline import authoring, media_pool, pool_library, storyboard_check

STYLE = "curiosidades-longo"
GERAL = "library/videos/geral"


def make_video(path: Path, seconds: float = 2.0, *, size: str = "320x180", source: str = "testsrc2", tag: str = "",
               audio: bool = False) -> Path:
    """Vídeo curto com textura. `tag` muda o conteúdo (a impressão do arquivo é pelo conteúdo)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["-f", "lavfi", "-i", f"{source}=size={size}:rate=30"]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440", "-c:a", "aac"]
    run_ffmpeg([*args, "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-metadata",
                f"comment={tag or path.name}", str(path)], timeout=120)
    return path


@pytest.fixture(scope="session")
def clip_bytes(tmp_path_factory) -> bytes:
    return make_video(tmp_path_factory.mktemp("fonte") / "jogo.mp4", 2.0, audio=True).read_bytes()


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def queued(monkeypatch) -> JobRunner:
    """Os jobs da biblioteca ficam na fila: o teste decide quando (e se) eles rodam."""
    runner = JobRunner()
    monkeypatch.setattr(runner._pool, "submit", lambda *a, **k: None)
    monkeypatch.setattr(video_library, "get_runner", lambda: runner)
    return runner


@pytest.fixture
def no_network(monkeypatch):
    """Qualquer tentativa de rede falha o teste (o banco é um arquivo e o ffmpeg é local)."""

    def boom(*args, **kwargs):
        raise AssertionError("os Meus vídeos tocaram a rede")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setattr(httpx.Client, "send", boom)


def channel(channel_id: str, name: str = "Canal", **extra) -> str:
    with session_scope() as s:
        s.add(Channel(id=channel_id, name=name, settings={}, **extra))
    return channel_id


def library(collection: str = "geral") -> Path:
    return get_settings().data_dir / "library" / "videos" / collection


def send(client, *files: tuple[str, bytes], channel_id: str = "", field: str = "files"):
    return client.post("/api/videos", files=[(field, (name, data, "video/mp4")) for name, data in files],
                       data={"channel_id": channel_id})


def project(channel_id: str | None = None, title: str = "O farol", text: str | None = None, *,
            kind: str = "image") -> ProjectDoc:
    doc = service.create_project(title=title, style_id=STYLE, topic="o farol da Ilha Rasa", channel_id=channel_id)
    seg = Segment(id="seg_1", text={"pt-BR": text or "O Farol da Ilha Rasa voltou a acender. A Marinha confirmou."})
    scenes = [Scene(id=f"scn_{i}", segment_id="seg_1", part=i, parts=3, kind=kind if i == 0 else "image",
                    visual=Visual(prompt=f"farol {i}", seed=i)) for i in range(3)]
    doc = doc.model_copy(update={"segments": [seg], "scenes": scenes})
    service.commit(doc.id, doc, "cenas")
    return service.get_doc(doc.id)


# --- enviar ----------------------------------------------------------------------------------------------------------


def test_upload_puts_the_video_in_the_library_with_title_thumb_and_job(isolated_settings, client, queued, clip_bytes):
    resp = send(client, ("Agachamento-com-barra.mp4", clip_bytes))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    [video] = body["saved"]
    assert set(video) == {"collection", "file", "path", "title", "note", "tags", "use_in_scenes", "size", "dur", "w",
                          "h", "fps", "thumb", "added_at"}
    assert video["collection"] == "geral" and video["path"] == f"{GERAL}/Agachamento-com-barra.mp4"
    assert video["title"] == "Agachamento com barra" and video["use_in_scenes"] is True
    assert (video["w"], video["h"], video["fps"]) == (320, 180, 30.0) and video["dur"] == pytest.approx(2.0, abs=0.1)
    assert video["size"] == len(clip_bytes) and (video["note"], video["tags"]) == ("", [])
    data = isolated_settings.data_dir
    assert (data / video["path"]).read_bytes() == clip_bytes
    assert video["thumb"] == f"{GERAL}/thumbs/Agachamento-com-barra.mp4.jpg"
    with Image.open(data / video["thumb"]) as im:
        assert im.size == (480, 270)
    assert body["job"]["kind"] == "video_library" and body["job"]["payload"] == {"collection": "geral"}
    assert "errors" not in body
    assert sorted(p.name for p in library().iterdir()) == ["Agachamento-com-barra.mp4", "thumbs", "videos.json"]


def test_upload_to_a_channel_accepts_the_bracket_field_and_refuses_an_unknown_channel(isolated_settings, client, queued,
                                                                                      clip_bytes):
    channel("ch_game")
    body = send(client, ("corrida.mp4", clip_bytes), channel_id="ch_game", field="files[]").json()
    assert body["saved"][0]["path"] == "library/videos/ch_game/corrida.mp4"
    assert body["job"]["payload"] == {"collection": "ch_game"}
    assert send(client, ("corrida.mp4", clip_bytes), channel_id="ch_nao").status_code == 404
    assert send(client, ("corrida.mp4", clip_bytes), channel_id="../fora").status_code == 404
    assert client.post("/api/videos", data={"channel_id": ""}).status_code == 422
    assert not (library().parent / "ch_nao").exists()


def test_names_are_sanitised_and_never_overwrite(isolated_settings, client, queued, clip_bytes):
    names = []
    for raw in ("../../Minha gameplay! (1).MP4", "Minha gameplay! (1).MP4", "CON.mp4", "___.mp4"):
        names.append(send(client, (raw, clip_bytes)).json()["saved"][0]["file"])
    assert names == ["Minha_gameplay_1.mp4", "Minha_gameplay_1-2.mp4", "video-CON.mp4", "video.mp4"]
    assert all((library() / n).is_file() for n in names)
    assert not (isolated_settings.data_dir.parent / "Minha gameplay! (1).MP4").exists()


@pytest.mark.parametrize(("raw", "title"), [
    ("agachamento-com-barra-repeticoes.mp4", "Agachamento com barra repeticoes"),
    ("2026-11-26_14-30-22.mkv", "2026-11-26 14-30-22"),
    ("Grand Theft Auto VI 2026.11.26 - 14.30.22.01.mp4", "Grand Theft Auto VI 2026.11.26 - 14.30.22.01"),
    ("meu_video.mov", "Meu video"),
    ("", "Vídeo"),
])
def test_title_comes_from_the_file_name(raw, title):
    assert own_videos.title_from(raw) == title


def test_upload_refuses_what_is_not_a_video_and_leaves_nothing_behind(isolated_settings, client, queued, clip_bytes):
    for name, data, status in (("x.mp4", b"isto nao abre", 422), ("foto.png", clip_bytes, 422), ("a.mp4", b"", 422),
                               (".mp4", clip_bytes, 422)):
        assert send(client, (name, data)).status_code == status, name
    assert not [p for p in library().glob("*") if p.is_file()] if library().exists() else True
    # num envio com vários, o bom entra e o recusado é dito
    body = send(client, ("bom.mp4", clip_bytes), ("ruim.mp4", b"nada")).json()
    assert [v["file"] for v in body["saved"]] == ["bom.mp4"]
    assert [e["file"] for e in body["errors"]] == ["ruim.mp4"] and "não é um vídeo que abre" in body["errors"][0]["message"]
    assert sorted(p.name for p in library().iterdir() if p.is_file()) == ["bom.mp4", "videos.json"]


def test_upload_limit_and_disk_space(isolated_settings, client, queued, clip_bytes, monkeypatch):
    monkeypatch.setattr(own_videos, "MAX_BYTES", len(clip_bytes) - 1)
    resp = send(client, ("grande.mp4", clip_bytes))
    assert resp.status_code == 413 and "passa de" in resp.json()["detail"]
    # com o tamanho declarado, recusa sem ler nem gravar nada
    class Unread:
        def read(self, size: int) -> bytes:
            raise AssertionError("leu o arquivo que já se sabia grande demais")

    with pytest.raises(own_videos.VideoTooBig):
        own_videos.add_stream(Unread(), "grande.mp4", "geral", size=len(clip_bytes))  # type: ignore[arg-type]
    # sem o tamanho declarado, o limite vale enquanto grava (e o temporário sai)
    with open(isolated_settings.data_dir / "origem.mp4", "wb") as fh:
        fh.write(clip_bytes)
    with open(isolated_settings.data_dir / "origem.mp4", "rb") as fh, pytest.raises(own_videos.VideoTooBig):
        own_videos.add_stream(fh, "grande.mp4", "geral")
    monkeypatch.undo()
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(10, 10, own_videos.FREE_SPACE_MARGIN))
    with open(isolated_settings.data_dir / "origem.mp4", "rb") as fh, pytest.raises(own_videos.NoSpace, match="disco"):
        own_videos.add_stream(fh, "grande.mp4", "geral", size=len(clip_bytes))
    assert not [p for p in library().iterdir() if p.is_file()]


def test_leftover_of_an_interrupted_upload_leaves_the_disk_after_a_day(isolated_settings, clip_bytes):
    old, recent = library() / ".aaaaaaaaaaaa.envio.mp4", library() / ".bbbbbbbbbbbb.envio.mkv"
    library().mkdir(parents=True)
    for left in (old, recent):
        left.write_bytes(b"metade de um envio")
    stamp = old.stat().st_mtime - own_videos.STALE_TEMP_S - 60
    os.utime(old, (stamp, stamp))
    with open(isolated_settings.data_dir / "origem.mp4", "wb") as fh:
        fh.write(clip_bytes)
    with open(isolated_settings.data_dir / "origem.mp4", "rb") as fh:
        own_videos.add_stream(fh, "novo.mp4", "geral")
    assert sorted(p.name for p in library().iterdir() if p.is_file()) == [recent.name, "novo.mp4", "videos.json"]


# --- listar ----------------------------------------------------------------------------------------------------------


def test_files_dropped_by_hand_show_up_and_the_broken_one_does_not_break_the_list(isolated_settings, client):
    make_video(library() / "Grand Theft Auto VI 2026.11.26 - 14.30.22.MP4", 2.0)
    (library() / "quebrado.mp4").write_bytes(b"nao e video")
    (library() / ".abc.envio.mp4").write_bytes(b"temporario")
    (library() / "notas.txt").write_text("x", encoding="utf-8")
    items = {v["file"]: v for v in client.get("/api/videos").json()["items"]}
    assert set(items) == {"Grand Theft Auto VI 2026.11.26 - 14.30.22.MP4", "quebrado.mp4"}
    good, bad = items["Grand Theft Auto VI 2026.11.26 - 14.30.22.MP4"], items["quebrado.mp4"]
    assert good["dur"] == pytest.approx(2.0, abs=0.1) and (good["w"], good["h"]) == (320, 180)
    assert good["thumb"] and (isolated_settings.data_dir / good["thumb"]).is_file() and good["used_in"] == []
    assert (bad["dur"], bad["w"], bad["h"], bad["thumb"]) == (0.0, 0, 0, None)
    assert own_videos.resolve(good["path"]) == library() / good["file"]


def test_name_that_breaks_the_address_is_changed_on_arrival(isolated_settings, client, monkeypatch):
    """O renderer não codifica o endereço: "#" e "%" no nome dariam 404, que cancela o vídeo final."""
    make_video(library() / "Jogo #3 100%.mp4", 1.0)
    make_video(library() / "Jogo 3 100.mp4", 1.0, source="smptebars")
    make_video(library() / "#.mp4", 1.0, source="mandelbrot")
    items = client.get("/api/videos").json()["items"]
    assert {v["file"]: v["title"] for v in items} == {"Jogo 3 100-2.mp4": "Jogo #3 100%", "Jogo 3 100.mp4": "Jogo 3 100",
                                                      "video.mp4": "#"}
    assert all(v["dur"] > 0 and v["thumb"] for v in items)
    assert not any(own_videos.breaks_url(p.name) for p in library().rglob("*"))
    own_videos.update(f"{GERAL}/Jogo 3 100-2.mp4", note="nota")
    assert own_videos.get(f"{GERAL}/Jogo 3 100-2.mp4").note == "nota"
    # o arquivo aberto fica com o nome (a próxima listagem tenta de novo) e não vai para o acervo
    make_video(library() / "Aberto 50%.mp4", 1.0, tag="aberto")
    with monkeypatch.context() as patch:
        patch.setattr(own_videos.os, "rename", lambda *a: (_ for _ in ()).throw(PermissionError("em uso")))
        assert "Aberto 50%.mp4" in {v.file for v in own_videos.videos_of("geral")}
        for video in own_videos.videos_of("geral"):
            clips.analyze(own_videos.resolve(video.path), max_clip_s=4.0, label=own_videos.ANALYSIS_LABEL)
        pool = media_pool.gather(project(None), get_style(STYLE))
        assert pool.items and not any(own_videos.breaks_url(i.path) for i in pool.items)
        assert [w for w in pool.warnings if "tire o # e o % do nome" in w and "Aberto 50%" in w]
    assert "Aberto 50.mp4" in {v.file for v in own_videos.videos_of("geral")}


def test_probe_runs_once_per_file_and_again_when_the_file_changes(isolated_settings, monkeypatch):
    real = own_videos._measure
    calls: list[str] = []
    monkeypatch.setattr(own_videos, "_measure", lambda p: calls.append(p.name) or real(p))
    make_video(library() / "a.mp4", 2.0)
    (library() / "b.mp4").write_bytes(b"copiando")
    first = {v.file: v for v in own_videos.list_videos(None)}
    assert sorted(calls) == ["a.mp4", "b.mp4"] and first["b.mp4"].dur == 0
    own_videos.list_videos(None)
    assert len(calls) == 2  # nem o que não abre é medido de novo
    own_videos.update(first["a.mp4"].path, title="Meu título", note="o que aparece", tags=["GTA 6"])
    thumb = isolated_settings.data_dir / first["a.mp4"].thumb
    before = thumb.read_bytes()
    make_video(library() / "b.mp4", 1.0)  # a cópia terminou
    make_video(library() / "a.mp4", 3.0, source="mandelbrot", tag="outro")  # o arquivo foi trocado
    again = {v.file: v for v in own_videos.list_videos(None)}
    assert again["b.mp4"].dur == pytest.approx(1.0, abs=0.1)
    assert again["a.mp4"].dur == pytest.approx(3.0, abs=0.1)
    assert (again["a.mp4"].title, again["a.mp4"].tags) == ("Meu título", ["GTA 6"])  # os dados ficam
    assert thumb.read_bytes() != before  # e a miniatura é de agora
    thumb.unlink()
    assert own_videos.get(again["a.mp4"].path).thumb is not None and thumb.is_file()  # refeita quando falta


def test_thumb_is_a_frame_from_the_middle_and_comes_back_when_missing(isolated_settings):
    """O começo (menu, tela de carregamento) não vira a miniatura: 1 s vermelho e 3 s azuis dão miniatura azul."""
    library().mkdir(parents=True)
    run_ffmpeg(["-f", "lavfi", "-i", "color=red:size=320x180:rate=30:duration=1", "-f", "lavfi", "-i",
                "color=blue:size=320x180:rate=30:duration=3", "-filter_complex", "[0][1]concat=n=2:v=1", "-c:v",
                "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(library() / "a.mp4")], timeout=120)
    for _ in range(2):
        [video] = own_videos.videos_of("geral")
        thumb = isolated_settings.data_dir / video.thumb
        with Image.open(thumb) as im:
            red, _green, blue = im.convert("RGB").getpixel((im.width // 2, im.height // 2))
            assert im.width == 480 and blue > 150 and red < 100
        thumb.unlink()  # apagada à mão: a listagem seguinte refaz


def test_list_by_channel_and_by_collection(isolated_settings, client):
    channel("ch_a", "Alfa")
    channel("ch_b", "Beta")
    make_video(library("ch_a") / "a.mp4", 1.0)
    make_video(library("ch_b") / "b.mp4", 1.0)
    make_video(library("geral") / "g.mp4", 1.0)
    make_video(library("ch_apagado") / "z.mp4", 1.0)
    everything = client.get("/api/videos").json()
    assert [(c["id"], c["name"], c["count"]) for c in everything["collections"]] == [
        ("geral", "Todos os canais", 1), ("ch_a", "Alfa", 1), ("ch_b", "Beta", 1), ("ch_apagado", "Canal apagado", 1)]
    assert all(c["bytes"] > 0 for c in everything["collections"]) and len(everything["items"]) == 4
    only = client.get("/api/videos", params={"channel_id": "ch_a"}).json()
    assert [c["id"] for c in only["collections"]] == ["geral", "ch_a"]
    assert {v["file"] for v in only["items"]} == {"a.mp4", "g.mp4"}
    assert client.get("/api/videos", params={"channel_id": "nao"}).status_code == 404
    assert [v.file for v in own_videos.list_videos("ch_a")] == ["a.mp4", "g.mp4"]
    assert [v.file for v in own_videos.list_videos("ch_a", general=False)] == ["a.mp4"]
    assert [v.file for v in own_videos.list_videos(None)] == ["g.mp4"]  # projeto sem canal
    assert own_videos.list_videos(None, general=False) == []
    assert own_videos.list_videos("../x", general=False) == []


@pytest.mark.parametrize("path", [
    "", "a.mp4", "library/videos/geral", "library/videos/geral/../a.mp4", "library/videos/../geral/a.mp4",
    "library\\videos\\geral\\a.mp4", "/library/videos/geral/a.mp4", "library/videos/geral/sub/a.mp4",
    "library/videos/geral/.oculto.mp4", "library/videos/geral/videos.json", "library/videos/geral/a.mp4\n",
    "library/videos/ge ral/a.mp4", "library/videos/geral/C:a.mp4", "library/background/geral/a.mp4",
    "library/videos/geral/a.mp4/..", "library/videos/geral/naoexiste.mp4",
])
def test_resolve_only_takes_library_paths(isolated_settings, path):
    make_video(library() / "a.mp4", 1.0) if path.endswith("a.mp4/..") else library().mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError):
        own_videos.resolve(path)
    assert own_videos.get(path) is None


@pytest.mark.parametrize("name", ["videos.json", ".aaaaaaaaaaaa.envio.mp4", "notas.txt"])
def test_other_files_of_the_folder_are_out_of_reach(isolated_settings, client, name):
    """O manifesto, o temporário de um envio e o que não é vídeo existem na pasta, mas nenhuma rota chega neles."""
    make_video(library() / "a.mp4", 1.0)
    own_videos.videos_of("geral")  # grava o manifesto
    other = library() / name
    if not other.exists():
        other.write_bytes(b"outra coisa")
    before = other.read_bytes()
    path = f"{GERAL}/{name}"
    with pytest.raises(ValueError):
        own_videos.resolve(path)
    assert own_videos.get(path) is None
    assert client.delete("/api/videos", params={"path": path, "force": True}).status_code == 422
    assert client.patch("/api/videos", json={"path": path, "title": "x"}).status_code == 422
    with pytest.raises(ValueError):
        own_videos.remove(path)
    assert other.read_bytes() == before


def test_broken_manifest_does_not_hide_the_videos(isolated_settings):
    make_video(library() / "a.mp4", 1.0)
    (library() / "videos.json").write_text("{isto não é json", encoding="utf-8")
    assert [v.file for v in own_videos.list_videos(None)] == ["a.mp4"]
    assert (library() / "videos.json.ilegivel").read_text(encoding="utf-8") == "{isto não é json"
    assert json.loads((library() / "videos.json").read_text(encoding="utf-8"))["items"]["a.mp4"]["dur"] > 0


def test_concurrent_edits_do_not_lose_each_other(isolated_settings):
    for i in range(6):
        make_video(library() / f"v{i}.mp4", 0.5, tag=str(i))
    paths = [v.path for v in own_videos.list_videos(None)]
    threads = [threading.Thread(target=own_videos.update, args=(p,), kwargs={"note": f"nota {p}"}) for p in paths]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(v.note == f"nota {v.path}" for v in own_videos.list_videos(None))


# --- editar e mudar de canal -----------------------------------------------------------------------------------------


def test_patch_edits_only_what_came(isolated_settings, client, queued, clip_bytes):
    video = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]
    resp = client.patch("/api/videos", json={"path": video["path"], "title": "  Treino   no quintal ",
                                             "note": "o Jason  faz barra\r\n\r\n\r\n\r\ne depois supino",
                                             "tags": ["#GTA 6", "gta 6", " ", "Jason"], "use_in_scenes": False})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["title"] == "Treino no quintal" and body["tags"] == ["GTA 6", "Jason"]
    assert body["note"] == "o Jason faz barra\n\ne depois supino" and body["use_in_scenes"] is False
    assert body["path"] == video["path"]
    again = client.patch("/api/videos", json={"path": video["path"], "title": ""}).json()
    assert again["title"] == "A" and again["tags"] == ["GTA 6", "Jason"]  # título vazio volta ao nome do arquivo
    assert client.patch("/api/videos", json={"path": "library/videos/geral/nao.mp4", "title": "x"}).status_code == 404
    assert client.patch("/api/videos", json={"path": "../x.mp4", "title": "x"}).status_code == 422
    assert client.patch("/api/videos", json={"path": video["path"], "collection": "ch_nao"}).status_code == 404


def test_move_to_another_channel_takes_thumb_data_and_backgrounds(isolated_settings, client, queued, clip_bytes):
    channel("ch_dest", "Destino", style_bible={"identidade": "fica"})
    make_video(library("ch_dest") / "a.mp4", 1.0, tag="outro")  # já há um a.mp4 lá
    video = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]
    old = video["path"]
    client.patch("/api/videos", json={"path": old, "note": "minha nota", "tags": ["x"]})
    doc = project("ch_dest")
    service.commit(doc.id, doc.model_copy(update={"background": BackgroundOverride(mode="all", files=[old])}), "fundo")
    client.put("/api/channels/ch_dest/background", json={"mode": "cards", "files": [old], "dim": 0.4})
    body = client.patch("/api/videos", json={"path": old, "collection": "ch_dest"}).json()
    new = body["path"]
    assert new == "library/videos/ch_dest/a-2.mp4" and (body["note"], body["tags"]) == ("minha nota", ["x"])
    data = isolated_settings.data_dir
    assert (data / new).read_bytes() == clip_bytes and not (data / old).exists()
    assert body["thumb"] == "library/videos/ch_dest/thumbs/a-2.mp4.jpg" and (data / body["thumb"]).is_file()
    assert not (data / video["thumb"]).exists()
    assert service.get_doc(doc.id).background.files == [new]  # o fundo continua valendo
    view = client.get("/api/channels/ch_dest/background").json()["background"]
    assert view == {"mode": "cards", "files": [new], "dim": 0.4}
    with session_scope() as s:
        assert s.get(Channel, "ch_dest").style_bible["identidade"] == "fica"
    assert client.patch("/api/videos", json={"path": new, "collection": ""}).json()["path"] == f"{GERAL}/a-2.mp4"  # "" = geral


def test_move_keeps_the_planner_shots_that_play_the_library_file(isolated_settings, client, queued):
    """O plano dentro da cena toca o arquivo da biblioteca (não a cópia da cena): o acervo acompanha a mudança."""
    from studio.core import edit_resolve

    channel("ch_m")
    make_video(library() / "a.mp4", 2.0)
    make_video(library() / "b.mp4", 2.0, source="smptebars")
    analyzed()
    doc, other = project("ch_m"), project("ch_m", "Outro")
    pool = media_pool.gather(doc, get_style(STYLE))
    assert {i.path for i in pool.items} == {f"{GERAL}/a.mp4", f"{GERAL}/b.mp4"}
    save_pool(doc.id, pool)
    ids = {i.path: i.id for i in pool.items}
    doc.scenes[0].shots = [SubShot(source="self"), SubShot(source="pool", pool_id=ids[f"{GERAL}/a.mp4"], at="@1000")]
    moved = client.patch("/api/videos", json={"path": f"{GERAL}/a.mp4", "collection": "ch_m"}).json()
    after = load_pool(doc.id)
    assert {i.id: i.path for i in after.items} == {ids[f"{GERAL}/a.mp4"]: "library/videos/ch_m/a.mp4",
                                                   ids[f"{GERAL}/b.mp4"]: f"{GERAL}/b.mp4"}
    assert moved["path"] in [rel for rel, _owner in edit_resolve.shot_sources(doc, after)]
    assert after.model_copy(update={"items": pool.items}) == pool  # o resto do acervo é o mesmo
    assert not video_library.follow_in_pools(f"{GERAL}/a.mp4", "library/videos/ch_m/a.mp4")  # já está lá
    assert load_pool(other.id).items == []  # projeto sem acervo continua sem


def test_file_open_elsewhere_is_not_duplicated_nor_lost(isolated_settings, client, queued, clip_bytes, monkeypatch):
    """No Windows o arquivo aberto (player, análise) não pode ser movido nem apagado: 409, e ele fica onde está."""
    channel("ch_dest")
    video = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]
    monkeypatch.setattr(own_videos, "_BUSY_TRIES", 2)
    monkeypatch.setattr(own_videos, "_BUSY_WAIT_S", 0)
    real_rename, real_unlink = os.rename, Path.unlink

    def rename(src, dst, *a, **k):
        if Path(src).name == "a.mp4":
            raise PermissionError(13, "em uso")
        return real_rename(src, dst, *a, **k)

    def unlink(self, *a, **k):
        if self.name == "a.mp4":
            raise PermissionError(13, "em uso")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(Path, "unlink", unlink)
    moved = client.patch("/api/videos", json={"path": video["path"], "collection": "ch_dest"})
    assert moved.status_code == 409 and "aberto" in moved.json()["detail"]
    gone = client.delete("/api/videos", params={"path": video["path"]})
    assert gone.status_code == 409 and "aberto" in gone.json()["detail"]
    assert (library() / "a.mp4").is_file() and not list(library("ch_dest").glob("*.mp4"))
    assert [v.file for v in own_videos.list_videos(None)] == ["a.mp4"]


def test_move_to_another_disk_copies_before_removing(isolated_settings, clip_bytes, monkeypatch):
    """A pasta do canal pode ser uma junção para outro disco: aí o `rename` não vale e o arquivo é copiado."""
    channel("ch_dest")
    (library()).mkdir(parents=True)
    (library() / "a.mp4").write_bytes(clip_bytes)
    real = os.rename

    def rename(src, dst, *a, **k):
        if Path(src).name == "a.mp4":
            raise OSError(18, "outro disco")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "rename", rename)
    moved = own_videos.update(f"{GERAL}/a.mp4", collection="ch_dest")
    assert (library("ch_dest") / "a.mp4").read_bytes() == clip_bytes and not (library() / "a.mp4").exists()
    assert moved.path == "library/videos/ch_dest/a.mp4"


# --- apagar ----------------------------------------------------------------------------------------------------------


def test_delete_removes_file_thumb_and_data(isolated_settings, client, queued, clip_bytes):
    video = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]
    resp = client.delete("/api/videos", params={"path": video["path"]})
    assert resp.status_code == 200, resp.text
    data = isolated_settings.data_dir
    assert not (data / video["path"]).exists() and not (data / video["thumb"]).exists()
    assert json.loads((library() / "videos.json").read_text(encoding="utf-8"))["items"] == {}
    assert client.delete("/api/videos", params={"path": video["path"]}).status_code == 404
    assert client.delete("/api/videos", params={"path": "library/videos/geral/../x.mp4"}).status_code == 422


def test_delete_of_a_background_asks_first_and_force_takes_it_out_of_the_lists(isolated_settings, client, queued,
                                                                               clip_bytes):
    channel("ch_bg", "Games")
    path = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]["path"]
    other = send(client, ("b.mp4", clip_bytes)).json()["saved"][0]["path"]
    doc = project("ch_bg", "Meu projeto")
    service.commit(doc.id, doc.model_copy(
        update={"background": BackgroundOverride(mode="all", files=[path, other])}), "fundo")
    client.put("/api/channels/ch_bg/background", json={"mode": "off", "files": [path], "dim": 0.4})
    resp = client.delete("/api/videos", params={"path": path})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["used_in"] == [{"project_id": doc.id, "title": "Meu projeto", "how": "fundo"}]
    assert detail["channels"] == [{"id": "ch_bg", "name": "Games"}]  # desligado também conta: a lista ficaria quebrada
    assert "Games" in detail["message"] and "Meu projeto" in detail["message"]
    assert (isolated_settings.data_dir / path).is_file()
    ok = client.delete("/api/videos", params={"path": path, "force": "true"})
    assert ok.status_code == 200, ok.text
    assert not (isolated_settings.data_dir / path).exists()
    assert service.get_doc(doc.id).background.files == [other]
    assert service.list_versions(doc.id)[0]["message"] == "Vídeo de fundo removido (apagado dos Meus vídeos)"
    assert client.get("/api/channels/ch_bg/background").json()["background"]["files"] == []
    # sem o arquivo na lista, mudar o fundo continua funcionando (o PUT confere se os arquivos existem)
    assert client.put(f"/api/projects/{doc.id}/background",
                      json={"mode": "cards", "files": [other], "dim": None}).status_code == 200


# --- onde é usado ----------------------------------------------------------------------------------------------------


def test_used_in_lists_backgrounds_and_scenes(isolated_settings, client, queued, clip_bytes):
    channel("ch_u", "Games")
    path = send(client, ("a.mp4", clip_bytes)).json()["saved"][0]["path"]
    follows = project("ch_u", "Segue o canal")
    off = project("ch_u", "Desligado")
    service.commit(off.id, off.model_copy(update={"background": BackgroundOverride(mode="off")}), "sem fundo")
    client.put("/api/channels/ch_u/background", json={"mode": "all", "files": [path], "dim": 0.4})
    shown = project(None, "Mostra na cena")
    key = own_videos.key_of(own_videos.get(path))
    shown.scenes[0].visual.media = MediaRef(kind="clip", source="library", video=f"uploads/{shown.id}/clips/x.mp4",
                                            candidate_id=f"meus:{key}#0-2000", tier="own")
    service.commit(shown.id, shown, "cena")
    by_pool = project(None, "Subplano do acervo")
    by_pool.scenes[1].shots = [SubShot(source="pool", pool_id="p1")]
    service.commit(by_pool.id, by_pool, "subplano")
    save_pool(by_pool.id, Pool(items=[PoolItem(id="p1", tier="own", media="clip", source_id=f"meus:{key}#0-2000"),
                                      PoolItem(id="p2", tier="own", media="clip", source_id="meus:outra#0-2000")]))

    def used() -> list[tuple[str, str]]:
        [item] = client.get("/api/videos").json()["items"]
        return sorted((u["title"], u["how"]) for u in item["used_in"])

    assert used() == [("Mostra na cena", "cena"), ("Segue o canal", "fundo"), ("Subplano do acervo", "cena")]
    # muda junto com a versão do projeto e com o acervo (o cache é por eles)
    shown.scenes[0].visual.media = None
    service.commit(shown.id, shown, "tirou")
    save_pool(by_pool.id, Pool(items=[PoolItem(id="p1", tier="own", media="clip", source_id="meus:outra#0-2000")]))
    assert used() == [("Segue o canal", "fundo")]
    service.delete_project(follows.id)
    assert used() == []


# --- projetos apagados -----------------------------------------------------------------------------------------------


def orphan(project_id: str = "prj_apagado", names: tuple[str, ...] = ("agachamento-com-barra.mp4", "supino.mp4")) -> Path:
    folder = get_settings().uploads_dir / project_id / "acervo"
    for name in names:
        make_video(folder / name, 1.0, tag=name)
    return folder


def test_orphans_are_the_videos_of_deleted_projects_only(isolated_settings, client):
    assert client.get("/api/videos/orphans").json() == []
    folder = orphan()
    (folder / "foto.jpg").write_bytes(b"imagem")
    (folder / ".x.upload").write_bytes(b"temporario")
    (folder / "vazio.mp4").write_bytes(b"")
    alive = project(None, "Vivo")
    make_video(get_settings().uploads_dir / alive.id / "acervo" / "meu.mp4", 1.0)
    (get_settings().uploads_dir / "prj_sem_acervo").mkdir()
    [entry] = client.get("/api/videos/orphans").json()
    assert entry["project_id"] == "prj_apagado"
    assert [f["name"] for f in entry["files"]] == ["agachamento-com-barra.mp4", "supino.mp4"]
    assert entry["bytes"] == sum(f["size"] for f in entry["files"]) == sum(
        (folder / f["name"]).stat().st_size for f in entry["files"])


def test_import_copies_once_and_never_touches_the_originals(isolated_settings, client, queued):
    channel("ch_vice", "Lucas em Vice")
    folder = orphan()
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
    body = client.post("/api/videos/import", json={"project_id": "prj_apagado", "channel_id": "ch_vice"}).json()
    assert [(v["title"], v["collection"]) for v in body["saved"]] == [
        ("Agachamento com barra", "ch_vice"), ("Supino", "ch_vice")]
    assert (body["skipped"], body["warnings"]) == (0, []) and body["job"]["payload"] == {"collection": "ch_vice"}
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()} == before
    assert all((isolated_settings.data_dir / v["path"]).read_bytes() == before[v["file"]][0] for v in body["saved"])
    assert client.get("/api/videos/orphans").json() == []  # o aviso some
    # de novo: pulados pelo conteúdo, mesmo com outro canal e outro nome
    (folder / "supino-copia.mp4").write_bytes(before["supino.mp4"][0])
    again = client.post("/api/videos/import", json={"project_id": "prj_apagado", "channel_id": ""}).json()
    assert (again["saved"], again["skipped"]) == ([], 3)
    # um vídeo novo na pasta volta a aparecer
    make_video(folder / "novo.mp4", 1.0, tag="novo")
    assert [f["name"] for f in client.get("/api/videos/orphans").json()[0]["files"]] == ["novo.mp4"]
    (folder / "novo.mp4").unlink()
    # apagar a cópia não traz o aviso de volta, mas pedir de novo traz o vídeo
    client.delete("/api/videos", params={"path": body["saved"][1]["path"]})
    assert client.get("/api/videos/orphans").json() == []
    back = client.post("/api/videos/import", json={"project_id": "prj_apagado", "channel_id": ""}).json()
    assert [v["collection"] for v in back["saved"]] == ["geral"] and back["skipped"] == 2


def test_import_refuses_live_projects_and_bad_requests(isolated_settings, client, queued):
    alive = project(None, "Vivo")
    make_video(get_settings().uploads_dir / alive.id / "acervo" / "meu.mp4", 1.0)

    def call(project_id: str, channel_id: str = ""):
        return client.post("/api/videos/import", json={"project_id": project_id, "channel_id": channel_id})

    assert call(alive.id).status_code == 409
    assert call("prj_nada").status_code == 422
    assert call("../fora").status_code == 422
    orphan()
    assert call("prj_apagado", "ch_nao").status_code == 404
    # o que não abre vira aviso e não segura os outros
    (get_settings().uploads_dir / "prj_apagado" / "acervo" / "quebrado.mp4").write_bytes(b"nada")
    body = call("prj_apagado").json()
    assert len(body["saved"]) == 2 and len(body["warnings"]) == 1 and "quebrado.mp4" in body["warnings"][0]


# --- o job da análise ------------------------------------------------------------------------------------------------


def test_job_analyzes_the_new_videos_offline_and_once(isolated_settings, queued, clip_bytes, no_network,
                                                      monkeypatch):
    from studio.providers import registry

    monkeypatch.setattr(registry, "run_chain",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("chamou um provedor")))
    channel("ch_j", default_style_id="misterios-short")
    folder = library("ch_j")
    make_video(folder / "um.mp4", 5.0)
    make_video(folder / "dois.mp4", 2.0, source="smptebars")
    (folder / "quebrado.mp4").write_bytes(b"nada")
    assert video_library.clip_lengths("ch_j") == [4.0]
    job = get_runner().submit("video_library", {"collection": "ch_j"}, run_inline=True)
    final = get_job(job["id"])
    assert final["status"] == "done", final["error"]
    assert final["result"] == {"collection": "ch_j", "analyzed": 2}
    for video in own_videos.list_videos("ch_j", general=False):
        key = own_videos.key_of(video)
        assert clips.has_analysis(key, max_clip_s=4.0) is (video.file != "quebrado.mp4")
    assert video_library.pending("ch_j") == [] and video_library.submit("ch_j") is None  # nada a fazer: sem job
    # o que a IA não pode usar não precisa de planos (nem de visão)
    video = own_videos.add_stream(open(folder / "um.mp4", "rb"), "igual.mp4", "ch_j")  # noqa: SIM115
    assert video_library.pending("ch_j") == []  # o mesmo conteúdo já foi analisado
    make_video(folder / "tres.mp4", 1.0, source="mandelbrot")
    own_videos.update("library/videos/ch_j/tres.mp4", use_in_scenes=False)
    assert video_library.pending("ch_j") == []
    own_videos.update("library/videos/ch_j/tres.mp4", use_in_scenes=True)
    assert [v.file for v in video_library.pending("ch_j")] == ["tres.mp4"]
    assert video.file == "igual.mp4"


def test_clip_lengths_follow_the_default_styles(isolated_settings, monkeypatch):
    lengths = {"curiosidades-short": 4.0, "estilo-a": 3.0, "estilo-b": 6.0}

    class Fake:
        def __init__(self, value: float) -> None:
            self.art = namedtuple("art", "sources")(namedtuple("sources", "official_max_clip_s")(value))

    def fake(style_id, *a, **k):
        if style_id not in lengths:
            raise video_library.StyleNotFound(style_id)
        return Fake(lengths[style_id])

    monkeypatch.setattr(video_library, "get_style", fake)
    assert video_library.clip_lengths("geral") == [4.0]  # sem canal nenhum: o estilo padrão
    channel("ch_1", default_style_id="estilo-a")
    channel("ch_2", default_style_id="estilo-b")
    channel("ch_3", default_style_id="apagado")
    channel("ch_4")
    assert video_library.clip_lengths("ch_1") == [3.0] and video_library.clip_lengths("ch_2") == [6.0]
    assert video_library.clip_lengths("ch_3") == [4.0] and video_library.clip_lengths("ch_4") == [4.0]
    assert video_library.clip_lengths("geral") == [3.0, 4.0, 6.0]  # o geral serve a todos
    assert video_library.clip_lengths("ch_sumiu") == [4.0]


def test_one_job_per_collection_at_a_time(isolated_settings, client, queued, clip_bytes):
    channel("ch_k")
    first = send(client, ("a.mp4", clip_bytes)).json()["job"]
    second = send(client, ("b.mp4", clip_bytes + b"\0")).json()["job"]
    other = send(client, ("c.mp4", clip_bytes), channel_id="ch_k").json()["job"]
    assert second["id"] == first["id"] and other["id"] != first["id"]  # uma por coleção
    queued._run(first["id"], "video_library", first["payload"], None, threading.Event())
    assert get_job(first["id"])["result"]["analyzed"] == 2  # o que chegou depois também
    third = send(client, ("d.mp4", clip_bytes + b"\0\0")).json()["job"]
    assert third["id"] != first["id"]


def test_video_that_arrives_while_the_job_runs_is_analyzed_in_it(isolated_settings, queued, clip_bytes, monkeypatch):
    make_video(library() / "a.mp4", 1.0)
    real = clips.analyze
    seen: list[str] = []

    def analyze(path, **kwargs):
        seen.append(path.name)
        if path.name == "a.mp4":
            make_video(library() / "b.mp4", 1.0, source="smptebars")
            assert video_library.submit("geral")["id"] == job["id"]  # o job que está rodando pega o novo
        return real(path, **kwargs)

    monkeypatch.setattr(clips, "analyze", analyze)
    job = video_library.submit("geral")
    queued._run(job["id"], "video_library", job["payload"], None, threading.Event())
    assert seen == ["a.mp4", "b.mp4"] and get_job(job["id"])["result"]["analyzed"] == 2


def test_upload_between_the_last_check_and_the_end_of_the_job_opens_another(isolated_settings, queued, monkeypatch):
    """O job já conferiu a pasta pela última vez, mas o banco ainda diz que ele roda: o vídeo novo não pode ficar
    esperando por um job que não vai olhar de novo."""
    make_video(library() / "a.mp4", 1.0)
    job = video_library.submit("geral")
    ctx = namedtuple("ctx", "job_id cancelled progress")(job["id"], lambda: False, lambda *a: None)
    video_library.run_video_library(ctx, {"collection": "geral"})
    assert get_job(job["id"])["status"] == "queued"  # para o banco, ainda ativo
    make_video(library() / "b.mp4", 1.0, source="smptebars")
    assert video_library.submit("geral")["id"] != job["id"]


def test_job_stops_when_cancelled_and_warns_about_what_failed(isolated_settings, queued, monkeypatch):
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        make_video(library() / name, 0.9, tag=name)
    real = clips.analyze
    seen: list[str] = []
    cancel = threading.Event()

    def analyze(path, **kwargs):
        seen.append(path.name)
        if len(seen) == 1:
            raise clips.ClipError("arquivo estranho")
        if len(seen) == 2:
            cancel.set()
        return real(path, **kwargs)

    monkeypatch.setattr(clips, "analyze", analyze)
    job = video_library.submit("geral")
    queued._run(job["id"], "video_library", job["payload"], None, cancel)
    final = get_job(job["id"])
    assert final["status"] == "canceled" and len(seen) == 2
    assert len(final["result"]["warnings"]) == 1 and "não deu para analisar" in final["result"]["warnings"][0]


def test_cancel_stops_in_the_middle_of_a_video(isolated_settings, queued, monkeypatch):
    make_video(library() / "longo.mp4", 13.0)
    [video] = own_videos.videos_of("geral")  # a miniatura já fica pronta aqui
    cancel = threading.Event()
    real, posters = clips.make_poster, []

    def make_poster(*args, **kwargs):
        posters.append(args)
        cancel.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(clips, "make_poster", make_poster)
    job = video_library.submit("geral")
    queued._run(job["id"], "video_library", job["payload"], None, cancel)
    assert get_job(job["id"])["status"] == "canceled" and len(posters) == 1
    assert not clips.has_analysis(own_videos.key_of(video), max_clip_s=4.0)


def test_cancel_between_two_videos_does_not_open_the_next(isolated_settings, queued, monkeypatch):
    """Só abrir o próximo já custaria a passada do ffmpeg no arquivo inteiro (um gameplay de 2 GB)."""
    for name in ("a.mp4", "b.mp4"):
        make_video(library() / name, 0.9, tag=name)
    real, cancel, seen = clips.analyze, threading.Event(), []

    def analyze(path, **kwargs):
        seen.append(path.name)
        shots = real(path, **kwargs)
        cancel.set()
        return shots

    monkeypatch.setattr(clips, "analyze", analyze)
    job = video_library.submit("geral")
    queued._run(job["id"], "video_library", job["payload"], None, cancel)
    assert get_job(job["id"])["status"] == "canceled" and len(seen) == 1


def test_the_collections_reuse_the_analysis_of_the_job(isolated_settings, queued, monkeypatch):
    """O job e as coletas pedem a mesma análise (duração e rótulo): nem cortam nem descrevem o vídeo de novo."""
    make_video(library() / "a.mp4", 5.0)
    own_videos.update(f"{GERAL}/a.mp4", title="Um título qualquer")
    job = video_library.submit("geral")
    queued._run(job["id"], "video_library", job["payload"], None, threading.Event())
    for name in ("scan", "describe"):
        monkeypatch.setattr(clips, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("analisou de novo")))
    for full in (False, True):
        pool = media_pool.gather(project(None), get_style(STYLE), full=full)
        assert pool.items and all(i.source_id.startswith("meus:") for i in pool.items) and pool.warnings == []


# --- acervo do projeto -----------------------------------------------------------------------------------------------


def analyzed(collection: str = "geral") -> None:
    """Analisa a coleção como o job faz (a coleta rápida só usa a análise pronta)."""
    for video in own_videos.videos_of(collection):
        if video.dur > 0:
            clips.analyze(own_videos.resolve(video.path), max_clip_s=4.0, label=own_videos.ANALYSIS_LABEL)


def test_pool_collects_the_videos_of_the_channel_and_the_general_ones(isolated_settings, no_network):
    channel("ch_p")
    channel("ch_outro")
    make_video(library("ch_p") / "farol.mp4", 9.0)
    make_video(library("ch_outro") / "outro.mp4", 2.0, source="smptebars")
    make_video(library() / "geral.mp4", 2.0, source="mandelbrot")
    make_video(library() / "escondido.mp4", 2.0, source="testsrc")
    own_videos.update("library/videos/ch_p/farol.mp4", title="Farol da Ilha Rasa de noite",
                      note="a luz gira sobre a água", tags=["Marinha"])
    own_videos.update(f"{GERAL}/escondido.mp4", use_in_scenes=False)
    doc = project("ch_p")
    style = get_style(STYLE)
    quick = media_pool.gather(doc, style)  # rápida: só o que já está analisado
    assert quick.items == [] and any(w.startswith("2 vídeo(s) do acervo ainda não cortado(s)") for w in quick.warnings)
    full = media_pool.gather(doc, style, full=True)
    files = {i.path for i in full.items}
    assert files == {"library/videos/ch_p/farol.mp4", f"{GERAL}/geral.mp4"}  # nem o de outro canal, nem o desligado
    assert all((i.tier, i.media) == ("own", "clip") and i.source_id.startswith("meus:") for i in full.items)
    assert all(i.poster and (isolated_settings.data_dir / i.poster).is_file() and i.dur_s <= 4.0 for i in full.items)
    farol = [i for i in full.items if i.path.endswith("farol.mp4")]
    assert len(farol) == 3  # 9 s em planos de 3 s
    assert [i.desc for i in farol] == [f"Farol da Ilha Rasa de noite ({n}/3) · a luz gira sobre a água" for n in (1, 2, 3)]
    assert farol[0].topic == "Farol da Ilha Rasa" and "Marinha" in farol[0].tags  # o tópico do roteiro
    assert {"Farol", "Ilha", "noite", "gira", "água"} <= set(farol[0].tags)
    geral = next(i for i in full.items if i.path.endswith("geral.mp4"))
    assert geral.topic == media_pool.TOPIC_VIDEOS == "Meus vídeos"
    assert prov_of_item(geral) == "own" and media_pool.pending_ref(geral).source == "library"
    again = media_pool.gather(doc, style)  # rápida de novo: agora acha a análise
    assert [(i.source_id, i.desc) for i in again.items] == [(i.source_id, i.desc) for i in full.items]
    assert again.warnings == []
    no_channel = media_pool.gather(project(None), style)
    assert {i.path for i in no_channel.items} == {f"{GERAL}/geral.mp4"}


def test_title_and_note_change_the_description_without_a_new_analysis(isolated_settings, monkeypatch):
    make_video(library() / "a.mp4", 2.0)
    analyzed()
    monkeypatch.setattr(clips, "describe", lambda *a, **k: (_ for _ in ()).throw(AssertionError("descreveu de novo")))
    monkeypatch.setattr(clips, "scan", lambda *a, **k: (_ for _ in ()).throw(AssertionError("cortou de novo")))
    own_videos.update(f"{GERAL}/a.mp4", title="Outro título", note="nota")
    pool = media_pool.gather(project(None), get_style(STYLE), full=True)
    assert [i.desc for i in pool.items] == ["Outro título (1/1) · nota"] and pool.warnings == []


def test_video_that_was_in_a_project_keeps_the_description_it_already_had(isolated_settings, monkeypatch):
    """O vídeo que já estava no acervo de um projeto (analisado com o rótulo dele) vem para os Meus vídeos sem chamar a
    visão de novo, que no uso normal gasta o plano do usuário."""
    src = make_video(isolated_settings.data_dir / "library/videos/geral/treino.mp4", 4.0)
    first = clips.analyze(src, max_clip_s=4.0, label="Treino na academia")
    folder = clips._analysis_dir(clips.file_key(src), 4.0, clips.MAX_SHOTS)[1]
    (desc,) = folder.glob("desc-*.json")
    desc.write_text(json.dumps([[f"plano visto {i}", "gameplay"] for i in range(len(first))]), encoding="utf-8")
    monkeypatch.setattr(clips, "describe", lambda *a, **k: (_ for _ in ()).throw(AssertionError("descreveu de novo")))
    monkeypatch.setattr(clips, "_is_mock_vision", lambda: False)
    for cached_only in (False, True):
        again = clips.analyze(src, max_clip_s=4.0, label=own_videos.ANALYSIS_LABEL, cached_only=cached_only)
        assert [s.desc for s in again] == [f"plano visto {i}" for i in range(len(first))]
    # de outra visão, ou com outro número de planos, não serve
    monkeypatch.setattr(clips, "vision_id", lambda: "outra")
    with pytest.raises(AssertionError, match="de novo"):
        clips.analyze(src, max_clip_s=4.0, label=own_videos.ANALYSIS_LABEL)


def test_desc_keeps_what_the_vision_saw_and_no_word_that_matches_by_chance():
    video = own_videos.OwnVideo("geral", "a.mp4", f"{GERAL}/a.mp4", "Treino", note="no quintal", tags=["GTA 6"])
    seen = clips.ClipShot(k=3, a=42.0, dur=4.0, poster="x.jpg", desc='jogo, claro · texto "FOCO +2%"')
    assert pool_library.desc_of(video, seen, 3, 6) == 'Treino (3/6) · jogo, claro · texto "FOCO +2%" · no quintal'
    plain = clips.ClipShot(k=3, a=42.0, dur=4.0, poster="x.jpg", desc=clips.plain_desc("", 3, 42.0))
    assert pool_library.desc_of(video, plain, 3, 6) == "Treino (3/6) · no quintal"
    item = PoolItem(id="p1", tier="own", media="clip", desc=pool_library.desc_of(video, plain, 3, 6),
                    tags=pool_library.tags_of(video, "gameplay"), source_id="meus:k#0-4000")
    assert item.tags == ["GTA 6", "Treino", "quintal", "gameplay"]
    assert not media_pool.library_fits(item, "O plano dele em 42 segundos, no jogo")
    assert media_pool.library_fits(item, "Hoje tem treino pesado") and media_pool.library_fits(item, "no GTA 6")


def test_quota_gives_every_video_a_turn():
    cap, each = pool_library.LIBRARY_MAX, pool_library.LIBRARY_PER_VIDEO
    assert pool_library.quota([24]) == [each]  # um gameplay de horas não passa do teto por vídeo
    assert pool_library.quota([24, 2, 1]) == [each, 2, 1]
    assert pool_library.quota([24] * 8) == [each] * 8 and cap == 8 * each
    nineteen = pool_library.quota([24] * 19)
    assert sum(nineteen) == cap and set(nineteen) == {2, 3}
    crowd = pool_library.quota([24] * 100)
    assert crowd == [1] * cap + [0] * (100 - cap)
    assert pool_library.quota([]) == []
    assert pool_library.quota([24, 24], [10, 0]) == [10, each]  # os que o projeto já usa ficam
    assert pool_library.quota([24, 24], [cap, 0]) == [cap, 0]
    # cabe no acervo sem tirar nenhum lugar reservado
    assert media_pool.RESERVED_MAX + cap < media_pool.MAX_ITEMS


def test_choose_spreads_rotates_and_stays_stable_in_the_project():
    ids = [f"meus:k#{i}" for i in range(24)]

    def pick(seed, count=3, **kw):
        base = {"keep": set(), "previous": set(), "used": set()} | kw
        return pool_library.choose(ids, count, seed, **base)

    first = pick("prj_a")
    assert first == pick("prj_a") and len(first) == 3  # o mesmo projeto, os mesmos trechos
    assert [i // 8 for i in first] == [0, 1, 2]  # um de cada terço do vídeo
    assert len({tuple(pick(f"prj_{n}")) for n in range(12)}) > 6  # projetos diferentes, trechos diferentes
    used = {ids[i] for i in range(24) if i % 8 != 5}
    assert pick("prj_a", used=used) == [5, 13, 21]  # foge dos que o canal usou há pouco
    assert pick("prj_a", used=set(ids)) == first  # todos usados: o sorteio de sempre
    assert pick("prj_a", previous={ids[2]}, used=used | {ids[2]})[0] == 2  # o que o projeto já tinha fica
    assert pick("prj_a", keep={ids[1], ids[2], ids[3], ids[4]}) == [1, 2, 3, 4]  # o citado fica mesmo além da conta
    assert pool_library.choose(ids[:2], 6, "x", keep=set(), previous=set(), used=set()) == [0, 1]
    assert pool_library.choose([], 3, "x", keep=set(), previous=set(), used=set()) == []


def fake_library(monkeypatch, count: int, shots: int = 24, *, title: str = "Jogo") -> None:
    """Uma biblioteca grande sem arquivo nenhum: `count` vídeos de `shots` planos cada, já analisados."""
    videos = [own_videos.OwnVideo("geral", f"v{i:03d}.mp4", f"{GERAL}/v{i:03d}.mp4", f"{title} {i:03d}", dur=96.0,
                                  w=1920, h=1080, added_at=f"2026-11-{i % 28 + 1:02d}") for i in range(count)]
    monkeypatch.setattr(own_videos, "list_videos", lambda channel_id, **k: videos)
    monkeypatch.setattr(own_videos, "keys_of", lambda vs: {v.path: f"key{v.file[1:4]}" for v in vs})
    monkeypatch.setattr(clips, "has_analysis", lambda key, **k: True)
    monkeypatch.setattr(media_pool, "_analyze", lambda ctx, path, label: [
        clips.ClipShot(k=k + 1, a=k * 4.0, dur=4.0, poster=f"library/clips/{path.stem}-{k}.jpg", width=1920, height=1080)
        for k in range(shots)])


def test_big_library_does_not_push_other_material_out(isolated_settings, monkeypatch):
    """200 gameplays de 24 planos, todos do mesmo tópico do vídeo: o material do projeto, o oficial e a captura ficam
    inteiros, e o banco só cede o fim da fila."""
    doc = project(None)

    def raw(tier: str, n: int, topic: str = "Farol da Ilha Rasa", media: str = "image") -> list[dict]:
        return [{"tier": tier, "media": media, "desc": f"{tier} {i}", "url": f"https://x.example/{tier}/{i}.jpg",
                 "w": 1920, "h": 1080, "source_id": f"{'pexels' if tier == 'stock' else 'found'}:{tier}{topic}{i}",
                 "topic": topic} for i in range(n)]

    others = [*raw("own", 30), *raw("official", 20), *raw("capture", 10), *raw("stock", 60),
              *raw("stock", 60, "Marinha"), *raw("free", 60, "Outro"), *raw("official", 60, "Trailer"),
              *raw("official", 60, "Jogo")]
    others = [o for o in others]
    monkeypatch.setattr(media_pool, "COLLECTORS", [("outros", lambda ctx: [dict(o) for o in others])])
    without = media_pool.gather(doc, get_style(STYLE))
    fake_library(monkeypatch, 200, title="Farol da Ilha Rasa")
    monkeypatch.setattr(media_pool, "COLLECTORS", [("meus vídeos", pool_library.collect),
                                                   ("outros", lambda ctx: [dict(o) for o in others])])
    pool = media_pool.gather(doc, get_style(STYLE))
    assert len(pool.items) == media_pool.MAX_ITEMS
    mine = [i for i in pool.items if i.source_id.startswith("meus:")]
    assert len(mine) == pool_library.LIBRARY_MAX and {i.topic for i in mine} == {"Farol da Ilha Rasa"}
    assert len({i.path for i in mine}) == pool_library.LIBRARY_MAX  # um de cada vídeo

    def reserved(p: Pool) -> set[str]:
        return {i.source_id for i in p.items if i.tier in media_pool.RESERVED_TIERS and not media_pool.from_library(i)}

    assert reserved(pool) == reserved(without) and len(reserved(pool)) == media_pool.RESERVED_MAX
    gone = {i.source_id for i in without.items} - {i.source_id for i in pool.items}
    assert gone and all(s.startswith(("pexels:stock", "found:free")) for s in gone)  # quem cede é o banco e a foto livre


def test_the_lane_of_the_library_is_capped_whatever_the_collector_sends():
    """A trava do corte não depende do teto do coletor: com trechos demais e a melhor nota, a biblioteca fica na faixa."""
    room = media_pool.MAX_ITEMS - media_pool.RESERVED_MAX
    mine = [{"tier": "own", "source_id": f"meus:k{i}#0-4000", "topic": "Meus vídeos", "score": 0.99}
            for i in range(media_pool.MAX_ITEMS)]
    official = [{"tier": "official", "source_id": f"yt:{t}#{i}", "topic": f"t{t}", "score": 0.1}
                for t in range(6) for i in range(30)]
    kept = [i["source_id"] for i in media_pool._select([*mine, *official], [])]
    assert sum(s.startswith("meus:") for s in kept) == room
    assert sum(s.startswith("yt:") for s in kept) == media_pool.RESERVED_MAX == len(official)
    alone = media_pool._select(mine, [])
    assert len(alone) == room  # nem com o acervo vazio ela passa da faixa


def test_few_videos_take_few_seats_and_ids_stay(isolated_settings, monkeypatch):
    doc = project(None)
    fake_library(monkeypatch, 3)
    monkeypatch.setattr(media_pool, "COLLECTORS", [("meus vídeos", pool_library.collect)])
    pool = media_pool.gather(doc, get_style(STYLE))
    assert len(pool.items) == 3 * pool_library.LIBRARY_PER_VIDEO
    save_pool(doc.id, pool)
    again = media_pool.gather(doc, get_style(STYLE))
    assert [(i.id, i.source_id) for i in again.items] == [(i.id, i.source_id) for i in pool.items]
    # a biblioteca cresceu: o trecho que um subplano cita continua no acervo
    cited = [i for i in pool.items if i.path.endswith("v000.mp4")][:4]
    doc.scenes[0].shots = [SubShot(source="pool", pool_id=i.id) for i in cited]
    fake_library(monkeypatch, 60)
    crowded = media_pool.gather(doc, get_style(STYLE))
    assert {(i.id, i.source_id) for i in cited} <= {(i.id, i.source_id) for i in crowded.items}
    assert len(crowded.items) == pool_library.LIBRARY_MAX


def test_used_shots_give_way_to_fresh_ones_in_the_next_video(isolated_settings, monkeypatch):
    fake_library(monkeypatch, 1)
    monkeypatch.setattr(media_pool, "COLLECTORS", [("meus vídeos", pool_library.collect)])
    used = {media_pool.clip_source_id("meus", "key000", k * 4.0, 4.0) for k in range(24) if k % 4}
    monkeypatch.setattr(media_pool, "history_marks", lambda doc, *a: ([], used))
    pool = media_pool.gather(project(None), get_style(STYLE))
    assert [int(i.start_s // 4) % 4 for i in pool.items] == [0] * 6
    assert not any("repetido" in i.tags for i in pool.items)

    def broken(doc, *a):
        raise RuntimeError("banco ilegível")

    monkeypatch.setattr(media_pool, "history_marks", broken)
    assert len(media_pool.gather(project(None), get_style(STYLE)).items) == 6  # sem histórico, o sorteio pela semente


def test_video_that_fails_does_not_stop_the_others(isolated_settings, monkeypatch):
    make_video(library() / "a.mp4", 2.0)
    make_video(library() / "b.mp4", 2.0, source="smptebars")
    real = media_pool._analyze

    def analyze(ctx, path, label):
        if path.name == "a.mp4":
            raise clips.ClipError("não abriu")
        return real(ctx, path, label)

    monkeypatch.setattr(media_pool, "_analyze", analyze)
    pool = media_pool.gather(project(None), get_style(STYLE), full=True)
    assert {i.path for i in pool.items} == {f"{GERAL}/b.mp4"}
    assert any("dos Meus vídeos não deu para cortar em planos" in w for w in pool.warnings)


def test_library_clip_attaches_even_after_the_video_changed_channel(isolated_settings, no_network):
    channel("ch_p")
    make_video(library() / "a.mp4", 3.0, audio=True)
    analyzed()
    doc = project("ch_p")
    pool = media_pool.gather(doc, get_style(STYLE))
    item = pool.items[0]
    doc.scenes[0].visual.media = media_pool.pending_ref(item)
    own_videos.update(f"{GERAL}/a.mp4", collection="ch_p")
    assert media_pool.attach_chosen(doc, pool) == []
    media = doc.scenes[0].visual.media
    assert media is not None and (media.kind, media.tier, media.source) == ("clip", "own", "library")
    assert media.pool_id == item.id and media.hold and media.mute and not media.editorial
    assert media.video.startswith(f"uploads/{doc.id}/clips/")
    own_videos.remove("library/videos/ch_p/a.mp4")
    assert (isolated_settings.data_dir / media.video).is_file()  # a cena tem a cópia dela


def test_general_gameplay_is_not_put_alone_in_a_video_about_something_else(isolated_settings):
    """O trecho da biblioteca do canal só entra SOZINHO (reserva, gancho, tema) na cena que fala dele; o que o
    storyboard escolhe pela descrição vale como está."""
    game = PoolItem(id="p1", tier="own", media="clip", desc="Supino no banco (1/6)", path="library/videos/geral/a.mp4",
                    tags=["Supino", "banco", "GTA 6"], topic="Meus vídeos", source_id="meus:k#0-4000", score=1.15)
    acervo = game.model_copy(update={"id": "p2", "source_id": "acervo:a.mp4"})
    coffee, gym = "Um em cada três cafés do mundo é brasileiro.", "Agora faça supino com a barra."
    assert media_pool.fits_scene(game, coffee) and not media_pool.auto_fits(game, coffee)
    assert media_pool.auto_fits(game, gym) and media_pool.auto_fits(acervo, coffee)  # o do projeto o usuário pôs ali


@pytest.mark.parametrize("why", ["não baixou", "é de outro assunto"])
def test_reserve_of_the_attach_leaves_general_gameplay_out(isolated_settings, why):
    """O item da cena que não baixou, ou a captura de outro assunto, não cai no gameplay do canal; na cena que fala do
    gameplay, cai."""
    make_video(library() / "a.mp4", 2.0)
    own_videos.update(f"{GERAL}/a.mp4", title="Supino no banco", tags=["academia"])
    analyzed()
    for text, shown in (("Um em cada três cafés do mundo é brasileiro.", False), ("Agora faça supino.", True)):
        doc = project(None, "Um vídeo", text)
        [game] = media_pool.gather(doc, get_style(STYLE)).items
        assert media_pool.from_library(game)
        if why == "não baixou":
            item = PoolItem(id="p90", tier="official", media="image", desc="foto", topic=game.topic,
                            source_id="found:https://x.example/a.jpg")
        else:
            photo = get_settings().uploads_dir / doc.id / "pagina.jpg"
            photo.parent.mkdir(parents=True, exist_ok=True)
            Image.effect_noise((1280, 720), 80).convert("RGB").save(photo)
            item = PoolItem(id="p90", tier="capture", media="image", desc="Bolsa de Tóquio fecha em alta",
                            path=f"uploads/{doc.id}/pagina.jpg", topic=game.topic, source_id="cap:abc")
        scene = doc.scenes[0]
        scene.visual.media = media_pool.pending_ref(item)
        media_pool.attach_chosen(doc, Pool(items=[game, item]))
        attached = scene.visual.media is not None and scene.visual.media.pool_id == game.id
        assert attached is shown, text
        assert shown or scene.visual.media is None


def test_hook_and_fallback_of_the_storyboard_leave_general_gameplay_out():
    """O gancho e a reserva que o conversor do storyboard põe sozinho: só o trecho que fala da batida (o que está na
    pasta do projeto vale sempre, o usuário pôs ele ali)."""
    game = PoolItem(id="p1", tier="own", media="clip", desc="Supino no banco (1/6)", path=f"{GERAL}/a.mp4",
                    poster="library/clips/a.jpg", tags=["Supino", "banco", "GTA 6"], topic="Meus vídeos",
                    source_id="meus:k#0-4000", score=1.15)
    acervo = game.model_copy(update={"id": "p2", "source_id": "acervo:a.mp4"})
    policy = get_style(STYLE).art.sources

    def pick(text: str, topic: set[str]) -> authoring._Pick:
        beat = storyboard_check.Beat(key="seg_1:0", segment_id="seg_1", part=0, parts=1, index=0, role="hook",
                                     words=text.split(), seconds=4.0)
        return authoring._Pick(beat, "image", "new", prompt="a photo", topic=topic, texts=(text,))

    def coffee() -> authoring._Pick:
        return pick("Um em cada três cafés do mundo é brasileiro.", {"cafe", "mundo", "brasileiro"})

    def gym() -> authoring._Pick:
        return pick("Agora faça supino com a barra.", {"supino", "barra"})

    for make, item, shown in ((coffee, game, False), (gym, game, True), (coffee, acervo, True)):
        hook = make()
        issues = authoring._real_hook([hook], Pool(items=[item]), policy, 0, "pt-BR")
        assert (hook.item is item, bool(issues)) == (shown, shown), item.source_id
        p = make()
        reserve = authoring._fallback_item(Pool(items=[item]), p.topic, [p], policy, p.texts, p.common)
        assert (reserve is item) == shown, item.source_id


def test_card_fill_only_sees_the_library_clips_about_this_video(isolated_settings, monkeypatch):
    """O preenchimento dos cartões tipográficos escolhe pelo tema do vídeo, sem olhar a fala. Quem chama entrega a ele
    o acervo sem os trechos da biblioteca do canal que não falam do projeto (`auto_pool`)."""
    from studio.workers import tasks

    make_video(library() / "supino.mp4", 3.0)
    own_videos.update(f"{GERAL}/supino.mp4", title="Supino no banco", tags=["GTA 6"])
    analyzed()
    style = get_style(STYLE)
    text = "Hoje a gente olha isso com calma. Cada detalhe importa bastante aqui. No final tudo se encaixa direito."

    def settled(title: str, topic: str) -> set[str]:
        doc = project(None, title, text, kind="text")
        doc = doc.model_copy(update={"title": title, "topic": topic})
        for scene in doc.scenes:
            scene.kind, scene.visual = "text", Visual(type="none")
        pool = media_pool.gather(doc, style)
        assert [i.source_id.split(":")[0] for i in pool.items] == ["meus"]
        out, _issues = tasks._attach_and_plan(doc, style, pool)
        return {own_videos.source_key(s.visual.media.candidate_id) for s in out.scenes if s.visual.media is not None}

    key = own_videos.key_of(own_videos.get(f"{GERAL}/supino.mp4"))
    assert key in settled("Treino de supino no GTA 6", "treino")  # o vídeo fala dele: entra no lugar do cartão
    assert key not in settled("1 em cada 3 cafés do mundo", "café no mundo")  # o gameplay geral fica fora

    # o filtro não mexe no acervo do projeto, e o anexo continua com ele inteiro
    game = PoolItem(id="p1", tier="own", media="clip", tags=["Supino"], source_id="meus:k#0-4000", path="a.mp4")
    mine = PoolItem(id="p2", tier="own", media="clip", source_id="acervo:b.mp4", path="b.mp4")
    pool = Pool(items=[game, mine])
    assert [i.id for i in media_pool.auto_pool(pool, "Cafés do mundo", "café").items] == ["p2"]
    assert [i.id for i in media_pool.auto_pool(pool, "Guia do supino", "").items] == ["p1", "p2"]
    assert [i.id for i in pool.items] == ["p1", "p2"]
    seen: dict = {"attached": []}
    monkeypatch.setattr(media_pool, "attach_chosen", lambda d, p, **k: seen["attached"].append(p) or [])
    monkeypatch.setattr(tasks.typographic, "settle",
                        lambda d, st, p, **k: seen.update(pool=p, attach=k["attach"]) or [])
    doc = project(None, "Cafés do mundo")
    tasks._attach_and_plan(doc, style, pool)
    assert [i.id for i in seen["pool"].items] == ["p2"]
    seen["attach"](doc)
    assert [i.id for i in seen["attached"][-1].items] == ["p1", "p2"]


# --- cena com um trecho escolhido à mão -------------------------------------------------------------------------------


def attach(client, doc_id: str, scene_id: str, **body):
    return client.post(f"/api/projects/{doc_id}/scenes/{scene_id}/media", json={"via": "video", **body})


@pytest.mark.parametrize(("dur", "start", "ask", "expected"), [
    (24.0, 3.0, 4.0, (3.0, 4.0)),
    (24.0, 22.0, 4.0, (22.0, 2.0)),  # até o fim do arquivo
    (24.0, 0.0, None, (0.0, 24.0)),
    (600.0, 10.0, None, (10.0, 60.0)),  # no máximo 60 s
    (600.0, 10.0, 500.0, (10.0, 60.0)),
    (24.0, 5.0, 0.01, (5.0, 0.5)),  # no mínimo 0,5 s
    (24.0, 99.0, 4.0, (23.5, 0.5)),  # depois do fim
    (24.0, -3.0, 4.0, (0.0, 4.0)),
    (0.5, 0.0, None, (0.0, 0.5)),
])
def test_clip_span_is_clamped_to_the_file(dur, start, ask, expected):
    assert own_videos.clip_span(dur, start, ask) == expected


def test_attach_a_piece_of_a_video_to_a_scene(isolated_settings, client, queued):
    make_video(library() / "treino.mp4", 5.0, audio=True)
    own_videos.update(f"{GERAL}/treino.mp4", title="Treino no quintal")
    doc = project(None)
    resp = attach(client, doc.id, "scn_1", video=f"{GERAL}/treino.mp4", start_s=1.5, dur_s=2.0)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    media = service.get_doc(doc.id).scene("scn_1").visual.media
    assert media is not None and body["media"]["video"] == media.video and body["warnings"] == []
    assert (media.kind, media.tier, media.source, media.title) == ("clip", "own", "library", "Treino no quintal")
    assert (media.start_s, media.dur_s, media.hold, media.mute, media.editorial) == (0.0, 2.0, True, True, False)
    assert prov_of_media(media) == "own"
    data = isolated_settings.data_dir
    info = probe(data / media.video)
    assert [s["codec_type"] for s in info["streams"]] == ["video"]  # mudo
    assert (info["streams"][0]["width"], info["streams"][0]["height"]) == (1920, 1080)
    assert float(info["format"]["duration"]) == pytest.approx(2.0, abs=0.1)
    assert media.asset.startswith(f"uploads/{doc.id}/media/") and (data / media.asset).is_file()
    assert service.list_versions(doc.id)[0]["message"] == "Cena 2: vídeo seu (Treino no quintal)"
    assert not media_pool.needs_attach(media, doc.id)  # pronta: o anexo do storyboard não mexe
    [item] = client.get("/api/videos").json()["items"]
    assert item["used_in"] == [{"project_id": doc.id, "title": "O farol", "how": "cena"}]
    # apagar o vídeo não pede confirmação por causa da cena, e ela continua com a cópia
    assert client.delete("/api/videos", params={"path": f"{GERAL}/treino.mp4"}).status_code == 200
    assert (data / media.video).is_file() and (data / media.asset).is_file()


def test_the_scene_remembers_which_video_and_second_the_piece_came_from(isolated_settings, client, queued):
    """É o que deixa trocar o pedaço do vídeo na Timeline: o proxy da cena já é só o trecho (começa em 0)."""
    channel("ch_m")
    make_video(library() / "treino.mp4", 5.0)
    doc = project(None)
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/treino.mp4", start_s=1.5, dur_s=2.0).status_code == 200
    media = service.get_doc(doc.id).scene("scn_0").visual.media
    found = own_videos.source_of(media.candidate_id)
    assert found is not None
    video, start, dur = found
    assert (video.path, start, dur) == (f"{GERAL}/treino.mp4", 1.5, 2.0) and media.start_s == 0.0
    moved = own_videos.update(f"{GERAL}/treino.mp4", collection="ch_m")
    assert own_videos.source_of(media.candidate_id)[0].path == moved.path  # mudou de canal: continua achando
    # o trecho que veio pelo acervo do projeto guarda do mesmo jeito
    analyzed("ch_m")
    doc = service.get_doc(doc.id).model_copy(update={"channel_id": "ch_m"})
    item = media_pool.gather(doc, get_style(STYLE)).items[-1]
    ref = media_pool.materialize(item, doc, get_style(STYLE))
    video, start, dur = own_videos.source_of(ref.candidate_id)
    assert (video.path, start, dur) == (moved.path, pytest.approx(item.start_s), pytest.approx(item.dur_s, abs=0.001))
    own_videos.remove(moved.path)
    for source in (media.candidate_id, "", "commons:File:X.jpg", "meus:abc", f"{media.candidate_id}x", None):
        assert own_videos.source_of(source) is None


def test_finding_the_video_of_a_scene_sees_every_change(isolated_settings, monkeypatch):
    """A Timeline pergunta por cena: o manifesto só é lido de novo quando muda, pelo app ou à mão."""
    make_video(library() / "a.mp4", 1.0, tag="a")
    [video] = own_videos.videos_of("geral")
    origin = f"meus:{own_videos.key_of(video)}#0-1000"
    reads = []
    original = own_videos._load
    monkeypatch.setattr(own_videos, "_load", lambda collection: reads.append(collection) or original(collection))
    assert [own_videos.source_of(origin)[0].title for _ in range(50)] == ["A"] * 50
    assert len(reads) <= 1
    own_videos.update(video.path, title="B")
    assert own_videos.source_of(origin)[0].title == "B"
    manifest = library() / "videos.json"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"B"', '"Outro"'), encoding="utf-8")
    assert own_videos.source_of(origin)[0].title == "Outro"
    (library() / "a.mp4").unlink()
    assert own_videos.source_of(origin) is None
    shutil.rmtree(library().parent)
    assert own_videos.source_of(origin) is None


def test_resolving_the_media_does_not_touch_the_document(isolated_settings, queued):
    """A Timeline resolve a mídia e grava num commit só dela: aqui não pode haver versão nova nem cena mudada."""
    from fastapi import HTTPException

    from studio.api.routes_media import AttachBody, resolve_media

    make_video(library() / "a.mp4", 2.0)
    doc = project(None, kind="stat")
    item = PoolItem(id="p1", tier="own", media="clip", path=f"{GERAL}/a.mp4", start_s=0.5, dur_s=1.0, desc="trecho",
                    source_id="meus:k#500-1000", w=320, h=180)
    save_pool(doc.id, Pool(items=[item]))
    version, before = service.get_project_row(doc.id)["current_version"], doc.model_dump()
    media, warnings = resolve_media(doc.id, doc, "scn_0", AttachBody(via="video", video=f"{GERAL}/a.mp4", dur_s=1.0,
                                                                      as_image=True))
    assert (media.kind, media.tier, media.dur_s, warnings) == ("clip", "own", 1.0, [])
    by_pool, warnings = resolve_media(doc.id, doc, "scn_1", AttachBody(via="pool", pool_id="p1"))
    assert (by_pool.pool_id, by_pool.candidate_id, warnings) == ("p1", "meus:k#500-1000", [])
    data = isolated_settings.data_dir
    assert all((data / m.video).is_file() and (data / m.asset).is_file() for m in (media, by_pool))
    assert service.get_project_row(doc.id)["current_version"] == version and doc.model_dump() == before
    doc.scenes[1].locked = True
    for scene_id, body, status in (("scn_1", AttachBody(via="pool", pool_id="p1"), 409),
                                   ("scn_x", AttachBody(via="pool", pool_id="p1"), 404),
                                   ("scn_0", AttachBody(via="pool", pool_id="p9"), 404),
                                   ("scn_0", AttachBody(via="video", video=f"{GERAL}/nao.mp4"), 404),
                                   ("scn_0", AttachBody(via="video"), 422), ("scn_0", AttachBody(via="link"), 422)):
        with pytest.raises(HTTPException) as err:
            resolve_media(doc.id, doc, scene_id, body)
        assert err.value.status_code == status, body


def test_attach_on_a_card_keeps_it_or_turns_it_into_an_image(isolated_settings, client, queued):
    make_video(library() / "a.mp4", 1.0)
    doc = project(None, kind="stat")
    doc.scenes[0].card = SceneCard(value={"pt-BR": "150 anos"})
    doc.scenes[0].visual = Visual(type="none")
    service.commit(doc.id, doc, "cartão")
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/a.mp4").status_code == 200
    scene = service.get_doc(doc.id).scene("scn_0")
    assert scene.kind == "stat" and scene.visual.media is not None  # o vídeo fica atrás do cartão
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/a.mp4", as_image=True).status_code == 200
    scene = service.get_doc(doc.id).scene("scn_0")
    assert scene.kind == "image" and scene.card is not None and scene.card.value == {"pt-BR": "150 anos"}
    assert attach(client, doc.id, "scn_1", video=f"{GERAL}/a.mp4", as_image=True).status_code == 200
    assert service.get_doc(doc.id).scene("scn_1").kind == "image"


def test_attach_refuses_locked_scenes_missing_videos_and_bad_paths(isolated_settings, client, queued):
    make_video(library() / "a.mp4", 1.0)
    make_video(library() / "curto.mp4", 0.2)
    (library() / "quebrado.mp4").write_bytes(b"nada")
    doc = project(None)
    doc.scenes[2].locked = True
    service.commit(doc.id, doc, "travada")
    version = service.get_project_row(doc.id)["current_version"]
    assert attach(client, doc.id, "scn_2", video=f"{GERAL}/a.mp4").status_code == 409
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/nao.mp4").status_code == 404
    assert attach(client, doc.id, "scn_0", video="uploads/prj/acervo/a.mp4").status_code == 422
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/../../x.mp4").status_code == 422
    assert attach(client, doc.id, "scn_0").status_code == 422
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/a.mp4", start_s="NaN").status_code == 422
    assert attach(client, doc.id, "scn_0", video=f"{GERAL}/quebrado.mp4").status_code == 422
    short = attach(client, doc.id, "scn_0", video=f"{GERAL}/curto.mp4")
    assert short.status_code == 422 and "curto demais" in short.json()["detail"]
    assert attach(client, doc.id, "scn_x", video=f"{GERAL}/a.mp4").status_code == 404
    assert service.get_project_row(doc.id)["current_version"] == version  # nada gravado


# --- vídeo de fundo ---------------------------------------------------------------------------------------------------


def test_library_video_is_a_background_without_sending_it_again(isolated_settings, client, queued, clip_bytes):
    for ok in ("library/videos/geral/a.mp4", "library/videos/chn_1/Meu jogo (1).MKV", "library/background/ch/x.mp4",
               "uploads/prj_1/background/x.mp4"):
        assert BackgroundVideo(files=[ok]).files == [ok]
    for bad in ("library/videos/a.mp4", "library/videos/geral/sub/a.mp4", "library/videos/geral/videos.json",
                "library/videos/geral/.x.envio.mp4", "library/videos/../geral/a.mp4", "library/videos/geral/..",
                "library/outra/geral/a.mp4", "library\\videos\\geral\\a.mp4", "library/videos/geral/a.mp4/b"):
        with pytest.raises(ValueError):
            BackgroundOverride(files=[bad])
    channel("ch_f")
    path = send(client, ("a.mp4", clip_bytes), channel_id="ch_f").json()["saved"][0]["path"]
    doc = project("ch_f")
    put = client.put(f"/api/projects/{doc.id}/background", json={"mode": "all", "files": [path], "dim": None})
    assert put.status_code == 200, put.text
    assert put.json()["effective"]["files"] == [path]
    assert client.put(f"/api/projects/{doc.id}/background",
                      json={"mode": "all", "files": ["library/videos/ch_f/nao.mp4"], "dim": None}).status_code == 422
    from studio.media import background_video

    proxies, warnings = background_video.prepare(service.get_doc(doc.id).background, doc.id, "s", 5.0, width=180,
                                                 height=320, fps=30)
    assert len(proxies) == 1 and warnings == [] and (isolated_settings.data_dir / proxies[0]["path"]).is_file()


def test_pool_json_survives_with_the_library_items(isolated_settings):
    make_video(library() / "a.mp4", 2.0)
    analyzed()
    doc = project(None)
    pool = media_pool.gather(doc, get_style(STYLE))
    save_pool(doc.id, pool)
    assert [i.source_id for i in load_pool(doc.id).items] == [i.source_id for i in pool.items] != []

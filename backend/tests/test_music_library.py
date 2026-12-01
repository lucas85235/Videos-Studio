from __future__ import annotations

from studio.core.project import service
from studio.core.project.ops import apply_ops, parse_ops
from studio.core.styles.library import get_style
from studio.db import session_scope
from studio.media import music_library
from studio.media.ffmpeg import duration_of, probe, run_ffmpeg
from studio.workers.jobs import get_job, get_runner


def _touch(path, size: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)


def test_list_and_pick_tracks(isolated_settings):
    root = music_library.music_root()
    _touch(root / "terror" / "corredor.mp3")
    _touch(root / "misterio" / "nevoa.wav")
    _touch(root / "sem clima.ogg")
    _touch(root / "notas.txt")
    tracks = music_library.list_tracks()
    moods = {t.path: t.mood for t in tracks}
    assert moods == {"terror/corredor.mp3": "horror", "misterio/nevoa.wav": "mystery", "sem clima.ogg": "neutral"}

    assert music_library.pick_track(tracks, "terror analógico", 7).path == "terror/corredor.mp3"
    # sem faixa do clima pedido: qualquer uma, de forma determinística
    a = music_library.pick_track(tracks, "épico", 3)
    assert a is not None and a == music_library.pick_track(tracks, "épico", 3)
    # faixa fixada vence o clima
    assert music_library.pick_track(tracks, "terror", 1, pinned="misterio/nevoa.wav").path == "misterio/nevoa.wav"
    assert music_library.pick_track([], "terror", 1) is None
    assert music_library.resolve("../fora.mp3") is None


def _run(kind: str, project_id: str) -> dict:
    job = get_runner().submit(kind, {}, project_id, run_inline=True)
    final = get_job(job["id"])
    assert final is not None and final["status"] == "done", final and final["error"]
    return final["result"]


def _commit(project_id: str, ops: list[dict]) -> None:
    doc = service.get_doc(project_id)
    service.commit(project_id, apply_ops(doc, parse_ops(ops), get_style(doc.style_id)), "teste")


def test_preview_uses_library_music(isolated_settings):
    doc = service.create_project(title="Teste", style_id="misterios-short", topic="o farol abandonado")
    project_id = doc.id
    _run("script", project_id)
    _run("storyboard", project_id)
    _commit(project_id, [{"op": "set_style", "path": "audio.music.source", "value": "library"}])

    # biblioteca vazia: cai na trilha procedural com aviso
    empty = _run("preview", project_id)
    assert empty["music"]["source"] == "procedural"
    assert any("biblioteca de músicas está vazia" in w for w in empty["warnings"])

    # faixa estéreo curta: é repetida até cobrir o vídeo
    root = music_library.music_root()
    for folder, name, freq in (("misterio", "faixa.mp3", 330), ("terror", "outra.mp3", 550)):
        (root / folder).mkdir(parents=True, exist_ok=True)
        run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3", "-ac", "2", str(root / folder / name)])
    preview = _run("preview", project_id)
    assert preview["music"]["source"] == "library"
    assert preview["music"]["track"] in {"misterio/faixa.mp3", "terror/outra.mp3"}
    assert preview["generated"].get("music", 0) == 1

    # fixar outra faixa troca só a música (narração e imagens reaproveitadas)
    other = "terror/outra.mp3" if preview["music"]["track"] == "misterio/faixa.mp3" else "misterio/faixa.mp3"
    _commit(project_id, [{"op": "set_music", "track": other}])
    pinned = _run("preview", project_id)
    assert pinned["music"]["track"] == other
    assert pinned["generated"].get("tts", 0) == 0 and pinned["generated"].get("image", 0) == 0
    music_files = sorted(isolated_settings.cache_dir.glob("music/*/*/music.wav"))
    assert music_files, "trilha preparada não encontrada no cache"
    longest = max(duration_of(p) for p in music_files)
    assert longest > 10  # bem maior que a faixa de 3 s
    assert any(s["channels"] == 2 for p in music_files for s in probe(p)["streams"])

    # soltar a faixa fixada
    _commit(project_id, [{"op": "set_music", "track": ""}])
    assert service.get_doc(project_id).music[0].track is None


def _channel_project(channel_id: str, title: str) -> str:
    project_id = service.create_project(title=title, style_id="misterios-short", topic=title, channel_id=channel_id).id
    _run("script", project_id)
    _run("storyboard", project_id)
    _commit(project_id, [{"op": "set_style", "path": "audio.music.source", "value": "library"}])
    return project_id


def test_preview_does_not_repeat_channel_track(isolated_settings):
    from datetime import UTC, datetime, timedelta

    from studio.db import session_scope
    from studio.ids import new_id
    from studio.models import Channel, Project

    root = music_library.music_root()
    (root / "misterio").mkdir(parents=True, exist_ok=True)
    for name, freq in (("um.mp3", 330), ("dois.mp3", 440)):
        run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3", "-ac", "2", str(root / "misterio" / name)])
    channel_id = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=channel_id, name="Canal", settings={"novelty": {"music_window": 1}}))
    first = _channel_project(channel_id, "o farol")
    second = _channel_project(channel_id, "a ilha")
    with session_scope() as s:  # o primeiro foi criado antes
        s.get(Project, first).created_at = datetime.now(UTC) - timedelta(hours=1)
    # o clima do estilo é mistério: as duas faixas servem
    used = _run("preview", first)["music"]["track"]
    other = _run("preview", second)["music"]["track"]
    assert used != other and {used, other} == {"misterio/um.mp3", "misterio/dois.mp3"}
    # sem faixa nova do clima: repete a que tocou há mais tempo, com aviso
    third = _channel_project(channel_id, "o poço")
    with session_scope() as s:
        s.get(Channel, channel_id).settings = {"novelty": {"music_window": 2}}
        s.get(Project, second).created_at = datetime.now(UTC) - timedelta(minutes=30)
    result = _run("preview", third)
    assert result["music"]["track"] == used
    assert any("tocaram nos últimos vídeos do canal" in w for w in result["warnings"])

    # a faixa fixada sumiu da biblioteca: a substituta ainda não repete a do vídeo anterior do canal
    with session_scope() as s:
        s.get(Channel, channel_id).settings = {"novelty": {"music_window": 1}}
    _commit(third, [{"op": "set_music", "track": "misterio/sumiu.mp3"}])
    gone = _run("preview", third)
    assert any("não está mais na biblioteca" in w for w in gone["warnings"])
    assert gone["music"]["track"] != music_library.recent_tracks(third)[0]


# --- a trilha do vídeo final é a que o usuário ouviu nas cenas ------------------------------------------------------

def _track(folder: str, name: str, freq: int = 330) -> str:
    path = music_library.music_root() / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3", "-ac", "2", str(path)])
    return f"{folder}/{name}"


def test_final_video_plays_the_track_heard_in_the_draft(isolated_settings):
    from studio.ids import new_id
    from studio.models import Channel
    from studio.workers.pipeline import sound
    from studio.workers.pipeline.build import Builder

    for i in range(3):
        _track("misterio", f"faixa{i}.mp3", 300 + 50 * i)
    channel_id = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=channel_id, name="Canal", settings={"novelty": {"music_window": 3}}))
    pid = _channel_project(channel_id, "o farol")
    sound.build_sound(pid)
    heard = service.get_project_row(pid)["settings"]["last_sound"]["music"]["track"]
    assert heard.startswith("misterio/")
    # entrou música nova na biblioteca e outro vídeo do canal usou a mesma faixa: o final toca a que o usuário ouviu
    for i in range(5):
        _track("misterio", f"nova{i}.mp3", 600 + 20 * i)
    other = _channel_project(channel_id, "a ilha")
    service.update_settings(other, {"last_final": {"music": {"source": "library", "track": heard},
                                                   "built_at": "2026-12-01T10:00:00+00:00"}})
    final = Builder(pid, mode="final")
    assert heard in music_library.recent_tracks(pid)
    assert final.music(40.0)[1]["track"] == heard and not final.warnings
    # o rascunho refeito pode trocar (a faixa já tocou em outro vídeo do canal)
    assert Builder(pid, mode="preview").music(40.0)[1]["track"] != heard
    # ramo A/B não herda o que tocou na principal
    assert Builder(pid, mode="final", branch="b").heard_music == {}
    # trilha mudou depois do rascunho: o que tocou não vale mais (o volume não conta)
    _commit(pid, [{"op": "set_music", "volume_db": -30}])
    assert Builder(pid, mode="final").music(40.0)[1]["track"] == heard
    _commit(pid, [{"op": "set_music", "mood": "horror"}])
    assert Builder(pid, mode="final").heard_music == {}


def test_final_video_keeps_the_generated_track_the_user_heard(isolated_settings, monkeypatch):
    from studio.media import music_search
    from studio.workers.pipeline import sound
    from studio.workers.pipeline.build import Builder

    pid = service.create_project(title="Teste", style_id="misterios-short", topic="o farol").id
    _run("script", pid)
    _run("storyboard", pid)
    sound.build_sound(pid)
    assert service.get_project_row(pid)["settings"]["last_sound"]["music"]["source"] == "procedural"
    mood = service.get_project_row(pid)["settings"]["last_sound"]["music"]["mood"]
    free = music_library.free_root() / mood / "chegou-depois.mp3"
    free.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=500:duration=3", "-ac", "2", str(free)])
    final = Builder(pid, mode="final")
    assert final.music(40.0)[1].get("track") is None
    # e o vídeo final nem procura música na internet para uma trilha que o usuário já ouviu
    calls: list[str] = []
    monkeypatch.setattr(music_search, "ensure_mood", lambda mood, avoid=(): calls.append(mood) or 0)
    free.unlink()
    final.settings = isolated_settings.model_copy(update={"offline": False})
    assert final.fetch_free_music() == 0 and calls == []
    # o rascunho refeito pega a faixa nova
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=500:duration=3", "-ac", "2", str(free)])
    assert Builder(pid, mode="preview").music(40.0)[1]["track"] == f"_livre/{mood}/chegou-depois.mp3"


def test_heard_takes_the_newest_build_and_ignores_other_choices():
    old = {"music": {"key": "k", "beds": [{"cue_id": "a", "track": "x.mp3"}]}, "built_at": "2026-12-01T10:00:00+00:00"}
    new = {"music": {"key": "k", "beds": [{"cue_id": "a", "track": None}]}, "built_at": "2026-12-01T11:00:00.5+00:00"}
    assert music_library.heard({"last_final": old, "last_sound": new}, "k") == {"a": None}
    assert music_library.heard({"last_final": new, "last_sound": old}, "k") == {"a": None}
    assert music_library.heard({"last_preview": old}, "k") == {"a": "x.mp3"}
    assert music_library.heard({"last_preview": old}, "outra") == {}
    assert music_library.heard({"last_preview": {"music": None, "built_at": "x"}}, "k") == {}
    assert music_library.heard(None, "k") == {}


def test_a_draft_that_already_plays_a_track_counts_for_the_channel(isolated_settings):
    from studio.ids import new_id
    from studio.models import Channel
    from studio.workers.pipeline import sound

    for i in range(2):
        _track("misterio", f"f{i}.mp3", 300 + 90 * i)
    channel_id = new_id("chn")
    with session_scope() as s:
        s.add(Channel(id=channel_id, name="Canal", settings={"novelty": {"music_window": 2}}))
    first, second = _channel_project(channel_id, "o farol"), _channel_project(channel_id, "a ilha")
    sound.build_sound(first)
    sound.build_sound(second)
    tracks = [service.get_project_row(p)["settings"]["last_sound"]["music"]["track"] for p in (first, second)]
    assert len(set(tracks)) == 2  # dois rascunhos do canal lado a lado não tocam a mesma música

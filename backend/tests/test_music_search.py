"""Músicas livres (CC0 e CC BY) para a trilha: busca no Openverse, download com o `.json` do crédito, escolha (faixa
do usuário > livre > procedural) e crédito na descrição.

Tudo com a rede falsa (`httpx.MockTransport`) e o DNS fixo num IP público: nada sai da máquina.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from studio.api.app import create_app
from studio.core.project import service
from studio.core.project.ops import apply_ops, parse_ops
from studio.core.styles.library import get_style
from studio.media import music_library, music_search, safe_http
from studio.media.ffmpeg import run_ffmpeg
from studio.media.safe_http import MEDIA_USER_AGENT
from studio.workers.jobs import get_job, get_runner
from studio.workers.pipeline.build import Builder
from studio.workers.publish.credits import credits_block, media_credits, music_credit_line

CDN = "https://cdn.example.org"


def item(n: int, title: str, *, license: str = "by", version: str = "3.0", creator: str = "Autor Um",
         tags: tuple[str, ...] = ("instrumental", "dark", "horror"), genres: tuple[str, ...] = ("filmscore",),
         duration_ms: int = 120_000, filetype: str = "mp32", source: str = "jamendo", category: str = "music",
         mature: bool = False, file: str | None = None) -> dict:
    """Um resultado no formato da API de áudio do Openverse."""
    ident = f"{n:08x}-0000-4000-8000-000000000000"
    license_url = ("https://creativecommons.org/publicdomain/zero/1.0/" if license == "cc0"
                   else f"https://creativecommons.org/licenses/{license}/{version}/")
    return {
        "id": ident, "title": title, "foreign_landing_url": f"https://www.jamendo.com/track/{n}",
        "url": f"{CDN}/{file or f'{n}.mp3'}", "creator": creator, "creator_url": f"https://www.jamendo.com/artist/{n}",
        "license": license, "license_version": version, "license_url": license_url, "provider": source,
        "source": source, "category": category, "genres": list(genres), "filesize": None, "filetype": filetype,
        "tags": [{"name": t, "accuracy": None} for t in tags], "attribution": f'"{title}" by {creator}',
        "mature": mature, "duration": duration_ms,
    }


# --- busca: licença e filtros -------------------------------------------------------------------------------


def test_parse_keeps_only_cc0_and_cc_by_instrumentals():
    keep_by = item(1, "Corredor Escuro")
    keep_cc0 = item(2, "Porão", license="cc0", version="1.0", filetype="ogg", creator="Autor Dois")
    drops = [
        item(3, "Sombra", license="by-sa"),  # obrigaria o vídeo inteiro a sair em BY-SA
        item(4, "Sombra", license="by-nc"),  # proíbe monetizar
        item(5, "Sombra", license="by-nd"),
        item(6, "Canção", tags=("instrumental", "vocal", "male", "dark", "horror")),
        item(7, "Sem tag", tags=("dark", "horror")),  # sem "instrumental": pode ser cantada
        item(8, "Curta", duration_ms=30_000),
        item(9, "Longa", duration_ms=900_000),
        item(10, "Corredor (feat. MC Fulano)"),
        item(11, "Clássico", tags=("instrumental", "horror", "andilovehercover")),
        item(12, "Feliz", tags=("instrumental", "horror", "happy")),  # briga com o clima
        item(13, "Commons", source="wikimedia_audio"),  # o download levaria o contato do usuário
        item(14, "Efeito", category="sound_effect"),
        item(15, "Adulto", mature=True),
        item(16, "Sem formato", filetype="aiff"),
        item(17, "Piano", tags=("instrumental", "piano"), genres=()),  # nada do clima
        item(18, "Metal", genres=("deathmetal",)),
        {"id": "x", "url": f"{CDN}/x.mp3", "license": "by"},  # id fora do formato
    ]
    found = [music_search.parse_item(i, "terror analógico") for i in [keep_by, keep_cc0, *drops]]
    kept = [t for t in found if t is not None]
    assert [t.title for t in kept] == ["Corredor Escuro", "Porão"]
    by, cc0 = kept
    assert (by.license, by.license_code, by.ext, by.provider) == ("CC BY 3.0", "by", ".mp3", "Jamendo")
    assert by.license_url == "https://creativecommons.org/licenses/by/3.0/"
    assert by.page_url == "https://www.jamendo.com/track/1" and by.download_url == f"{CDN}/1.mp3"
    assert by.duration_s == 120.0 and by.score > 0
    assert (cc0.license, cc0.ext) == ("CC0", ".ogg")
    assert cc0.license_url == "https://creativecommons.org/publicdomain/zero/1.0/"


def test_every_mood_has_a_search():
    from studio.media.audio import MOODS

    assert set(music_search.MOOD_SEARCHES) == set(MOODS)
    for key, spec in music_search.MOOD_SEARCHES.items():
        assert spec.queries and spec.good, key
        assert not spec.good & spec.bad, key


class FakeNet:
    """Openverse (respostas por busca) e o CDN dos arquivos; conta os pedidos."""

    def __init__(self, results: dict[str, list[dict]] | None = None, files: dict[str, bytes] | None = None,
                 fail_first: set[str] | None = None) -> None:
        self.results = results or {}
        self.files = files or {}
        self.fail_first = set(fail_first or ())
        self.api: list[httpx.Request] = []
        self.downloads: list[str] = []
        self.download_agents: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        if url.netloc == "api.openverse.org":
            self.api.append(request)
            q = parse_qs(url.query).get("q", [""])[0]
            if q in self.fail_first:
                self.fail_first.discard(q)
                return httpx.Response(500, text="<h1>Server Error (500)</h1>")
            return httpx.Response(200, json={"result_count": 1, "results": self.results.get(q, [])})
        if url.netloc == "cdn.example.org":
            name = url.path.lstrip("/")
            self.downloads.append(name)
            self.download_agents.add(request.headers.get("user-agent", ""))
            if name not in self.files:
                return httpx.Response(404)
            kind = "audio/wav" if name.endswith(".wav") else "audio/mpeg"
            return httpx.Response(200, content=self.files[name], headers={"content-type": kind})
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


@pytest.fixture
def net(monkeypatch):
    monkeypatch.setattr(safe_http, "resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(music_search.time, "sleep", lambda s: None)
    monkeypatch.setattr(music_search, "_retry_at", {})
    return FakeNet


def test_search_merges_queries_and_ranks(net):
    best = item(1, "Corredor", tags=("instrumental", "horror", "creepy", "dark", "eerie"))
    weak = item(2, "Porão", tags=("instrumental", "dark"), creator="Outro")
    twin = item(3, "Porão", tags=("instrumental", "dark", "scary"), creator="Outro")  # mesma faixa, outro id
    fake = net({"horror": [weak, best], "creepy": [best, twin]}, fail_first={"creepy"})
    with fake.client() as client:
        ranked, status = music_search.search_mood("horror", http=client)
    assert status == "ok"
    assert [t.title for t in ranked] == ["Corredor", "Porão"]  # sem repetir a "Porão" do outro id
    assert ranked[1].id == weak["id"] and ranked[1].query == "creepy"  # ficou com os pontos melhores da gêmea
    params = parse_qs(urlsplit(str(fake.api[0].url)).query)
    assert params["license"] == ["cc0,by"] and params["category"] == ["music"] and params["mature"] == ["false"]
    with music_search.api_client() as real:  # o cliente de verdade: User-Agent genérico, nada do usuário
        assert real.headers["user-agent"] == MEDIA_USER_AGENT
    # a API caiu (500) na 1ª tentativa de "creepy" e respondeu na 2ª; as outras buscas do clima também rodaram
    asked = [parse_qs(urlsplit(str(r.url)).query)["q"][0] for r in fake.api]
    assert asked.count("creepy") == 2 and set(asked) == set(music_search.MOOD_SEARCHES["horror"].queries)

    # tudo fora do ar: status de erro, sem candidatos
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert music_search.search_mood("horror", http=down) == ([], "erro")


# --- download, medida e o `.json` do crédito ----------------------------------------------------------------


_SOUNDS: dict[str, bytes] = {}


@pytest.fixture
def sounds(isolated_settings, tmp_path) -> dict[str, bytes]:
    """Uma "música" (ruído rosa: energia em toda a banda) e um drone grave (seno de 55 Hz), 62 s cada (gerados uma vez
    por sessão, já com a configuração isolada do teste)."""
    if not _SOUNDS:
        for name, src in (("musica.wav", "anoisesrc=color=pink:amplitude=0.3:duration=62:sample_rate=22050"),
                          ("drone.wav", "sine=frequency=55:duration=62:sample_rate=22050")):
            path = tmp_path / name
            run_ffmpeg(["-f", "lavfi", "-i", src, "-ac", "1", "-c:a", "pcm_s16le", str(path)])
            _SOUNDS[name] = path.read_bytes()
    return _SOUNDS


def test_fill_downloads_with_sidecar_and_rejects_drone(isolated_settings, net, sounds):
    music = item(1, "Corredor Escuro", filetype="wav", file="musica.wav")
    drone = item(2, "Zumbido", license="cc0", version="1.0", filetype="wav", file="drone.wav", creator="Outro")
    fake = net({"horror": [music, drone]}, files=sounds)
    with fake.client() as client:
        report = music_search.fill_mood("horror", 4, http=client)
    assert report["status"] == "ok" and report["have"] == 1
    assert [a["title"] for a in report["added"]] == ["Corredor Escuro"]
    assert [r["title"] for r in report["rejected"]] == ["Zumbido"]
    assert "3 kHz" in report["rejected"][0]["reason"]
    assert fake.download_agents == {MEDIA_USER_AGENT}  # o download também vai com o User-Agent genérico
    rel = report["added"][0]["track"]
    assert rel.startswith("_livre/horror/corredor-escuro-") and rel.endswith(".wav")
    path = music_library.resolve(rel)
    assert path is not None and path.stat().st_size == len(sounds["musica.wav"])
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["title"] == "Corredor Escuro" and meta["author"] == "Autor Um"
    assert meta["license"] == "CC BY 3.0" and meta["license_url"] == "https://creativecommons.org/licenses/by/3.0/"
    assert meta["page_url"] == "https://www.jamendo.com/track/1" and meta["provider"] == "Jamendo"
    assert meta["source"] == "openverse" and meta["openverse_id"] == music["id"] and meta["attribution_required"]
    assert meta["analysis"]["hf_db"] > music_search.MIN_HF_DB
    # a faixa aparece na biblioteca como livre, com o clima da pasta e o título do `.json`
    (track,) = music_library.list_tracks()
    assert (track.path, track.mood, track.origin, track.name, track.license) == (
        rel, "horror", "free", "Corredor Escuro", "CC BY 3.0")
    assert not list(path.parent.glob(".*.part"))  # nada de arquivo pela metade
    # o drone ficou anotado: a próxima busca não baixa de novo nem ele nem a que já entrou
    rejected = json.loads((music_library.free_root() / music_search.REJECTED_FILE).read_text(encoding="utf-8"))
    assert drone["id"] in rejected
    fake.downloads.clear()
    with fake.client() as client:
        again = music_search.fill_mood("horror", 4, http=client)
    assert again["added"] == [] and fake.downloads == []
    # o crédito pronto para a descrição
    credit = music_library.track_credit(rel)
    assert credit is not None and credit["attribution_required"] is True
    assert music_credit_line(credit) == ("“Corredor Escuro” — Autor Um — CC BY 3.0 "
                                         "(https://creativecommons.org/licenses/by/3.0/) — "
                                         "https://www.jamendo.com/track/1")


def test_download_refuses_non_audio_and_private_hosts(isolated_settings, net, monkeypatch):
    html = item(1, "Corredor", file="pagina.mp3")
    fake = net({"horror": [html]}, files={"pagina.mp3": b"<html>oi</html>"})
    fake_handler = fake.handler

    def as_html(request: httpx.Request) -> httpx.Response:
        resp = fake_handler(request)
        if request.url.host == "cdn.example.org":
            return httpx.Response(200, content=resp.content, headers={"content-type": "text/html"})
        return resp

    with httpx.Client(transport=httpx.MockTransport(as_html)) as client:
        assert music_search.fill_mood("horror", 2, http=client)["added"] == []
    assert not list(music_library.free_root().rglob("*.mp3"))
    # o link da faixa aponta para a rede local: o safe_http recusa antes de pedir
    monkeypatch.setattr(safe_http, "resolve", lambda host: ["10.0.0.7"] if host == "cdn.example.org" else ["93.184.216.34"])
    fake.downloads.clear()
    with fake.client() as client2:
        assert music_search.fill_mood("horror", 2, http=client2)["added"] == []
    assert fake.downloads == []


def test_offline_never_touches_the_network(isolated_settings, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("rede no modo offline")

    monkeypatch.setattr(music_search, "api_client", boom)
    monkeypatch.setattr(safe_http, "new_client", boom)
    assert music_search.ensure_mood("horror") == 0
    report = music_search.fill(["horror", "épico"])
    assert report["offline"] and report["added"] == 0 and set(report["moods"]) == {"horror", "epic"}
    assert music_search.fill_mood("horror")["status"] == "offline"


def test_ensure_mood_fetches_only_when_the_mood_has_no_fresh_track(isolated_settings, net, sounds):
    results = {"horror": [item(i, f"Faixa {i}", filetype="wav", file="musica.wav", creator=f"Autor {i}")
                          for i in range(1, 8)]}
    fake = net(results, files=sounds)
    with fake.client() as client:
        assert music_search.ensure_mood("terror", http=client) == music_search.DEFAULT_PER_MOOD
        fake.api.clear()
        assert music_search.ensure_mood("horror", http=client) == 0  # já há faixa nova: nem busca
        assert fake.api == []
        # todas as do clima tocaram nos últimos vídeos do canal: baixa mais algumas
        used = [t.path for t in music_library.list_tracks()]
        assert music_search.ensure_mood("horror", avoid=used, http=client) == music_search.EXTRA_PER_MOOD
        # clima sem nenhum resultado: tenta uma vez e espera antes de tentar de novo
        assert music_search.ensure_mood("lofi", http=client) == 0
        fake.api.clear()
        assert music_search.ensure_mood("lofi", http=client) == 0
        assert fake.api == []


def test_job_fills_the_asked_moods(isolated_settings, net, sounds, monkeypatch):
    fake = net({"horror": [item(1, "Corredor", filetype="wav", file="musica.wav")]}, files=sounds)
    monkeypatch.setattr(isolated_settings, "offline", False)  # online, mas com a rede falsa
    monkeypatch.setattr(music_search, "api_client", lambda *a, **k: fake.client())
    monkeypatch.setattr(safe_http, "new_client", lambda *a, **k: fake.client())
    job = get_runner().submit("music_search", {"moods": ["terror analógico"], "per_mood": 1}, run_inline=True)
    final = get_job(job["id"])
    assert final is not None and final["status"] == "done", final and final["error"]
    result = final["result"]
    assert list(result["moods"]) == ["horror"] and result["added"] == 1
    assert result["per_mood"] == {"horror": 1} and result["licenses"] == {"CC BY 3.0": 1}


# --- escolha: usuário > livre > procedural ---------------------------------------------------------------------


def _touch(path: Path, size: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)


def _free(mood: str, name: str, title: str, *, license: str = "CC BY 4.0", seconds: float | None = None) -> str:
    """Uma música livre na pasta do clima, com o `.json` (com `seconds`, um arquivo de áudio de verdade)."""
    path = music_library.free_root() / mood / f"{name}.mp3"
    if seconds:
        path.parent.mkdir(parents=True, exist_ok=True)
        run_ffmpeg(["-f", "lavfi", "-i", f"sine=frequency=660:duration={seconds}", "-ac", "2", str(path)])
    else:
        _touch(path)
    meta = {"title": title, "author": "Fulana", "license": license, "license_code": "cc0" if license == "CC0" else "by",
            "license_url": "https://creativecommons.org/licenses/by/4.0/", "page_url": f"https://example.org/{name}",
            "provider": "Jamendo", "source": "openverse"}
    path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return path.relative_to(music_library.music_root()).as_posix()


def test_pick_prefers_user_then_free(isolated_settings):
    root = music_library.music_root()
    _touch(root / "terror" / "minha.mp3")
    free_a = _free("horror", "a", "Epic Calm Piano")  # o título não muda o clima: vale a pasta
    free_b = _free("horror", "b", "Porão")
    _free("upbeat", "c", "Festa")
    _touch(music_library.free_root() / "nao-e-clima" / "x.mp3")  # pasta fora dos climas: ignorada
    tracks = music_library.list_tracks()
    by_path = {t.path: t for t in tracks}
    assert by_path[free_a].mood == "horror" and by_path[free_a].origin == "free"
    assert by_path["terror/minha.mp3"].origin == "user"
    assert not any("nao-e-clima" in t.path for t in tracks)
    assert music_library.has_mood("terror", tracks) and not music_library.has_mood("calma", tracks)

    for seed in range(5):
        assert music_library.pick_track(tracks, "horror", seed).path == "terror/minha.mp3"
    # a do usuário tocou nos últimos vídeos do canal: uma livre nova vale mais que repetir
    picked = music_library.pick_track(tracks, "horror", 3, avoid=["terror/minha.mp3"])
    assert picked.path in {free_a, free_b}
    # todas tocaram: volta a que tocou há mais tempo
    assert music_library.pick_track(tracks, "horror", 3, avoid=[free_a, "terror/minha.mp3", free_b]).path == free_b
    # sem faixa do clima: qualquer uma do usuário, nunca a livre de outro clima
    assert music_library.pick_track(tracks, "calma", 1).path == "terror/minha.mp3"
    only_free = [t for t in tracks if t.origin == "free"]
    assert music_library.pick_track(only_free, "calma", 1) is None


def _run(kind: str, project_id: str) -> dict:
    job = get_runner().submit(kind, {}, project_id, run_inline=True)
    final = get_job(job["id"])
    assert final is not None and final["status"] == "done", final and final["error"]
    return final["result"]


def _commit(project_id: str, ops: list[dict]) -> None:
    doc = service.get_doc(project_id)
    service.commit(project_id, apply_ops(doc, parse_ops(ops), get_style(doc.style_id)), "teste")


def test_preview_uses_free_music_credits_it_and_user_track_wins(isolated_settings):
    doc = service.create_project(title="Teste", style_id="misterios-short", topic="o farol abandonado")
    project_id = doc.id
    _run("script", project_id)
    _run("storyboard", project_id)
    assert get_style(doc.style_id).audio.music.source == "procedural"  # o estilo pede a trilha gerada pelo app

    # sem faixa do clima (tensão): procedural, sem crédito de música
    first = _run("preview", project_id)
    assert first["music"]["source"] == "procedural" and "credits" not in first["music"]
    assert "Música:" not in credits_block(service.get_doc(project_id), "pt-BR")

    # música livre do clima: entra no lugar da procedural, com o crédito gravado no build
    rel = _free("tension", "corredor-1234abcd", "Corredor Escuro", seconds=3)
    free = _run("preview", project_id)
    assert free["music"]["source"] == "library" and free["music"]["track"] == rel
    assert free["music"]["credits"][0]["title"] == "Corredor Escuro"
    assert free["langs"]["pt-BR"]["mix"] != first["langs"]["pt-BR"]["mix"]  # trocar a faixa refaz o mix
    assert free["generated"].get("tts", 0) == 0
    current = service.get_doc(project_id)
    block = credits_block(current, "pt-BR")
    assert block.startswith("Música:\n- “Corredor Escuro” — Fulana — CC BY 4.0")
    assert "https://example.org/corredor-1234abcd" in block
    assert credits_block(current, "en").startswith("Music:\n")
    api = media_credits(current, "pt-BR")
    assert api["music"] and api["music_heading"] == "Música" and "Corredor Escuro" in api["text"]

    # a faixa do usuário do mesmo clima vale mais que a livre (e sem `.json` não tem crédito)
    user = music_library.music_root() / "tensao" / "minha.mp3"
    user.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-ac", "2", str(user)])
    mine = _run("preview", project_id)
    assert mine["music"]["track"] == "tensao/minha.mp3" and "credits" not in mine["music"]
    assert credits_block(service.get_doc(project_id), "pt-BR") == ""

    # build de antes do `music.credits` (só a faixa): o crédito sai do `.json` da faixa
    settings = service.get_project_row(project_id)["settings"]
    old = dict(settings["last_preview"])
    old["music"] = {k: v for k, v in free["music"].items() if k != "credits"}
    service.update_settings(project_id, {"last_preview": old})
    assert "“Corredor Escuro”" in credits_block(service.get_doc(project_id), "pt-BR")


def test_build_fetches_free_music_once_per_mood_when_online(isolated_settings, monkeypatch):
    doc = service.create_project(title="Teste", style_id="misterios-short", topic="o farol abandonado")
    calls: list[tuple[str, tuple]] = []
    monkeypatch.setattr(music_search, "ensure_mood", lambda mood, avoid=(): calls.append((mood, tuple(avoid))) or 0)
    builder = Builder(doc.id, mode="preview")
    builder.fetch_free_music()
    assert calls == []  # offline (os testes): nada
    builder.settings = isolated_settings.model_copy(update={"offline": False})
    builder.fetch_free_music()
    builder.fetch_free_music()  # uma vez por clima no build
    assert calls == [("tension", ())]
    # o clima já tem faixa nova na biblioteca: nem chama
    _free("tension", "x", "Corredor")
    other = Builder(doc.id, mode="preview")
    other.settings = builder.settings
    other.fetch_free_music()
    assert calls == [("tension", ())]
    # faixa fixada no projeto: não busca nada
    _commit(doc.id, [{"op": "set_music", "track": "tensao/qualquer.mp3", "mood": "épico"}])
    pinned = Builder(doc.id, mode="preview")
    pinned.settings = builder.settings
    pinned.fetch_free_music()
    assert calls == [("tension", ())]


# --- rotas -----------------------------------------------------------------------------------------------------


def test_routes_list_free_tracks_and_refuse_search_offline(isolated_settings):
    _free("horror", "a", "Corredor")
    _touch(music_library.music_root() / "terror" / "minha.mp3")
    client = TestClient(create_app())
    data = client.get("/api/library/music").json()
    assert data["counts"]["horror"] == 2 and data["free_counts"]["horror"] == 1
    assert {t["origin"] for t in data["tracks"]} == {"user", "free"}
    assert data["free_dir"].endswith("_livre")
    resp = client.post("/api/library/music/search", json={"moods": ["terror"]})
    assert resp.status_code == 503 and "offline" in resp.json()["detail"].lower()

"""Material oficial dos jogos (GOG e Steam): casar o título, listar, baixar imagem, MP4 e HLS.

Nada de rede: o DNS é trocado por monkeypatch, o httpx usa `MockTransport` (`Stores`) e o ffmpeg é um `runner` falso. As
respostas têm o formato das lojas de verdade (conferido em 30/11/2026), com os campos que o módulo lê e uns a mais.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from PIL import Image

from studio.config import get_settings
from studio.core.graph.store import ArtifactStore
from studio.core.hashing import hash_obj
from studio.media import clips, safe_http
from studio.media import game_media as gm
from studio.media.game_media import Game, GameImage, GameMediaCancelled, GameMediaError, GameVideo

PUBLIC_IP = "93.184.216.34"
BLIZZARD = "Blizzard Entertainment, Inc."
GOG_HOST, STEAM_HOST = "catalog.gog.com", "store.steampowered.com"
WISTIA_CDN = "https://embed-ssl.wistia.com/deliveries"
WISTIA_PAGE = "https://fast.wistia.net/embed/iframe"
TRAILERS = "https://video.akamai.steamstatic.com/store_trailers/2536520/1834865890/5b6b/1769459896"
SHOTS = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/2536520"
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x07" * 2000
DIABLO = Game("gog", "1412601690", "Diablo + Hellfire", 1996, "https://www.gog.com/game/diablo", BLIZZARD, 0.94)
DIABLO2 = Game("steam", "2536520", "Diablo II: Resurrected", 2026, "https://store.steampowered.com/app/2536520",
               BLIZZARD, 0.95)
MASTER = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-INDEPENDENT-SEGMENTS
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Default",AUTOSELECT=YES,DEFAULT=YES,URI="hls_264_4_audio.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=2600000,CODECS="avc1.640029,mp4a.40.2",RESOLUTION=1280x720,FRAME-RATE=30,AUDIO="audio"
hls_264_1_video.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=5800000,CODECS="avc1.640029,mp4a.40.2",RESOLUTION=1920x1080,FRAME-RATE=30,AUDIO="audio"
hls_264_0_video.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1400000,CODECS="avc1.640029,mp4a.40.2",RESOLUTION=854x480,FRAME-RATE=30,AUDIO="audio"
hls_264_2_video.m3u8
"""


# --- as lojas de mentira ---------------------------------------------------------------------------------------------


def gog_item(ident: int, title: str, released: str | None = "1996.12.31", *, kind: str = "game", state: str = "default",
             publishers: tuple[str, ...] = (BLIZZARD,), developers: tuple[str, ...] = (BLIZZARD,)) -> dict[str, Any]:
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    return {"id": str(ident), "slug": slug, "title": title, "releaseDate": released, "storeReleaseDate": "2019.03.07",
            "productType": kind, "productState": state, "developers": list(developers), "publishers": list(publishers),
            "screenshots": [f"https://images.gog-statics.com/{'ab' * 32}_{{formatter}}.jpg"],
            "coverHorizontal": f"https://images.gog-statics.com/{'cd' * 32}.png", "price": {"final": "$9.99"}}


def steam_item(ident: int, name: str, kind: str = "app") -> dict[str, Any]:
    return {"type": kind, "name": name, "id": ident, "price": {"currency": "USD", "initial": 4999, "final": 4999},
            "metascore": "", "platforms": {"windows": True, "mac": False, "linux": False}}


def site_item(ident: int, name: str) -> dict[str, Any]:
    return {"name": name, "logo": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{ident}/x.jpg"}


def steam_app(ident: int, name: str, date: str = "Oct 17, 2023", kind: str = "game", *, soon: bool = False,
              publishers: tuple[str, ...] = (BLIZZARD,), developers: tuple[str, ...] = (BLIZZARD,),
              screenshots: tuple[str, ...] = (), movies: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    return {"type": kind, "name": name, "steam_appid": ident, "developers": list(developers),
            "publishers": list(publishers), "release_date": {"coming_soon": soon, "date": date},
            "screenshots": [{"id": i, "path_thumbnail": u.replace("1920x1080", "600x338"), "path_full": u}
                            for i, u in enumerate(screenshots)], "movies": list(movies)}


def movie(name: str, hls: str | None = f"{TRAILERS}/hls_264_master.m3u8?t=1771023560") -> dict[str, Any]:
    data = {"id": 257273203, "name": name, "thumbnail": f"{SHOTS}/movie_600x337.jpg", "highlight": True,
            "dash_h264": f"{TRAILERS}/dash_h264.mpd?t=1771023560"}
    return data if hls is None else {**data, "hls_h264": hls}


def wistia_asset(kind: str, w: int, h: int, size: int, name: str, **more: Any) -> dict[str, Any]:
    data = {"type": kind, "slug": kind, "width": w, "height": h, "size": size, "bitrate": size // 14000, "public": True,
            "status": 2, "progress": 1.0, "url": f"{WISTIA_CDN}/{name}.bin"}
    if kind.endswith("video"):
        data |= {"container": "mp4", "codec": "h264", "ext": "mp4"}
    return {**data, **more}


def wistia(name: str = "diablo_intro.mp4", assets: list[dict[str, Any]] | None = None, **more: Any) -> dict[str, Any]:
    media = {"name": name, "duration": 110.761, "type": "Video", "mediaType": "Video", "assets": assets or [
        wistia_asset("original", 1920, 1080, 123516073, "orig"),
        wistia_asset("iphone_video", 640, 360, 4981417, "p360"),
        wistia_asset("mp4_video", 400, 224, 3214450, "p224"),
        wistia_asset("md_mp4_video", 960, 540, 7746856, "p540"),
        wistia_asset("hd_mp4_video", 1280, 720, 11352667, "p720"),
        wistia_asset("hd_mp4_video", 1920, 1080, 22008593, "p1080"),
        wistia_asset("still_image", 1920, 1080, 31769, "still", ext="jpg"),
        wistia_asset("storyboard", 2000, 2260, 329922, "story", ext="jpg"),
    ]}
    return {"media": {**media, **more}}


def gog_product(shots: tuple[str, ...], videos: tuple[str, ...] = ()) -> dict[str, Any]:
    def shot(h: str, i: int) -> dict[str, Any]:
        host = f"https://images-{1 + i % 4}.gog-statics.com"
        return {"image_id": h, "formatter_template_url": f"{host}/{h}_{{formatter}}.png", "formatted_images": [
            {"formatter_name": "ggvgl", "image_url": f"{host}/{h}_ggvgl.jpg"}]}

    return {"id": 1412601690, "title": "Diablo + Hellfire", "slug": "diablo", "game_type": "game",
            "screenshots": [shot(h, i) for i, h in enumerate(shots)],
            "videos": [{"video_url": u, "thumbnail_url": "https://x.example/t.jpg",
                        "provider": "youtube" if "youtube" in u else "wistia"} for u in videos]}


class Stores:
    """As lojas de mentira: guardam os pedidos e podem cair (`down`: host ou host + caminho)."""

    def __init__(self, *, gog: tuple[Any, ...] = (), steam: tuple[Any, ...] = (), apps: tuple[Any, ...] = (),
                 site: tuple[Any, ...] = (), products: dict[str, Any] | None = None,
                 wistia: dict[str, Any] | None = None, files: dict[str, Any] | None = None,
                 down: tuple[str, ...] = ()) -> None:
        self.gog, self.steam, self.site = list(gog), list(steam), list(site)
        self.apps = {str(a["steam_appid"]): a for a in apps}
        self.products, self.wistia, self.files = products or {}, wistia or {}, files or {}
        self.down = set(down)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host in self.down or f"{url.host}{url.path}" in self.down:
            return httpx.Response(503, text="Service Unavailable")
        if url.host == GOG_HOST:
            return httpx.Response(200, json={"pages": 1, "productCount": len(self.gog), "products": self.gog})
        if url.host == "api.gog.com":
            found = self.products.get(url.path.rsplit("/", 1)[-1])
            return httpx.Response(200 if found else 404, json=found or {"error": "Product not found"})
        if url.host == "fast.wistia.net":
            ident = url.path.rsplit("/", 1)[-1].removesuffix(".json")
            return httpx.Response(200, json=self.wistia.get(ident, {"error": True, "iframe": True}))
        if url.host == STEAM_HOST and url.path == "/api/storesearch/":
            return httpx.Response(200, json={"total": len(self.steam), "items": self.steam})
        if url.host == STEAM_HOST and url.path == "/search/results/":
            return httpx.Response(200, json={"desc": "", "items": self.site})
        if url.host == STEAM_HOST and url.path == "/api/appdetails":
            ident = url.params["appids"]
            app = self.apps.get(ident)
            if app == "limite":
                return httpx.Response(200, json=None)
            return httpx.Response(200, json={ident: {"success": True, "data": app} if app else {"success": False}})
        answer = self.files.get(str(url))
        if callable(answer):
            return answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, bytes):
            return httpx.Response(200, content=answer)
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def asked(self, host: str, path: str = "") -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host and r.url.path.startswith(path)]


def diablo_stores(**more: Any) -> Stores:
    """O que as lojas respondem de verdade para "Diablo"."""
    return Stores(**{
        "gog": (gog_item(1412601690, "Diablo + Hellfire"),
                gog_item(1158113613, "Diablo 1 HD Mod (Belzebub)", "2014.09.10", publishers=("Noktis",)),
                gog_item(1313680012, "The Triumphant Return of Diabolos", "2022.06.11", publishers=("Kagura Games",))),
        "steam": (steam_item(2344520, "Diablo® IV"), steam_item(2536520, "Diablo II: Resurrected – Infernal Edition"),
                  steam_item(3958690, "Diablo® IV: Lord of Hatred™"), steam_item(2626040, "Diablo® IV - Soundtrack"),
                  steam_item(4523200, "Diablo II: Resurrected - Original Soundtrack"),
                  steam_item(321620, "El Diablo Islands - Host"), steam_item(4803370, "Fonda del Diablo"),
                  steam_item(1945230, "Diablo The Abyss"), steam_item(999, "Diablo Bundle", "bundle")),
        "apps": (steam_app(2344520, "Diablo® IV", "Oct 17, 2023"),
                 steam_app(2536520, "Diablo II: Resurrected – Infernal Edition", "Feb 11, 2026"),
                 steam_app(3958690, "Diablo® IV: Lord of Hatred™", "Apr 27, 2026", "dlc"),
                 steam_app(1945230, "Diablo The Abyss", "Aug 22, 2023", publishers=("Friday Night",))),
        **more})


def one_steam(title: str, date: str, ident: int = 10, **more: Any) -> Stores:
    return Stores(steam=(steam_item(ident, title),), apps=(steam_app(ident, title, date, **more),))


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    """DNS falso: tudo resolve para um IP público, menos os nomes da tabela."""
    table: dict[str, list[str]] = {"interno.example.com": ["10.0.0.5"]}
    monkeypatch.setattr(safe_http, "resolve", lambda host: table.get(host, [PUBLIC_IP]))
    return table


def block(monkeypatch: pytest.MonkeyPatch) -> None:
    """Daqui em diante, qualquer pedido (mesmo pelo cliente falso) ou consulta de DNS derruba o teste."""

    def boom(*args, **kwargs):
        raise AssertionError("tocou a rede")

    monkeypatch.setattr(safe_http, "new_client", boom)
    monkeypatch.setattr(safe_http, "resolve", boom)
    monkeypatch.setattr(httpx.Client, "send", boom)


@pytest.fixture
def no_network(monkeypatch):
    block(monkeypatch)


def age(what: dict[str, str], by: timedelta) -> dict[str, Any]:
    """Envelhece uma resposta guardada."""
    store = ArtifactStore()
    key = hash_obj({**what, "v": gm.CACHE_VERSION})
    saved = store.lookup(gm.CACHE_KIND, key)
    assert saved is not None
    store.save(gm.CACHE_KIND, key, {**saved, "fetched_at": (datetime.now(UTC) - by).isoformat()})
    return saved


def titles(games: list[Game]) -> list[str]:
    return [g.title for g in games]


# --- o título casa com o nome ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("asked,title,expected", [
    # o próprio jogo: maiúscula, ®/™, acento, apóstrofo, artigo, hífen e numeral não contam
    ("Diablo", "Diablo", gm.SAME), ("the last of us part i", "The Last of Us™ Part I", gm.SAME),
    ("God of War Ragnarok", "God of War Ragnarök", gm.SAME), ("Pokemon Snap", "Pokémon™ Snap", gm.SAME),
    ("Baldurs Gate 3", "Baldur’s Gate 3", gm.SAME), ("Witcher 3", "The Witcher 3", gm.SAME),
    ("HalfLife 2", "Half-Life 2", gm.SAME), ("Diablo 2", "Diablo II", gm.SAME), ("Diablo II", "Diablo® 2", gm.SAME),
    ("Final Fantasy 7", "FINAL FANTASY VII", gm.SAME), ("Ratchet and Clank", "Ratchet & Clank", gm.SAME),
    ("Stalker Shadow of Chernobyl", "S.T.A.L.K.E.R.: Shadow of Chernobyl", gm.SAME),
    ("DOOM", "DOOM (2016)", gm.SAME), ("Star Wars Battlefront", "STAR WARS™ Battlefront (Classic, 2004)", gm.SAME),
    ("Warhammer 40k Rogue Trader", "Warhammer 40,000: Rogue Trader", gm.SAME), ("Garry's Mod", "Garry's Mod", gm.SAME),
    ("V Rising", "V Rising", gm.SAME), ("Diablo I", "Diablo", gm.SAME), ("Battlefield 1", "Battlefield™ 1", gm.SAME),
    # o mesmo jogo numa edição, com a marca na frente ou dito como "parte 1"
    ("Grand Theft Auto V", "Grand Theft Auto V Enhanced", gm.EDITION),
    ("GTA V", "Grand Theft Auto V Enhanced", gm.EDITION),
    ("GTA San Andreas", "Grand Theft Auto: San Andreas – The Definitive Edition", gm.EDITION),
    ("Diablo II", "Diablo II: Resurrected – Infernal Edition", gm.EDITION),
    ("Tomb Raider", "Tomb Raider GOTY", gm.EDITION), ("Deus Ex", "Deus Ex™ GOTY Edition", gm.EDITION),
    ("The Last of Us", "The Last of Us™ Part I", gm.EDITION), ("Doom", "The Ultimate DOOM", gm.EDITION),
    ("Civilization VI", "Sid Meier’s Civilization® VI", gm.EDITION),
    ("The Division 2", "Tom Clancy’s The Division® 2", gm.EDITION),
    ("Rise of the Tomb Raider", "Rise of the Tomb Raider: 20 Year Celebration", gm.EDITION),
    ("Disco Elysium", "Disco Elysium - The Final Cut", gm.EDITION),
    # com a expansão ou o par
    ("Diablo", "Diablo + Hellfire", gm.PLUS), ("Diablo 1", "Diablo + Hellfire", gm.PLUS),
    ("Doom", "DOOM + DOOM II", gm.PLUS), ("Doom 2", "DOOM + DOOM II", gm.PLUS),
    ("Tomb Raider", "Tomb Raider 1+2+3", gm.PLUS),
    # o subtítulo (ou o número) que faltava
    ("The Witcher 3", "The Witcher 3: Wild Hunt — Remastered", gm.NUMBERED_SUBTITLE),
    ("Ultima IV", "Ultima™ IV: Quest of the Avatar", gm.NUMBERED_SUBTITLE),
    ("Assassin's Creed Black Flag", "Assassin’s Creed® IV Black Flag™", gm.NO_NUMBER),
    ("The Elder Scrolls Skyrim", "The Elder Scrolls V: Skyrim Special Edition", gm.NO_NUMBER),
    ("Skyrim", "The Elder Scrolls V: Skyrim Special Edition", gm.AFTER_COLON),
    ("Persona 5", "Persona 5 Royal", gm.NUMBERED_EXTRA), ("Quake III", "Quake III Arena", gm.NUMBERED_EXTRA),
    ("Sekiro", "Sekiro™: Shadows Die Twice - GOTY Edition", gm.SUBTITLE),
    ("Fallout", "Fallout: New Vegas Ultimate Edition", gm.SUBTITLE),
    # outro da série
    ("God of War", "God of War Ragnarök", gm.EXTRA), ("Rogue", "Rogue Legacy", gm.EXTRA),
    ("Tomb Raider", "Shadow of the Tomb Raider: Definitive Edition", gm.FRANCHISE),
    ("Diablo", "Diablo® IV", gm.OTHER_NUMBER), ("Diablo 1", "Diablo IV", gm.OTHER_NUMBER),
    ("Diablo", "Diablo II: Resurrected – Infernal Edition", gm.OTHER_NUMBER),
    ("The Last of Us", "The Last of Us™ Part II Remastered", gm.OTHER_NUMBER), ("Doom", "DOOM 64", gm.OTHER_NUMBER),
    ("Battlefield 1", "Battlefield™ V", gm.OTHER_NUMBER), ("Spider-Man", "Marvel’s Spider-Man 2", gm.OTHER_NUMBER),
])  # fmt: skip
def test_title_matches_the_game(asked, title, expected):
    assert gm._relation(gm._parse(gm.expand_alias(asked)), gm._parse(title)) == expected


@pytest.mark.parametrize("asked,title", [
    # faltam palavras, ou elas só aparecem dentro de outras
    ("Diablo", "The Triumphant Return of Diabolos"), ("Diablo II", "Diablo + Hellfire"), ("Diablo II", "Diablo IV"),
    ("The Last of Us Part I", "The Last of Us™ Part II Remastered"), ("God of War", "Hermes: War of the Gods"),
    ("Grand Theft Auto V", "Grand Theft Auto IV: The Complete Edition"), ("", "Diablo"), ("Diablo", ""),
    # uma palavra só no meio de outro título não é a série
    ("Rogue", "Streets of Rogue"), ("Rogue", "Warhammer 40,000: Rogue Trader"), ("Diablo", "El Diablo Islands - Host"),
    ("Doom", "Hand of Doom"), ("Doom", "Akalabeth: World of Doom"),
    # DLC, trilha, demo, artbook, passe, pacote, mod e ferramenta
    ("Diablo IV", "Diablo® IV - Soundtrack"), ("Resident Evil 4", "Resident Evil 4 Original Soundtrack"),
    ("Doom", "DOOM: The Dark Ages Digital Artbook and Soundtrack"), ("Doom", "DOOM (2016) + OST Bundle"),
    ("Resident Evil 4", "Resident Evil 4 Chainsaw Demo"), ("Rogue", "Rogue: A Towerful TD Demo"),
    ("God of War Ragnarök", "God of War Ragnarök - Digital Deluxe Edition Upgrade"),
    ("Doom Eternal", "DOOM Eternal: The Ancient Gods Expansion Pack"), ("Deus Ex", "Deus Ex Bundle"),
    ("Deus Ex", "Deus Ex: Mankind Divided™ DLC - Season Pass"), ("Diablo", "Diablo 1 HD Mod (Belzebub)"),
    ("The Witcher 3", "The Witcher 3 REDkit"), ("Final Fantasy VII", "Piano Collections FINAL FANTASY VII"),
    ("Skyrim", "Skyrim Special Edition: Creation Kit"), ("Fallout", "Fallout Franchise Bundle"),
    # o "+" com outro jogo inteiro é pacote de outra coisa
    ("Fallout 4", "Fallout 4: Game of the Year Edition + The Elder Scrolls V: Skyrim Anniversary Edition"),
    ("Skyrim", "Fallout 4: Game of the Year Edition + The Elder Scrolls V: Skyrim Anniversary Edition"),
])  # fmt: skip
def test_title_is_something_else(asked, title):
    assert gm._relation(gm._parse(asked), gm._parse(title)) == 0.0


def test_many_games_in_a_pack_are_out_but_a_game_called_collection_stays():
    asked, title = gm._parse("Tomb Raider"), gm._parse("Tomb Raider Definitive Survivor Trilogy")
    assert gm._relation(asked, title, pack=True) == 0.0
    assert 0 < gm._relation(asked, title) < gm.SUBTITLE


def test_clean_title_and_aliases():
    assert gm.clean_title("Diablo® IV:  Lord of Hatred™ ") == "Diablo IV: Lord of Hatred"
    assert gm.clean_title("Doom &amp; Destiny\n(TM)") == "Doom & Destiny" and gm.clean_title(None) == ""
    assert gm.expand_alias("GTA V") == "Grand Theft Auto V" and gm.expand_alias("gta6") == "Grand Theft Auto 6"
    assert gm.expand_alias("GTA: Vice City") == "Grand Theft Auto: Vice City"
    assert gm.expand_alias("RDR2") == "Red Dead Redemption 2" and gm.expand_alias("Code Vein") == "Code Vein"


def test_score_with_the_year():
    assert gm._score(gm.SAME, 1996, 1996) == 1.0 and gm._score(gm.SAME, None, 2016) == 1.0
    assert 0.9 < gm._score(gm.SAME, 1996, 1997) < 1.0  # lançado na virada do ano
    for base in (gm.SAME, gm.EDITION, gm.PLUS, gm.NUMBERED_SUBTITLE, gm.SUBTITLE, gm.OTHER_NUMBER):
        assert gm._score(base, 1996, 1998) <= 0.5 and gm._score(base, 1996, 1994) <= 0.5
        assert gm._score(base, 1996, None) < gm._score(base, 1996, 1996) or base < gm.SUBTITLE
    assert gm._score(gm.PLUS, 1996, 1996) > gm.PLUS  # o ano certo confirma
    assert gm._score(gm.OTHER_NUMBER, 2000, 2000) == gm.OTHER_NUMBER  # mas não faz de outro jogo o certo
    # o que ainda vai sair não é de um ano que já passou
    assert gm._score(gm.SAME, 2004, None) == gm.UNKNOWN_YEAR and gm._score(gm.SAME, 2004, None, soon=True) == 0.5
    assert gm._score(gm.SAME, datetime.now(UTC).year, None, soon=True) == gm.UNKNOWN_YEAR


# --- busca -----------------------------------------------------------------------------------------------------------


def test_diablo_of_1996_is_not_one_of_its_sequels():
    stores = diablo_stores()
    games = gm.search("Diablo", year=1996, http=stores.client())
    first, *others = games
    assert first == Game("gog", "1412601690", "Diablo + Hellfire", 1996,
                         "https://www.gog.com/game/diablo_hellfire", BLIZZARD, first.score)
    assert first.score > 0.9
    assert titles(others) == ["Diablo The Abyss", "Diablo IV", "Diablo II: Resurrected – Infernal Edition"]
    assert all(g.score < 0.3 for g in others)  # outro número e outro ano: bem abaixo
    diablo2 = others[2]
    assert (diablo2.store, diablo2.id, diablo2.year) == ("steam", "2536520", 2026)
    assert diablo2.page_url == "https://store.steampowered.com/app/2536520" and diablo2.credit == BLIZZARD
    # sem o ano, o número sozinho separa
    by_title = {g.title: g.score for g in gm.search("Diablo", http=stores.client())}
    assert by_title["Diablo + Hellfire"] == gm.PLUS
    assert by_title["Diablo IV"] == by_title["Diablo II: Resurrected – Infernal Edition"] == gm.OTHER_NUMBER


def test_search_sends_only_the_name_with_the_generic_agent():
    stores = diablo_stores()
    http = safe_http.new_client()
    http._transport = httpx.MockTransport(stores)  # o cliente de verdade, sem rede
    gm.search("  Diablo®  (1996) ", http=http)
    http.close()
    for request in stores.requests:
        assert request.headers["user-agent"] == safe_http.MEDIA_USER_AGENT and "cookie" not in request.headers
        assert request.url.scheme == "https"
    (catalog,) = stores.asked(GOG_HOST)
    assert dict(catalog.url.params) == {
        "limit": "20", "query": "like:Diablo", "order": "desc:score", "productType": "in:game,pack",
        "countryCode": "US", "locale": "en-US", "currencyCode": "USD"}
    (found,) = stores.asked(STEAM_HOST, "/api/storesearch/")
    assert dict(found.url.params) == {"term": "Diablo", "cc": "us", "l": "english"}
    # só os títulos que servem são consultados (nada de trilha, pacote, "El Diablo" nem "Diabolos")
    asked = [r.url.params["appids"] for r in stores.asked(STEAM_HOST, "/api/appdetails")]
    assert asked == ["1945230", "2344520", "2536520", "3958690"]


def test_the_comma_does_not_split_the_gog_search():
    """No catálogo do GOG a vírgula separa duas buscas: "Warhammer 40,000" traria qualquer coisa com "Warhammer"."""
    stores = Stores(gog=(gog_item(1, "Warhammer 40,000: Space Marine", "2011.09.09"),))
    for name in ("Warhammer 40,000: Space Marine", "Warhammer 40k: Space Marine"):
        assert [g.score for g in gm.search(name, year=2011, http=stores.client())] == [1.0]
    gm.search("Pillars, of Eternity", http=stores.client())
    assert [r.url.params["query"] for r in stores.asked(GOG_HOST)] == [
        "like:Warhammer 40000: Space Marine", "like:Pillars of Eternity"]


def test_what_comes_in_parentheses_explains_the_name():
    for name, score in (("Doom (1993)", 0.5), ("Doom (jogo de 2016)", 1.0), ("Doom [PC]", 1.0), ("“Doom”", 1.0)):
        stores = one_steam("DOOM", "May 12, 2016")
        assert [(g.title, g.year, g.score) for g in gm.search(name, http=stores.client())] == [("DOOM", 2016, score)]
    assert gm.search("(2016)", http=Stores().client()) == []
    # o ano dito à parte vale mais que o do nome
    assert gm.search("Doom (1993)", year=2016, http=stores.client())[0].score == 1.0


def test_arabic_and_roman_numerals_are_the_same_search():
    stores = diablo_stores(gog=())
    roman = gm.search("Diablo II", http=stores.client())
    count = len(stores.requests)
    assert titles(roman) == ["Diablo II: Resurrected – Infernal Edition"] and roman[0].score == gm.EDITION
    assert gm.search("Diablo 2", http=stores.client()) == roman
    assert len(stores.requests) == count  # é a mesma busca guardada


def test_accents_and_marks_do_not_matter():
    for name in ("God of War Ragnarök", "God of War™ Ragnarok", "GOD OF WAR RAGNARÖK"):
        stores = one_steam("God of War Ragnarök", "Sep 19, 2024", publishers=("PlayStation Publishing LLC",))
        (game,) = gm.search(name, year=2024, http=stores.client())
        assert (game.title, game.score, game.credit) == ("God of War Ragnarök", 1.0, "PlayStation Publishing LLC")


def test_another_year_never_passes_the_cap():
    stores = Stores(steam=(steam_item(37, "DOOM"), steam_item(22, "DOOM + DOOM II"), steam_item(78, "DOOM Eternal")),
                    apps=(steam_app(37, "DOOM", "May 12, 2016"), steam_app(22, "DOOM + DOOM II", "Aug 3, 2007"),
                          steam_app(78, "DOOM Eternal", "Mar 19, 2020")),
                    gog=(gog_item(5, "DOOM (2016)", "2025.04.18"),))
    games = gm.search("Doom", year=1993, http=stores.client())
    assert all(g.score <= 0.5 for g in games)
    # o mesmo título de outro ano fica na faixa de 0,46 a 0,5; o outro jogo da série, bem abaixo
    assert {g.title for g in games if g.score >= 0.46} == {"DOOM", "DOOM (2016)", "DOOM + DOOM II"}
    assert {g.title: g.score for g in games}["DOOM Eternal"] < 0.3
    of_2016 = gm.search("Doom", year=2016, http=stores.client())
    assert [(g.store, g.title, g.year, g.score) for g in of_2016[:2]] == [
        ("steam", "DOOM", 2016, 1.0), ("gog", "DOOM (2016)", 2016, 1.0)]  # o ano do título vale mais que o da loja
    assert all(g.score <= 0.5 for g in of_2016[2:])


def test_year_of_the_title_tells_the_old_one_from_the_remake():
    stores = Stores(steam=(steam_item(2050650, "Resident Evil 4"), steam_item(254700, "Resident Evil 4 (2005)")),
                    apps=(steam_app(2050650, "Resident Evil 4", "Mar 23, 2023", publishers=("CAPCOM Co., Ltd.",)),
                          steam_app(254700, "Resident Evil 4 (2005)", "Feb 27, 2014", publishers=("Capcom",))))
    old = gm.search("Resident Evil 4", year=2005, http=stores.client())
    assert [(g.id, g.year, g.score) for g in old] == [("254700", 2005, 1.0), ("2050650", 2023, 0.5)]
    new = gm.search("Resident Evil 4", year=2023, http=stores.client())
    assert [(g.id, g.score) for g in new] == [("2050650", 1.0), ("254700", 0.5)]


def test_unknown_and_future_years():
    stores = Stores(gog=(gog_item(1, "Fable", None, publishers=("Xbox Game Studios",), state="coming-soon"),
                         gog_item(2, "Fable", "2004.09.14"), gog_item(3, "Fable", None)))
    games = gm.search("Fable", year=2004, http=stores.client())
    assert [(g.id, g.year, g.score) for g in games] == [("2", 2004, 1.0), ("3", None, 0.85), ("1", None, 0.5)]
    soon = one_steam("Hades III", "Coming soon", soon=True)
    (game,) = gm.search("Hades III", year=2020, http=soon.client())
    assert game.year is None and game.score == 0.5
    (dated,) = gm.search("Judas", http=one_steam("Judas", "Q4 2027", 11, soon=True).client())
    assert dated.year == 2027 and dated.score == 1.0


def test_with_the_game_itself_in_the_store_a_longer_title_is_another_game():
    stores = Stores(gog=(gog_item(1, "Fallout", "1997.09.30", kind="pack"),
                         gog_item(2, "Fallout: New Vegas", "2010.10.20"),
                         gog_item(3, "Fallout - New California", "2018.10.23"), gog_item(4, "Fallout 2", "1998.09.30")))
    games = gm.search("Fallout", http=stores.client())
    assert games[0].title == "Fallout" and games[0].score == 1.0  # no GOG o próprio jogo é um "pack"
    assert all(g.score < gm.SUBTITLE for g in games[1:])
    # o ano confirma: aí o subtítulo é o próprio jogo
    of_2010 = gm.search("Fallout", year=2010, http=stores.client())
    assert of_2010[0].title == "Fallout: New Vegas" and of_2010[0].score > 0.7
    # sem o próprio jogo na loja, o título mais longo serve
    alone = one_steam("Sekiro™: Shadows Die Twice - GOTY Edition", "Mar 21, 2019")
    assert [g.score for g in gm.search("Sekiro", http=alone.client())] == [gm.SUBTITLE]


def test_packs_of_several_games_dlc_and_other_kinds_are_out():
    stores = Stores(
        gog=(gog_item(1, "Tomb Raider GOTY", "2013.03.05"), gog_item(2, "Tomb Raider Trilogy", None, kind="pack"),
             gog_item(3, "Tomb Raider: Wallpapers", "2013.03.05", kind="extras"),
             gog_item(4, "Tomb Raider", None, kind="dlc"), {**gog_item(5, "Tomb Raider"), "slug": "../../etc"},
             {**gog_item(6, "Tomb Raider"), "id": "../6"}, "lixo", None),
        steam=(steam_item(7, "Tomb Raider", "sub"), steam_item(8, "Tomb Raider"), steam_item(9, "Tomb Raider"),
               steam_item(10, "Tomb Raider"), {"type": "app", "name": "Tomb Raider", "id": "x"}),
        apps=(steam_app(8, "Tomb Raider", kind="music"), steam_app(9, "Tomb Raider", kind="demo")))
    assert [(g.store, g.id) for g in gm.search("Tomb Raider", http=stores.client())] == [("gog", "1")]


def test_steam_site_search_finds_the_old_game_with_a_common_name():
    stores = Stores(steam=(steam_item(2186680, "Warhammer 40,000: Rogue Trader"),
                           steam_item(3228590, "Deadzone: Rogue"), steam_item(1253920, "Rogue Legacy 2")),
                    site=(site_item(1443430, "Rogue"), site_item(241600, "Rogue Legacy"),
                          site_item(2067920, "Rogue: Genesia"), site_item(983830, "ROGUE&trade;"),
                          {"name": "Rogue", "logo": "https://shared.akamai.steamstatic.com/bundles/77/x.jpg"}),
                    apps=(steam_app(1443430, "Rogue", "Oct 22, 2020", publishers=("Pixel Games UK",)),
                          steam_app(983830, "Rogue", "Oct 31, 2019"),
                          steam_app(3228590, "Deadzone: Rogue", "Mar 3, 2025"),
                          steam_app(1253920, "Rogue Legacy 2", "Apr 28, 2022")))
    games = gm.search("Rogue", http=stores.client())
    assert [(g.id, g.score) for g in games] == [
        ("1443430", 1.0), ("983830", 1.0), ("3228590", gm.RIVAL_CAP), ("1253920", gm.OTHER_NUMBER)]
    (site,) = stores.asked(STEAM_HOST, "/search/results/")
    assert site.url.params["category1"] == "998" and site.url.params["json"] == "1"
    # o título igual já veio na busca comum: a do site não é usada
    plain = one_steam("DOOM", "May 12, 2016")
    gm.search("Doom", http=plain.client())
    assert plain.asked(STEAM_HOST, "/search/results/") == []
    # a busca do site fora do ar não derruba a Steam
    quiet = Stores(steam=(steam_item(1, "Hades II"),), apps=(steam_app(1, "Hades II", "Sep 25, 2025"),),
                   down=(f"{STEAM_HOST}/search/results/", GOG_HOST))
    assert titles(gm.search("Hades", http=quiet.client())) == ["Hades II"]


def test_only_the_best_steam_titles_are_asked_about():
    items = tuple(steam_item(100 + i, f"Doom Story {i:03d}x") for i in range(9))
    apps = tuple(steam_app(100 + i, f"Doom Story {i:03d}x") for i in range(9))
    stores = Stores(steam=(*items, steam_item(1, "DOOM")), apps=(*apps, steam_app(1, "DOOM")))
    games = gm.search("Doom", http=stores.client())
    asked = [r.url.params["appids"] for r in stores.asked(STEAM_HOST, "/api/appdetails")]
    assert len(asked) == gm.STEAM_MAX_DETAILS and asked[0] == "1" and games[0].id == "1"
    many = Stores(gog=tuple(gog_item(i, f"Quake Story {i:03d}x") for i in range(1, 20)))
    assert len(gm.search("Quake", http=many.client())) == gm.MAX_GAMES


def test_the_title_written_like_the_request_wins_the_tie():
    stores = Stores(gog=(gog_item(1, "Mega Man 10", "2010.03.01"), gog_item(2, "Mega Man X", "1993.12.17")))
    assert titles(gm.search("Mega Man X", http=stores.client())) == ["Mega Man X", "Mega Man 10"]
    assert titles(gm.search("Mega Man 10", http=stores.client())) == ["Mega Man 10", "Mega Man X"]


def test_credit_is_the_publisher():
    stores = Stores(gog=(
        gog_item(1, "Rites of War", publishers=("GOG",), developers=("DreamForge",)),
        gog_item(2, "Rites of War II", publishers=(), developers=(" DreamForge ",)),
        gog_item(3, "Rites of War III", publishers=("Activision (Excluding Japan and Asia)", "FromSoftware")),
        gog_item(4, "Rites of War IV", publishers=(), developers=()),
        gog_item(5, "Rites of War V", publishers=("GOG",), developers=())))
    credit = {g.title: g.credit for g in gm.search("Rites of War", http=stores.client())}
    assert credit == {"Rites of War": "DreamForge", "Rites of War II": "DreamForge", "Rites of War III": "Activision",
                      "Rites of War IV": "", "Rites of War V": "GOG"}


def test_one_store_down_keeps_the_other():
    gog_down = gm.search("Diablo", year=1996, http=diablo_stores(down=(GOG_HOST,)).client())
    assert {g.store for g in gog_down} == {"steam"} and "Diablo IV" in titles(gog_down)
    steam_down = gm.search("Diablo 1", year=1996, http=diablo_stores(down=(STEAM_HOST,)).client())
    assert titles(steam_down) == ["Diablo + Hellfire"]
    with pytest.raises(GameMediaError, match="O GOG e a Steam não responderam agora."):
        gm.search("Outro jogo", http=diablo_stores(down=(GOG_HOST, STEAM_HOST)).client())

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.host == GOG_HOST:
            raise httpx.ConnectError("sem rede", request=request)
        return httpx.Response(200, text="<html>manutenção</html>")

    with pytest.raises(GameMediaError):
        gm.search("Quake", http=httpx.Client(transport=httpx.MockTransport(broken)))


def test_an_odd_answer_is_like_no_answer():
    for body in (None, [], {"products": None, "items": "x"}, {"products": {"0": 1}, "items": [1, None]}):
        with httpx.Client(transport=httpx.MockTransport(lambda r, b=body: httpx.Response(200, json=b))) as http:
            try:
                assert gm.search("Quake", http=http) == []
            except GameMediaError:
                assert not isinstance(body, dict)  # nem objeto é: conta como loja fora do ar
        ArtifactStore().forget(gm.CACHE_KIND, hash_obj({"op": "search", "q": "quake", "v": gm.CACHE_VERSION}))


def test_steam_limit_on_one_game_does_not_lose_the_others():
    stores = diablo_stores(gog=())
    stores.apps["2344520"] = "limite"  # a Steam responde `null` quando passa do limite de pedidos
    games = gm.search("Diablo", http=stores.client())
    assert "Diablo IV" not in titles(games) and "Diablo The Abyss" in titles(games)
    # ficou faltando: vale só uma hora, e a próxima tenta de novo (só o que faltou)
    age({"op": "search", "q": "diablo"}, timedelta(hours=2))
    stores.apps["2344520"] = steam_app(2344520, "Diablo® IV", "Oct 17, 2023")
    before = len(stores.asked(STEAM_HOST, "/api/appdetails"))
    assert "Diablo IV" in titles(gm.search("Diablo", http=stores.client()))
    new = [r.url.params["appids"] for r in stores.asked(STEAM_HOST, "/api/appdetails")[before:]]
    assert new == ["2344520"]


def test_search_is_remembered_for_a_day():
    stores = diablo_stores()
    first = gm.search("Diablo", year=1996, http=stores.client())
    count = len(stores.requests)
    assert gm.search("DIABLO®", year=1996, http=stores.client()) == first
    assert gm.search("Diablo", http=stores.client())[0].id == first[0].id  # outro ano: a mesma resposta, outra nota
    assert len(stores.requests) == count
    age({"op": "search", "q": "diablo"}, timedelta(hours=23))
    gm.search("Diablo", http=stores.client())
    assert len(stores.requests) == count
    age({"op": "search", "q": "diablo"}, timedelta(hours=25))
    gm.search("Diablo", http=stores.client())
    assert len(stores.requests) > count
    # nada achado também fica guardado
    empty = Stores()
    assert gm.search("Nada Disso", http=empty.client()) == []
    asked = len(empty.requests)
    assert gm.search("Nada Disso", http=empty.client()) == [] and len(empty.requests) == asked


def test_the_store_that_is_down_keeps_what_it_said_before():
    first = gm.search("Diablo", year=1996, http=diablo_stores().client())
    age({"op": "search", "q": "diablo"}, timedelta(days=2))
    again = gm.search("Diablo", year=1996, http=diablo_stores(down=(GOG_HOST,)).client())
    assert [g.id for g in again] == [g.id for g in first]
    saved = age({"op": "search", "q": "diablo"}, timedelta(hours=2))
    assert saved["sources"] == {"steam": "ok", "gog": "erro"}  # vale uma hora: já venceu
    stores = diablo_stores(down=(GOG_HOST, STEAM_HOST))
    assert gm.search("Diablo", year=1996, http=stores.client()) == again  # as duas fora: a guardada, mesmo vencida
    assert stores.requests


def test_search_offline(no_network):
    assert get_settings().offline
    with pytest.raises(GameMediaError, match="^Modo offline: "):
        gm.search("Diablo", year=1996)
    assert gm.search("   ") == [] and gm.search("®") == []


def test_search_offline_returns_what_is_remembered(monkeypatch):
    first = gm.search("Diablo", year=1996, http=diablo_stores().client())
    age({"op": "search", "q": "diablo"}, timedelta(days=400))
    block(monkeypatch)
    assert gm.search("Diablo", year=1996) == first  # vencida, mas sem rede é o que há


# --- material: GOG -------------------------------------------------------------------------------------------------


HASHES = tuple(hashlib.sha256(str(i).encode()).hexdigest() for i in range(3))


def test_gog_listing_takes_the_original_size_and_the_wistia_videos():
    product = gog_product((HASHES[0], HASHES[1], HASHES[0], HASHES[2]), (
        f"{WISTIA_PAGE}/fs7ijr7956", f"{WISTIA_PAGE}/fzl018hl1b",
        "https://www.youtube.com/embed/Pw-cWPHZgZo?wmode=opaque&rel=0", "https://x.example/embed/abc"))
    hellfire = wistia("Hellfire_gameplay_1.mp4", [wistia_asset("hd_mp4_video", 1280, 720, 8680204, "h720")],
                      duration=40.934)
    stores = Stores(products={"1412601690": product}, wistia={"fs7ijr7956": wistia(), "fzl018hl1b": hellfire})
    media = gm.listing(DIABLO, http=stores.client())
    assert media.game is DIABLO
    assert media.images == [GameImage(f"https://images.gog-statics.com/{h}.jpg") for h in HASHES]  # sem repetir
    assert [(v.title, v.kind, v.seconds, v.w, v.h, v.gameplay) for v in media.videos] == [
        ("Hellfire gameplay 1", "mp4", 40.934, 1280, 720, True),  # gameplay na frente
        ("diablo intro", "mp4", 110.761, 1920, 1080, False)]
    assert [v.url for v in media.videos] == [f"{WISTIA_CDN}/h720.mp4", f"{WISTIA_CDN}/p1080.mp4"]
    (asked,) = stores.asked("api.gog.com")
    assert dict(asked.url.params) == {"expand": "screenshots,videos", "locale": "en-US"}
    assert not [r for r in stores.requests if "youtube" in r.url.host or r.url.host == "x.example"]


def test_gog_videos_with_the_same_file_come_once():
    product = gog_product((HASHES[0],), (f"{WISTIA_PAGE}/aaaaaa1111", f"{WISTIA_PAGE}/bbbbbb2222"))
    stores = Stores(products={"1412601690": product},
                    wistia={"aaaaaa1111": wistia("a.mp4"), "bbbbbb2222": wistia("b.mp4")})
    assert [v.title for v in gm.listing(DIABLO, http=stores.client()).videos] == ["a"]


@pytest.mark.parametrize("assets,chosen", [
    (None, "p1080"),
    # acima de 120 MB não entra: o 720p
    ([wistia_asset("hd_mp4_video", 1920, 1080, 130_000_000, "grande"),
      wistia_asset("hd_mp4_video", 1280, 720, 60_000_000, "p720")], "p720"),
    # acima de 1080p não entra
    ([wistia_asset("hd_mp4_video", 3840, 2160, 90_000_000, "uhd"),
      wistia_asset("md_mp4_video", 960, 540, 7_000_000, "p540")], "p540"),
    # o original nunca (nem quando é MP4 pequeno); imagem, storyboard e HLS também não
    ([wistia_asset("original", 1920, 1080, 10_000_000, "orig", ext="mp4"),
      wistia_asset("still_image", 1920, 1080, 30_000, "still", ext="jpg"),
      wistia_asset("hls_video", 1920, 1080, 9_000_000, "hls", ext="m3u8")], None),
    # ainda processando, sem endereço https ou noutro codec
    ([wistia_asset("hd_mp4_video", 1920, 1080, 20_000_000, "a", status=1),
      wistia_asset("hd_mp4_video", 1920, 1080, 20_000_000, "b", url="http://embed-ssl.wistia.com/deliveries/b.bin"),
      wistia_asset("hd_mp4_video", 1920, 1080, 20_000_000, "c", codec="av1"),
      wistia_asset("hd_mp4_video", 1920, 1080, 0, "d"), wistia_asset("hd_mp4_video", 0, 0, 20_000_000, "e"),
      wistia_asset("iphone_video", 640, 360, 4_000_000, "p360")], "p360"),
    # vídeo em pé: 1080 no lado menor
    ([wistia_asset("hd_mp4_video", 1080, 1920, 20_000_000, "pe"),
      wistia_asset("hd_mp4_video", 720, 1280, 10_000_000, "pe720")], "pe"),
    # empate de tamanho: o de mais qualidade
    ([wistia_asset("hd_mp4_video", 1920, 1080, 20_000_000, "ruim"),
      wistia_asset("hd_mp4_video", 1920, 1080, 40_000_000, "bom")], "bom"),
])  # fmt: skip
def test_wistia_picks_the_best_mp4_up_to_1080p(assets, chosen):
    product = gog_product((), (f"{WISTIA_PAGE}/fs7ijr7956",))
    stores = Stores(products={"1412601690": product}, wistia={"fs7ijr7956": wistia(assets=assets)})
    urls = [v.url for v in gm.listing(DIABLO, http=stores.client()).videos]
    assert urls == ([f"{WISTIA_CDN}/{chosen}.mp4"] if chosen else [])


def test_wistia_media_that_does_not_open_is_skipped():
    links = tuple(f"{WISTIA_PAGE}/{i}" for i in ("sumiu00001", "audio00001", "caiu000001", "ok00000001"))
    stores = Stores(products={"1412601690": gog_product((HASHES[0],), links)},
                    down=("fast.wistia.net/embed/medias/caiu000001.json",),
                    wistia={"audio00001": wistia(type="Audio"), "ok00000001": wistia("ok.mp4")})
    media = gm.listing(DIABLO, http=stores.client())
    assert [v.title for v in media.videos] == ["ok"] and len(media.images) == 1
    # um vídeo não respondeu: a listagem vale só uma hora
    saved = age({"op": "listing", "store": "gog", "id": "1412601690"}, timedelta(hours=2))
    assert saved["sources"] == {"gog": "ok", "wistia": "erro"}
    stores.down.clear()
    stores.wistia["caiu000001"] = wistia("voltou.mp4", [wistia_asset("hd_mp4_video", 1280, 720, 9_000_000, "outro")])
    assert [v.title for v in gm.listing(DIABLO, http=stores.client()).videos] == ["voltou", "ok"]


def test_gog_game_without_media():
    stores = Stores(products={"1412601690": {"id": 1, "screenshots": None, "videos": {"link": "x"}}})
    media = gm.listing(DIABLO, http=stores.client())
    assert media.images == [] and media.videos == []


# --- material: Steam -----------------------------------------------------------------------------------------------


def steam_stores(*movies: dict[str, Any], **more: Any) -> Stores:
    shots = (f"{SHOTS}/ss_a.1920x1080.jpg?t=1774399170", f"{SHOTS}/ss_b.1920x1080.jpg?t=1774399170",
             f"{SHOTS}/ss_a.1920x1080.jpg?t=1", "http://shared.akamai.steamstatic.com/ss_c.jpg", "")
    return Stores(steam=(steam_item(2536520, "Diablo II: Resurrected"),), apps=(
        steam_app(2536520, "Diablo® II: Resurrected™", "Feb 11, 2026", screenshots=shots, movies=movies),), **more)


def test_steam_listing_drops_the_cache_buster_and_puts_gameplay_first():
    def at(name: str) -> str:
        return f"{TRAILERS}/{name}/hls_264_master.m3u8"

    stores = steam_stores(
        movie("Diablo® II – Accolades Trailer", at("a") + "?t=1"), movie("Cinematic Trailer", at("b") + "?t=1"),
        movie("Diablo® II: Resurrected™ – Gameplay Launch Trailer", at("c") + "?t=1"), movie("", at("d")),
        movie("022_CP_Gameplay_Trailer_EN_ESRB M_16x9_1080__", at("e")), movie("Developer Interview", at("f")),
        movie("Sem HLS", None), movie("Outro site", "https://cdn.example.com/hls_264_master.m3u8"),
        movie("Sem https", "http://video.akamai.steamstatic.com/x/hls_264_master.m3u8"),
        movie("Repetido", at("b") + "?t=2"))
    media = gm.listing(DIABLO2, http=stores.client())
    assert media.images == [GameImage(f"{SHOTS}/ss_a.1920x1080.jpg"), GameImage(f"{SHOTS}/ss_b.1920x1080.jpg")]
    assert [(v.title, v.url, v.kind, v.gameplay) for v in media.videos] == [
        ("Diablo II: Resurrected – Gameplay Launch Trailer", at("c"), "hls", True),
        ("022 CP Gameplay Trailer EN ESRB M 16x9 1080", at("e"), "hls", True),
        ("Cinematic Trailer", at("b"), "hls", False), ("trailer", at("d"), "hls", False),
        ("Diablo II – Accolades Trailer", at("a"), "hls", False), ("Developer Interview", at("f"), "hls", False)]


def test_steam_listing_uses_the_page_the_search_already_read():
    stores = steam_stores(movie("Launch Trailer"))
    (game,) = gm.search("Diablo II: Resurrected", http=stores.client())
    count = len(stores.requests)
    media = gm.listing(game, http=stores.client())
    assert len(media.images) == 2 and len(media.videos) == 1 and len(stores.requests) == count


@pytest.mark.parametrize("name,title", [
    ("diablo_intro.mp4", "diablo intro"), ("Hellfire_1.mp4", "Hellfire 1"),
    ("Launch Trailer (EN-US)", "Launch Trailer (EN-US)"),
    ("Diablo® II – Trailer.mov", "Diablo II – Trailer"), ("", "trailer"), ("  ", "trailer"), ("___", "trailer"),
])  # fmt: skip
def test_video_titles_are_readable_and_never_empty(name, title):
    assert gm.video_title(name) == title


def test_listing_is_remembered_and_offline_uses_it(monkeypatch):
    stores = steam_stores(movie("Launch Trailer"))
    first = gm.listing(DIABLO2, http=stores.client())
    count = len(stores.requests)
    # a nota é da busca, não da listagem: outro `Game` da mesma página usa a mesma resposta
    other = replace(DIABLO2, score=0.2)
    again = gm.listing(other, http=stores.client())
    assert len(stores.requests) == count and again.images == first.images and again.videos == first.videos
    assert again.game is other
    age({"op": "listing", "store": "steam", "id": "2536520"}, timedelta(days=30))
    block(monkeypatch)
    assert gm.listing(DIABLO2) == first
    with pytest.raises(GameMediaError, match="^Modo offline: "):
        gm.listing(DIABLO)  # este ainda não foi listado


def test_listing_failures_are_game_media_errors():
    with pytest.raises(GameMediaError, match=r"A loja não mostrou o material de Diablo \+ Hellfire: .*404"):
        gm.listing(DIABLO, http=Stores().client())
    with pytest.raises(GameMediaError, match="não respondeu|respondeu 503"):
        gm.listing(DIABLO2, http=Stores(down=(STEAM_HOST,)).client())
    for bad in (replace(DIABLO, store="epic"), replace(DIABLO, id="../x"), replace(DIABLO, id="")):
        with pytest.raises(GameMediaError, match="Não conheço a loja"):
            gm.listing(bad, http=Stores().client())
    # a loja caiu depois: vale a listagem guardada, mesmo vencida
    stores = steam_stores(movie("Launch Trailer"))
    first = gm.listing(DIABLO2, http=stores.client())
    for op in ("listing", "app"):
        age({"op": op, "store": "steam", "id": "2536520"}, timedelta(days=3))
    assert gm.listing(DIABLO2, http=Stores(down=(STEAM_HOST,)).client()) == first


# --- imagens ---------------------------------------------------------------------------------------------------------


IMAGE_URL = f"https://images.gog-statics.com/{HASHES[0]}.jpg"
IMAGE = GameImage(IMAGE_URL)


def picture(w: int = 1280, h: int = 720, fmt: str = "JPEG") -> bytes:
    buffer = io.BytesIO()
    Image.linear_gradient("L").resize((w, h)).convert("RGB").save(buffer, fmt)
    return buffer.getvalue()


def test_save_image_downloads_once(isolated_settings, monkeypatch):
    stores = Stores(files={IMAGE_URL: picture()})
    path = gm.save_image(DIABLO, IMAGE, http=stores.client())
    key = hashlib.sha256(IMAGE_URL.encode()).hexdigest()[:16]
    assert path == isolated_settings.data_dir / "library" / "game_media" / "gog-1412601690" / f"{key}.jpg"
    assert path.read_bytes() == picture()  # os bytes da loja, sem recomprimir
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # nada de temporário
    (request,) = stores.requests
    assert request.headers["user-agent"] == safe_http.MEDIA_USER_AGENT
    block(monkeypatch)
    assert gm.save_image(DIABLO, IMAGE, http=stores.client()) == path
    assert gm.save_image(DIABLO, IMAGE) == path  # e offline


@pytest.mark.parametrize("fmt,ext", [("PNG", ".png"), ("WEBP", ".webp"), ("JPEG", ".jpg")])
def test_the_extension_is_the_one_of_the_content(fmt, ext):
    path = gm.save_image(DIABLO, IMAGE, http=Stores(files={IMAGE_URL: picture(fmt=fmt)}).client())
    assert path.suffix == ext
    assert gm.save_image(DIABLO, IMAGE) == path


def test_small_images_are_refused():
    http = Stores(files={IMAGE_URL: picture(599, 337)}).client()
    with pytest.raises(GameMediaError, match=r"pequena demais \(599x337; mínimo 600 px"):
        gm.save_image(DIABLO, IMAGE, http=http)
    for size in ((600, 338), (338, 600)):  # o lado maior é que conta
        url = f"https://images.gog-statics.com/{size[0]}.jpg"
        path = gm.save_image(DIABLO, GameImage(url), http=Stores(files={url: picture(*size)}).client())
        with Image.open(path) as im:
            assert im.size == size


@pytest.mark.parametrize("content", [
    b"", b"<html><body>404</body></html>", b"\xff\xd8\xff\xe0 nada", picture()[:3000], picture(fmt="GIF"),
    picture(fmt="PNG")[:500], b"<svg xmlns='http://www.w3.org/2000/svg'/>",
])  # fmt: skip
def test_what_is_not_a_whole_image_is_refused(isolated_settings, content):
    with pytest.raises(GameMediaError, match="não devolveu uma imagem que o app lê"):
        gm.save_image(DIABLO, IMAGE, http=Stores(files={IMAGE_URL: content}).client())
    assert not (isolated_settings.library_dir / "game_media").exists()  # nada pela metade


def test_save_image_network_errors(isolated_settings):
    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    stores = Stores(files={IMAGE_URL: redirect})
    with pytest.raises(GameMediaError, match="Link não aceito"):
        gm.save_image(DIABLO, IMAGE, http=stores.client())
    assert [str(r.url) for r in stores.requests] == [IMAGE_URL]  # o destino interno nunca é pedido
    with pytest.raises(GameMediaError, match="respondeu 404"):
        gm.save_image(DIABLO, IMAGE, http=Stores().client())
    big = httpx.Response(200, headers={"content-length": "20000001"}, content=b"x")
    with pytest.raises(GameMediaError, match="passa de 20 MB"):
        gm.save_image(DIABLO, IMAGE, http=Stores(files={IMAGE_URL: big}).client())
    for url in ("file:///C:/Windows/win.ini", "http://127.0.0.1/x", "https://interno.example.com/x.jpg", "http://["):
        with pytest.raises(GameMediaError):
            gm.save_image(DIABLO, GameImage(url), http=Stores().client())
    broken = Stores(files={IMAGE_URL: httpx.Response(302, headers={"location": "https://["})})
    with pytest.raises(GameMediaError, match="Não consegui abrir o link"):
        gm.save_image(DIABLO, IMAGE, http=broken.client())


def test_save_image_offline_and_bad_game(no_network):
    with pytest.raises(GameMediaError, match="^Modo offline: "):
        gm.save_image(DIABLO, IMAGE)
    for bad in (replace(DIABLO, id="../../fora"), replace(DIABLO, store="..\\x"), replace(DIABLO, id="")):
        with pytest.raises(GameMediaError, match="Não conheço a loja"):
            gm.save_image(bad, IMAGE)


# --- vídeo em MP4 ----------------------------------------------------------------------------------------------------


MP4_URL = f"{WISTIA_CDN}/d7cf9e60897a1ead47479bb070eef5c01f340e59.mp4"
VIDEO = GameVideo(MP4_URL, "mp4", "diablo intro", 110.761, 1920, 1080)


class Feed(httpx.SyncByteStream):
    """Corpo entregue aos pedaços: conta quantos saíram e se a resposta foi fechada."""

    def __init__(self, chunks: list[bytes], fail: Exception | None = None) -> None:
        self.chunks, self.fail, self.sent, self.closed = chunks, fail, 0, False

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.sent += 1
            yield chunk
        if self.fail is not None:
            raise self.fail

    def close(self) -> None:
        self.closed = True


def mp4_stores(feed: Feed | bytes = MP4, url: str = MP4_URL, **headers: str) -> Stores:
    info = {"content-type": "video/mp4", **{k.replace("_", "-"): v for k, v in headers.items()}}
    body = feed if isinstance(feed, Feed) else Feed([feed[:700], feed[700:]])
    return Stores(files={url: lambda request: httpx.Response(200, headers=info, stream=body)})


def nothing_saved(url: str = MP4_URL) -> bool:
    return clips.cached_source(url) is None and not clips.source_dir(url).exists()


def test_save_video_streams_the_mp4_to_the_clip_sources(monkeypatch):
    stores = mp4_stores(content_length=str(len(MP4)))
    source = gm.save_video(DIABLO, VIDEO, http=stores.client())
    assert source.path == clips.source_dir(MP4_URL) / "video.mp4" and source.path.read_bytes() == MP4
    assert (source.title, source.uploader) == ("Diablo + Hellfire · diablo intro", BLIZZARD)
    assert clips.cached_source(MP4_URL) == source  # o resto do app acha pela chave do link
    assert sorted(p.name for p in source.path.parent.iterdir()) == ["title.txt", "uploader.txt", "video.mp4"]
    (request,) = stores.requests
    assert request.headers["user-agent"] == safe_http.MEDIA_USER_AGENT
    assert request.headers["accept-encoding"] == "identity" and "cookie" not in request.headers
    block(monkeypatch)
    assert gm.save_video(DIABLO, VIDEO, http=stores.client()) == source
    assert gm.save_video(DIABLO, VIDEO) == source  # e offline


def test_mp4_size_limit(monkeypatch):
    monkeypatch.setattr(gm, "VIDEO_MAX_BYTES", 5000)
    declared = mp4_stores(Feed([MP4]), content_length="5001")
    with pytest.raises(GameMediaError, match="passa de 160 MB"):
        gm.save_video(DIABLO, VIDEO, http=declared.client())
    feed = Feed([MP4[:2000], *[b"x" * 1000] * 50])  # sem tamanho declarado: para no meio
    with pytest.raises(GameMediaError, match="passa de 160 MB"):
        gm.save_video(DIABLO, VIDEO, http=mp4_stores(feed).client())
    assert feed.sent == 5 and feed.closed and nothing_saved()
    exact = Feed([MP4, b"x" * (5000 - len(MP4))])
    assert gm.save_video(DIABLO, VIDEO, http=mp4_stores(exact).client()).path.stat().st_size == 5000


def test_mp4_time_limit(monkeypatch):
    clock = iter(float(t) for t in range(0, 100_000, 50))
    monkeypatch.setattr(gm, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    feed = Feed([MP4, *[b"x" * 10] * 100])
    with pytest.raises(GameMediaError, match="demorou demais"):
        gm.save_video(DIABLO, VIDEO, http=mp4_stores(feed).client())
    assert feed.sent < 8 and feed.closed and nothing_saved()


def test_mp4_cancelled_in_the_middle():
    feed = Feed([MP4, *[b"x" * 1000] * 50])
    with pytest.raises(GameMediaCancelled, match="Download cancelado"):
        gm.save_video(DIABLO, VIDEO, http=mp4_stores(feed).client(), cancelled=lambda: feed.sent >= 3)
    assert feed.sent == 3 and feed.closed and nothing_saved()
    stores = mp4_stores()
    with pytest.raises(GameMediaError):  # cancelado antes de começar: nem pede
        gm.save_video(DIABLO, VIDEO, http=stores.client(), cancelled=lambda: True)
    assert stores.requests == [] and nothing_saved()


def test_mp4_redirects_are_checked_at_every_hop():
    final = "https://cdn2.example.com/v.mp4"
    stores = mp4_stores(url=final)
    stores.files[MP4_URL] = httpx.Response(302, headers={"location": "/outro/lugar.mp4"})
    stores.files["https://embed-ssl.wistia.com/outro/lugar.mp4"] = httpx.Response(301, headers={"location": final})
    assert gm.save_video(DIABLO, VIDEO, http=stores.client()).path.read_bytes() == MP4
    assert [str(r.url) for r in stores.requests] == [MP4_URL, "https://embed-ssl.wistia.com/outro/lugar.mp4", final]


@pytest.mark.parametrize("target", [
    "http://127.0.0.1/v.mp4", "http://169.254.169.254/latest/meta-data/", "https://interno.example.com/v.mp4",
    "file:///C:/Windows/win.ini", "http://localhost:8765/api/projects", "https://user:pw@example.com/v.mp4",
    "https://[",
])  # fmt: skip
def test_mp4_redirect_to_a_private_address_is_refused(target):
    stores = Stores(files={MP4_URL: httpx.Response(302, headers={"location": target})})
    with pytest.raises(GameMediaError, match="Link não aceito"):
        gm.save_video(DIABLO, VIDEO, http=stores.client())
    assert [str(r.url) for r in stores.requests] == [MP4_URL] and nothing_saved()  # o destino nunca é pedido


def test_mp4_redirect_loop_and_private_start():
    loop = Stores(files={MP4_URL: httpx.Response(302, headers={"location": MP4_URL})})
    with pytest.raises(GameMediaError, match="redireciona demais"):
        gm.save_video(DIABLO, VIDEO, http=loop.client())
    assert len(loop.requests) == safe_http.MAX_REDIRECTS + 1
    stores = Stores()
    with pytest.raises(GameMediaError, match="Link não aceito"):
        gm.save_video(DIABLO, replace(VIDEO, url="https://interno.example.com/v.mp4"), http=stores.client())
    assert stores.requests == []


def test_what_is_not_an_mp4_is_refused():
    html = Feed([b"<html><body>Not found</body></html>"] * 5)
    for stores, message in (
        (mp4_stores(Feed([b"<html>"]), content_type="text/html; charset=utf-8"), "não devolveu um vídeo"),
        (mp4_stores(html), "não devolveu um vídeo"),  # página de erro que se diz vídeo
        (mp4_stores(Feed([b"abc", b"defghijkl"])), "não devolveu um vídeo"),
        (mp4_stores(Feed([])), "não devolveu um vídeo"),
        (mp4_stores(content_encoding="gzip"), "não devolveu um vídeo"),  # bomba de descompressão
        (Stores(), "respondeu 404"), (Stores(files={MP4_URL: httpx.Response(302)}), "respondeu 302"),
        (Stores(down=("embed-ssl.wistia.com",)), "respondeu 503"),
    ):
        with pytest.raises(GameMediaError, match=message):
            gm.save_video(DIABLO, VIDEO, http=stores.client())
    assert html.sent == 1 and nothing_saved()  # nem baixa o resto
    octet = mp4_stores(content_type="application/octet-stream")  # o .bin do Wistia
    assert gm.save_video(DIABLO, VIDEO, http=octet.client()).path.read_bytes() == MP4


def test_mp4_network_drop():
    cut = Feed([MP4], httpx.RemoteProtocolError("peer closed connection without sending complete message body"))
    with pytest.raises(GameMediaError, match="a conexão com o site caiu"):
        gm.save_video(DIABLO, VIDEO, http=mp4_stores(cut).client())
    slow = Feed([MP4], httpx.ReadTimeout("parou"))
    with pytest.raises(GameMediaError, match="demorou demais"):
        gm.save_video(DIABLO, VIDEO, http=mp4_stores(slow).client())
    assert nothing_saved()


def test_save_video_offline(no_network):
    def runner(cmd, **kw):
        raise AssertionError("chamou o ffmpeg")

    hls = GameVideo(f"{TRAILERS}/hls_264_master.m3u8", "hls", "Launch Trailer")
    for video, extra in ((VIDEO, {}), (VIDEO, {"runner": runner}), (hls, {}), (hls, {"http": Stores().client()})):
        with pytest.raises(GameMediaError, match="^Modo offline: "):
            gm.save_video(DIABLO, video, **extra)
    with pytest.raises(GameMediaError, match="Este tipo de vídeo"):
        gm.save_video(DIABLO, replace(VIDEO, kind="webm"), http=Stores().client())


# --- vídeo em HLS ----------------------------------------------------------------------------------------------------


HLS_URL = f"{TRAILERS}/hls_264_master.m3u8"
TRAILER = GameVideo(HLS_URL, "hls", "Gameplay Launch Trailer", gameplay=True)


class Runner:
    """O ffmpeg de mentira: guarda o comando e escreve a saída."""

    def __init__(self, code: int = 0, data: bytes | None = MP4, error: Exception | None = None) -> None:
        self.code, self.data, self.error = code, data, error
        self.commands: list[list[str]] = []
        self.options: dict[str, Any] = {}

    def __call__(self, cmd: list[str], **options: Any) -> subprocess.CompletedProcess:
        self.commands.append(cmd)
        self.options = options
        if self.error is not None:
            raise self.error
        if self.data is not None:
            Path(cmd[-1]).write_bytes(self.data)
        return subprocess.CompletedProcess(cmd, self.code, stdout="", stderr="" if self.code == 0 else "erro do ffmpeg")

    @property
    def input(self) -> str:
        (cmd,) = self.commands
        assert cmd.count("-i") == 1
        return cmd[cmd.index("-i") + 1]


def hls_stores(playlist: str = MASTER, url: str = HLS_URL) -> Stores:
    info = {"content-type": "application/vnd.apple.mpegurl"}
    return Stores(files={url: lambda request: httpx.Response(200, headers=info, text=playlist)})


def test_hls_command_line():
    runner, stores = Runner(), hls_stores()
    source = gm.save_video(DIABLO2, TRAILER, http=stores.client(), runner=runner)
    assert source.path.read_bytes() == MP4 and clips.cached_source(HLS_URL) == source
    assert (source.title, source.uploader) == ("Diablo II: Resurrected · Gameplay Launch Trailer", BLIZZARD)
    assert sorted(p.name for p in source.path.parent.iterdir()) == ["title.txt", "uploader.txt", "video.mp4"]
    (cmd,) = runner.commands
    assert cmd[0] == get_settings().ffmpeg and runner.input == f"{TRAILERS}/hls_264_0_video.m3u8"  # a de 1080p

    def value(option: str) -> str:
        assert cmd.count(option) == 1
        return cmd[cmd.index(option) + 1]

    # antes da entrada: só https na rede (uma playlist hostil não lê arquivo do computador) e o User-Agent genérico
    before = cmd[: cmd.index("-i")]
    assert value("-protocol_whitelist") == "https,tls,tcp,crypto" and "-protocol_whitelist" in before
    assert value("-user_agent") == safe_http.MEDIA_USER_AGENT and "-user_agent" in before
    assert "-rw_timeout" in before and "-nostdin" in before
    # depois: cópia do vídeo, sem som, com os tetos de tempo e de tamanho
    assert value("-t") == "150" and cmd.index("-t") > cmd.index("-i")
    assert value("-c") == "copy" and value("-map") == "0:v:0" and "-an" in cmd
    assert value("-fs") == str(gm.VIDEO_MAX_BYTES)
    out = Path(cmd[-1])
    assert out.name == "video.mp4" and out.parent.parent == clips.source_dir(HLS_URL) and not out.parent.exists()
    assert runner.options["timeout"] == gm.VIDEO_WALL_S and runner.options["capture_output"] is True
    # já baixado: não roda o ffmpeg de novo
    assert gm.save_video(DIABLO2, TRAILER, http=stores.client(), runner=runner) == source and len(runner.commands) == 1


@pytest.mark.parametrize("lines,chosen", [
    # 4K fica de fora quando há 1080p; a ordem da playlist não importa
    (["RESOLUTION=3840x2160,BANDWIDTH=20000000 uhd.m3u8", "BANDWIDTH=900000,RESOLUTION=640x360 p360.m3u8",
      "BANDWIDTH=5800000,RESOLUTION=1920x1080 p1080.m3u8"], "p1080.m3u8"),
    # só maiores que 1080p: a menor delas
    (["BANDWIDTH=30000000,RESOLUTION=7680x4320 p4320.m3u8", "BANDWIDTH=20000000,RESOLUTION=3840x2160 p2160.m3u8"],
     "p2160.m3u8"),
    # mesmo tamanho: a de mais banda (a média não conta)
    (["AVERAGE-BANDWIDTH=9000000,BANDWIDTH=3000000,RESOLUTION=1920x1080 a.m3u8",
      "AVERAGE-BANDWIDTH=1000000,BANDWIDTH=6000000,RESOLUTION=1920x1080 b.m3u8"], "b.m3u8"),
    # em pé
    (["BANDWIDTH=3000000,RESOLUTION=720x1280 pe720.m3u8", "BANDWIDTH=6000000,RESOLUTION=1080x1920 pe1080.m3u8"],
     "pe1080.m3u8"),
    # noutra pasta do mesmo site
    (["BANDWIDTH=3000000,RESOLUTION=1280x720 /outra/v.m3u8"], "https://video.akamai.steamstatic.com/outra/v.m3u8"),
    # a melhor aponta para fora da Steam (ou para um arquivo): vale a melhor que é da Steam
    (["BANDWIDTH=9000000,RESOLUTION=1920x1080 https://evil.example.com/v.m3u8",
      "BANDWIDTH=8000000,RESOLUTION=1920x1080 file:///C:/Windows/win.ini",
      "BANDWIDTH=7000000,RESOLUTION=1920x1080 https://[",
      "BANDWIDTH=3000000,RESOLUTION=1280x720 p720.m3u8"], "p720.m3u8"),
])  # fmt: skip
def test_hls_picks_the_best_variant_up_to_1080p(lines, chosen):
    pairs = [line.rsplit(" ", 1) for line in lines]
    playlist = "#EXTM3U\n" + "".join(f"#EXT-X-STREAM-INF:{info}\n{uri}\n" for info, uri in pairs)
    runner = Runner()
    gm.save_video(DIABLO2, TRAILER, http=hls_stores(playlist).client(), runner=runner)
    assert runner.input == (chosen if chosen.startswith("https:") else f"{TRAILERS}/{chosen}")


def test_hls_playlist_of_the_video_itself_is_used_as_is():
    media = "\ufeff" + "\r\n".join(("#EXTM3U", "#EXT-X-TARGETDURATION:3", '#EXT-X-MAP:URI="init.m4s"', "#EXTINF:3",
                                     "chunk-1.m4s", "#EXT-X-ENDLIST", ""))
    runner = Runner()
    gm.save_video(DIABLO2, TRAILER, http=hls_stores(media).client(), runner=runner)
    assert runner.input == HLS_URL


def test_hls_refuses_a_playlist_that_leaves_steam():
    only_out = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1920x1080\nhttps://evil.example.com/v.m3u8\n"
    moved = Stores(files={HLS_URL: httpx.Response(302, headers={"location": "https://evil.example.com/m.m3u8"}),
                          "https://evil.example.com/m.m3u8": MASTER.encode()})
    page = hls_stores("<html>fora do ar</html>")
    for stores, message in ((hls_stores(only_out), "só entra direto da Steam"), (moved, "só entra direto da Steam"),
                            (page, "não devolveu um vídeo"), (Stores(), "respondeu 404"),
                            (Stores(down=("video.akamai.steamstatic.com",)), "respondeu 503")):
        runner = Runner()
        with pytest.raises(GameMediaError, match=message):
            gm.save_video(DIABLO2, TRAILER, http=stores.client(), runner=runner)
        assert runner.commands == [] and nothing_saved(HLS_URL)


@pytest.mark.parametrize("url", [
    "http://video.akamai.steamstatic.com/a/hls_264_master.m3u8", "https://cdn.example.com/a/hls_264_master.m3u8",
    "https://evilsteamstatic.com/a.m3u8", "https://steamstatic.com.evil.example.com/a.m3u8",
    "https://video.steamstatic.com@evil.example.com/a.m3u8", "https://evil.example.com/steamstatic.com/a.m3u8",
    "https://evil.example.com/a.m3u8#.steamstatic.com", "https://evil.example.com\\.steamstatic.com/a.m3u8",
    "https://video.akamai.steamstatic.com:8443/a.m3u8", "https://video.akamai.steamstatic.com:porta/a.m3u8",
    "https://127.0.0.1/a.m3u8", "https://[::1]/a.m3u8", "file:///C:/Windows/win.ini", "concat:a.m3u8|b.m3u8",
    "subfile,,start,0,end,0,,:C:/Windows/win.ini", "C:/Windows/win.ini", "", "https://", "-protocol_whitelist",
])  # fmt: skip
def test_hls_only_from_steam_over_https(url):
    runner, stores = Runner(), Stores()
    with pytest.raises(GameMediaError):
        gm.save_video(DIABLO2, replace(TRAILER, url=url), http=stores.client(), runner=runner)
    assert runner.commands == [] and stores.requests == []


def test_hls_host_is_checked_like_any_link(dns):
    """Nem o domínio da Steam passa se ele (ou a variante) resolve para dentro da rede ou vem com usuário e senha."""
    dns["video.akamai.steamstatic.com"] = ["10.0.0.7"]
    for url in (HLS_URL, "https://user:pw@cdn.steamstatic.com/a.m3u8"):
        runner, stores = Runner(), Stores()
        with pytest.raises(GameMediaError, match="Link não aceito"):
            gm.save_video(DIABLO2, replace(TRAILER, url=url), http=stores.client(), runner=runner)
        assert runner.commands == [] and stores.requests == []
    dns["video.akamai.steamstatic.com"] = [PUBLIC_IP]
    dns["interno.steamstatic.com"] = ["192.168.0.9"]
    inside = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=1920x1080\nhttps://interno.steamstatic.com/v.m3u8\n"
    runner = Runner()
    with pytest.raises(GameMediaError, match="Link não aceito"):
        gm.save_video(DIABLO2, TRAILER, http=hls_stores(inside).client(), runner=runner)
    assert runner.commands == []


def test_hls_failures_leave_nothing_behind():
    for runner, message in (
        (Runner(code=1), "O ffmpeg não conseguiu baixar"), (Runner(code=1, data=None), "O ffmpeg não conseguiu baixar"),
        (Runner(data=None), "O ffmpeg não conseguiu baixar"), (Runner(data=b""), "O ffmpeg não conseguiu baixar"),
        (Runner(error=subprocess.TimeoutExpired("ffmpeg", 240)), "demorou demais"),
    ):
        with pytest.raises(GameMediaError, match=message):
            gm.save_video(DIABLO2, TRAILER, http=hls_stores().client(), runner=runner)
        assert len(runner.commands) == 1 and nothing_saved(HLS_URL)


def test_hls_cancelled():
    runner, stores = Runner(), hls_stores()
    with pytest.raises(GameMediaCancelled):  # durante a leitura da playlist: o ffmpeg nem começa
        gm.save_video(DIABLO2, TRAILER, http=stores.client(), runner=runner, cancelled=lambda: bool(stores.requests))
    assert runner.commands == []
    with pytest.raises(GameMediaCancelled):  # durante o ffmpeg: o que ele baixou não entra
        gm.save_video(DIABLO2, TRAILER, http=hls_stores().client(), runner=runner,
                      cancelled=lambda: bool(runner.commands))
    assert nothing_saved(HLS_URL)


def test_hls_offline_with_a_runner_reads_no_playlist(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("tocou a rede")

    monkeypatch.setattr(safe_http, "new_client", boom)
    runner = Runner()
    gm.save_video(DIABLO2, TRAILER, runner=runner)
    assert runner.input == HLS_URL


def test_without_a_runner_the_hls_goes_to_the_real_ffmpeg(monkeypatch):
    seen: list[tuple[list[str], float]] = []

    def fake(cmd, *, timeout, stop):
        seen.append((cmd, timeout))
        Path(cmd[-1]).write_bytes(MP4)
        return 0, ""

    monkeypatch.setattr(get_settings(), "offline", False)
    monkeypatch.setattr(safe_http, "new_client", hls_stores().client)
    monkeypatch.setattr(gm, "_run_ffmpeg", fake)
    assert gm.save_video(DIABLO2, TRAILER).path.read_bytes() == MP4
    ((cmd, timeout),) = seen
    assert cmd[cmd.index("-i") + 1].endswith("hls_264_0_video.m3u8") and timeout == gm.VIDEO_WALL_S


def test_run_ffmpeg_watches_the_cancel_and_the_clock(monkeypatch):
    """O processo de verdade (o Python no lugar do ffmpeg): para na hora, sem esperar o fim."""
    monkeypatch.setattr(gm, "POLL_S", 0.02)
    sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
    asked: list[int] = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) >= 3

    with pytest.raises(GameMediaCancelled):
        gm._run_ffmpeg(sleeper, timeout=50, stop=stop)
    assert len(asked) == 3
    with pytest.raises(GameMediaError, match="demorou demais"):
        gm._run_ffmpeg(sleeper, timeout=0.05, stop=lambda: False)
    fail = [sys.executable, "-c", "import sys; sys.stderr.write('x' * 200000); sys.exit(3)"]
    code, err = gm._run_ffmpeg(fail, timeout=50, stop=lambda: False)
    assert code == 3 and len(err) == 200000  # a saída de erro grande não trava o processo
    with pytest.raises(GameMediaError, match="Não consegui abrir o ffmpeg"):
        gm._run_ffmpeg([str(Path(sys.executable).with_name("nao-existe-ffmpeg"))], timeout=1, stop=lambda: False)


def test_errors_are_plain_portuguese():
    assert issubclass(GameMediaCancelled, GameMediaError) and issubclass(GameMediaError, RuntimeError)
    assert str(GameMediaCancelled()) == "Download cancelado."
    assert gm.TOO_BIG == "O vídeo passa de 160 MB."
    # o que vai para o cache é JSON puro
    stores = steam_stores(movie("Launch Trailer"))
    gm.search("Diablo II: Resurrected", http=stores.client())
    key = hash_obj({"op": "search", "q": "diablo 2 resurrected", "v": gm.CACHE_VERSION})
    saved = ArtifactStore().lookup(gm.CACHE_KIND, key)
    assert saved is not None and saved["files"] == [] and json.loads(json.dumps(saved)) == saved
    query = parse_qs(urlsplit(str(stores.asked(GOG_HOST)[0].url)).query)["query"]
    assert query == ["like:Diablo II: Resurrected"]

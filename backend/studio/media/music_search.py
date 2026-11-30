"""Músicas livres para a trilha: busca no Openverse por clima e baixa para a biblioteca (`library/music/_livre/`).

Só duas licenças entram, as que deixam usar a faixa num vídeo monetizado sem amarrar o vídeo: CC0 e CC BY. BY-SA
obrigaria o vídeo inteiro a sair em BY-SA; NC proíbe monetizar; ND proíbe cortar, repetir e mixar. A faixa CC BY leva
crédito na descrição (`publish/credits.py`, pelo `music.credits` que o build grava).

A busca roda algumas palavras por clima (`MOOD_SEARCHES`) e fica com o que serve de trilha de fundo: instrumental (voz
cantada briga com a narração), entre 1 e 10 min, sem cover, remix nem paródia (direitos de terceiros), com palavras do
clima nas tags, nos gêneros ou no título e sem as que brigam com ele. Cada faixa baixada é medida antes de entrar
(`analyze`): drone sem nada acima de 3 kHz (o mesmo que a trilha procedural, que ninguém ouve como música) ou começo
quase mudo ficam de fora e vão para `_livre/.rejeitadas.json` (não são baixadas de novo). As que entram vão para
`_livre/<clima>/<título>-<id>.mp3`, com um `.json` ao lado: título, autor, licença, link da licença, página de origem e
fonte (`music_library.track_credit` lê esse arquivo).

Quem chama: o job `music_search` (botão em Configurações › Biblioteca de músicas, `POST /api/library/music/search`) e o
build, antes da trilha (`ensure_mood`: clima sem nenhuma faixa nova na biblioteca). Rede: a API do Openverse com o
User-Agent genérico do app (nada do usuário) e o download pelo `safe_http` (só site público, tamanho e tempo
limitados; fonte do Wikimedia fica de fora porque lá o pedido levaria o contato do usuário). Offline (e nos testes, sem
`http`), nada sai do computador.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from studio.config import get_settings
from studio.media import music_library, safe_http
from studio.media.audio import MOODS, mood_key
from studio.media.ffmpeg import duration_of
from studio.media.safe_http import MEDIA_USER_AGENT, FetchError

log = logging.getLogger(__name__)

OPENVERSE_AUDIO_API = "https://api.openverse.org/v1/audio/"
LICENSES = ("cc0", "by")
"""As únicas licenças aceitas (código do Openverse)."""
PAGE_SIZE = 20
"""O máximo por página do Openverse sem chave."""
MIN_S, MAX_S = 60.0, 600.0
"""Duração aceita: curta demais repete a emenda a cada minuto; longa demais é download grande à toa."""
MAX_BYTES = 30_000_000
DEFAULT_PER_MOOD = 4
"""Faixas livres por clima: a janela de repetição do canal é 3 vídeos, então sempre sobra uma nova."""
MAX_PER_MOOD = 12
EXTRA_PER_MOOD = 2
"""Quantas a mais o build baixa quando todas as do clima já tocaram nos últimos vídeos do canal."""
PER_AUTHOR = 2
"""Teto de faixas do mesmo autor por clima (variedade)."""
ENSURE_BUDGET_S = 150.0
"""Tempo máximo que o build espera pelas músicas livres de um clima."""
RETRY_AFTER_S = 1800.0
"""Depois de uma busca sem nenhuma faixa nova, o build só tenta o mesmo clima de novo depois disto."""
DOWNLOAD_WALL_S = 120.0
API_TIMEOUT = httpx.Timeout(15.0, connect=6.0)
ACCEPT_AUDIO = "audio/mpeg,audio/ogg,audio/flac,audio/*;q=0.9,application/octet-stream;q=0.5"
_AUDIO_TYPES = ("audio/", "application/ogg", "application/octet-stream", "binary/octet-stream")
FILETYPES = {"mp3": ".mp3", "mp32": ".mp3", "ogg": ".ogg", "oga": ".ogg", "opus": ".opus", "flac": ".flac",
             "wav": ".wav"}
"""Formato do Openverse → extensão do arquivo (o "mp32" do Jamendo é mp3)."""
REJECTED_FILE = ".rejeitadas.json"
_PROVIDERS = {"jamendo": "Jamendo", "freesound": "Freesound", "ccmixter": "ccMixter"}
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# --- medida da faixa baixada ----------------------------------------------------------------------
ANALYZE_S = 60.0
"""Trecho medido: o começo (o Short ouve só ele; o vídeo longo ouve ele primeiro)."""
ANALYZE_SR = 22050
HF_CUTOFF_HZ = 3000.0
HF_BLOCK_S = 2.0
MIN_HF_DB = -30.0
"""Parte mínima da energia acima de 3 kHz (dB, mediana dos blocos de 2 s do começo): sem ela a trilha fica toda na
banda da voz, some sob a narração e soa como zumbido. A procedural sombria fica entre -82 e -93 e um drone grave de
verdade em -58 (ninguém ouve como música); piano escuro e trailer sombrio entre -42 e -31; cordas, piano claro,
violão e batida entre -28 e -5. A mediana (não a energia somada) pega a faixa que só abre depois de um minuto."""
MIN_HEAD_DB = -20.0
"""Volume dos primeiros 8 s contra a mediana do trecho: abaixo disto o começo é quase mudo (o Short fica sem música
no gancho)."""


class MusicSearchError(Exception):
    """Falha da busca ou do download (mensagem em português em `args[0]`)."""


@dataclass(frozen=True)
class MoodSearch:
    queries: tuple[str, ...]
    """Buscas no Openverse (uma ou duas palavras: várias palavras viram "e", e a busca esvazia)."""
    good: frozenset[str]
    """Palavras das tags, dos gêneros ou do título que casam com o clima (pelo menos uma é exigida)."""
    bad: frozenset[str]
    """Palavras que brigam com o clima: a faixa sai."""


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_DARK_BAD = _words("happy funny comedy fun party dance edm house children kids christmas love summer pop country "
                   "reggae disco upbeat lounge beach")
_LIGHT_BAD = _words("dark horror scary creepy darkambient drone sinister ominous psytrance dubstep")
MOOD_SEARCHES: dict[str, MoodSearch] = {
    "horror": MoodSearch(
        ("horror", "creepy", "scary", "halloween", "haunted"),
        _words("horror creepy scary halloween haunted eerie sinister darkambient dark gothic filmscore soundscape "
               "suspense ambient"),
        _DARK_BAD | _words("rock jazz folk"),
    ),
    "drone": MoodSearch(
        ("dark ambient", "drone", "ominous", "atmospheric", "darkambient"),
        _words("drone drones darkambient dark ambient atmospheric soundscape ominous space filmscore eerie "
               "cinematic"),
        _DARK_BAD | _words("rock jazz folk speed_high speed_veryhigh"),
    ),
    "tension": MoodSearch(
        ("suspense", "tension", "thriller", "dramatic", "crime"),
        _words("suspense tension thriller dramatic dark crime filmscore trailer cinematic action intense"),
        _DARK_BAD | _words("folk jazz rock"),
    ),
    "mystery": MoodSearch(
        ("mystery", "investigation", "detective", "noir", "enigmatic"),
        _words("mystery mysterious noir detective investigation enigmatic dark ambient filmscore atmospheric "
               "suspense piano strange"),
        _DARK_BAD | _words("rock folk"),
    ),
    "epic": MoodSearch(
        ("epic", "cinematic", "trailer", "orchestral", "heroic"),
        _words("epic cinematic trailer orchestra orchestral filmscore heroic dramatic epicdrums symphonic battle "
               "adventure"),
        _words("funny comedy children kids lounge house techno dance pop country reggae chillout lofi relaxing "
               "christmas"),
    ),
    "calm": MoodSearch(
        ("calm", "peaceful", "relaxing", "piano", "meditation"),
        _words("calm calming calmness peaceful relaxing relax soft gentle piano harp ambient newage meditative "
               "meditation serene"),
        _words("techno house dance edm trance rock energetic speed_veryhigh dark horror scary party dubstep "
               "drumnbass psytrance"),
    ),
    "upbeat": MoodSearch(
        ("upbeat", "happy", "energetic", "fun", "positive"),
        _words("upbeat happy energetic fun positive groovy funk funky summer commercial bright optimistic"),
        _LIGHT_BAD | _words("sad melancholic meditative speed_verylow"),
    ),
    "inspiring": MoodSearch(
        ("inspiring", "uplifting", "motivational", "hopeful", "emotional"),
        _words("inspiring inspirational uplifting motivational motivation hopeful emotional cinematic piano strings "
               "filmscore corporate positive"),
        _LIGHT_BAD | _words("techno hardcore comedy funny"),
    ),
    "corporate": MoodSearch(
        ("corporate", "business", "technology", "commercial", "presentation"),
        _words("corporate business technology commercial advertising positive upbeat happy motivational inspiring "
               "presentation modern"),
        _LIGHT_BAD | _words("sad melancholic"),
    ),
    "playful": MoodSearch(
        ("playful", "quirky", "funny", "whimsical", "comedy"),
        _words("playful quirky funny whimsical comedy fun happy children pizzicato ukulele marimba cartoon silly "
               "cheerful"),
        _LIGHT_BAD | _words("sad melancholic techno trance rock"),
    ),
    "lofi": MoodSearch(
        ("lofi", "chill", "chillout", "lounge", "downtempo", "chillhop"),
        _words("lofi chill chillout chillhop downtempo lounge jazz jazzy triphop beats mellow relaxing study"),
        _LIGHT_BAD | _words("rock techno trance dance edm orchestra epic"),
    ),
    "pulse": MoodSearch(
        ("pulse", "heartbeat", "electronic", "synthesizer", "minimal"),
        _words("pulse pulsing heartbeat electronic synthesizer synth synthwave minimal ambient atmospheric "
               "technology darkambient filmscore futuristic space"),
        _words("funny comedy children kids rock pop country reggae folk jazz lounge christmas party"),
    ),
    "neutral": MoodSearch(
        ("documentary", "ambient", "background", "atmospheric", "soft"),
        _words("documentary ambient background atmospheric soft piano newage filmscore peaceful cinematic gentle "
               "light"),
        _LIGHT_BAD | _words("techno house dance edm trance funny comedy rock"),
    ),
}
assert set(MOOD_SEARCHES) == set(MOODS)

_VOCAL = _words("vocal vocals male female singer singing singersongwriter rap hiphop rnbhiphop trap choir acapella "
                "spokenword speech lyrics voice")
"""Tags/gêneros de faixa cantada ou falada (mesmo com a tag "instrumental" junto, o Jamendo às vezes erra)."""
_BLOCKED = _words("cover covers tribute parody karaoke remix mashup arrangement metal punk grunge hardcore gabber "
                  "speedcore noise christmas xmas")
"""Direitos de terceiros (cover, remix, arranjo de obra alheia) e gêneros que não servem de fundo para narração."""
_TITLE_BLOCKED = re.compile(
    r"\b(feat|ft|featuring|remix|cover|karaoke|vocals?|vocoder|acapella|cappella|stems?|sfx|mashup|parody|tribute"
    # o título vai para a descrição do vídeo (crédito): palavrão e droga ficam de fora
    r"|f+u+c*k+\w*|shit\w*|bitch\w*|sex|sexy|porn\w*|nazi\w*|weed|cocaine|drugs?)\b", re.I)


@dataclass
class FreeTrack:
    """Um resultado da busca que passou nos filtros, pronto para baixar."""

    id: str
    title: str
    author: str
    author_url: str
    license: str
    """"CC0" ou "CC BY 3.0"."""
    license_code: str
    license_url: str
    page_url: str
    download_url: str
    provider: str
    duration_s: float
    ext: str
    tags: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    attribution: str = ""
    score: float = 0.0
    query: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --- texto e licença ------------------------------------------------------------------------------------------


def _clean(text: Any, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _slug(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")


def _tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9_]+", text.lower()) if t}


def _hits(words: Iterable[str], tokens: Iterable[str]) -> set[str]:
    """As palavras que aparecem nos tokens: igual a um deles ou, com 4 letras ou mais, dentro de um ("darkambient" tem
    "dark"; "lowfemalevocals" tem "vocal")."""
    tokens = list(tokens)
    return {w for w in words if any(t == w or (len(w) >= 4 and w in t) for t in tokens)}


def license_name(code: str, version: str = "") -> str:
    code = (code or "").lower().strip()
    if code == "cc0":
        return "CC0"
    return f"CC {code.upper()} {version}".strip() if code else ""


def license_url_for(code: str, version: str = "") -> str:
    code = (code or "").lower().strip()
    if code == "cc0":
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    if code == "by":
        return f"https://creativecommons.org/licenses/by/{version or '4.0'}/"
    return ""


def _mood(mood: str | None) -> str:
    """A chave do clima (`MOODS`), aceitando a própria chave ou qualquer texto que `mood_key` entenda."""
    return mood if mood in MOODS else mood_key(mood)


def _score(spec: MoodSearch, tags: list[str], genres: list[str], title: str, duration: float) -> float | None:
    """Pontos da faixa para o clima, ou None quando ela não serve (cantada, cover, gênero que briga com o clima)."""
    labels = [*tags, *genres]
    if "instrumental" not in tags:
        return None  # sem a tag não dá para saber se é cantada
    if _hits(_VOCAL, labels) or _hits(_BLOCKED, labels) or _TITLE_BLOCKED.search(title):
        return None
    title_tokens = _tokens(title)
    if _hits(spec.bad, labels) or spec.bad & title_tokens:
        return None
    good = _hits(spec.good, [*labels, *title_tokens])
    if not good:
        return None
    score = 2.0 * min(len(good), 4)
    if 90 <= duration <= 360:
        score += 1
    elif duration > 420:
        score -= 1
    return score


def parse_item(item: Any, mood: str, query: str = "") -> FreeTrack | None:
    """Um resultado do Openverse → `FreeTrack` (None quando a licença, o formato, a duração ou o conteúdo não servem)."""
    if not isinstance(item, dict):
        return None
    ident = str(item.get("id") or "")
    url = str(item.get("url") or "")
    if not _UUID_RE.match(ident) or not url.startswith(("https://", "http://")):
        return None
    code = str(item.get("license") or "").lower().strip()
    if code not in LICENSES:
        return None
    if item.get("mature") or str(item.get("category") or "music").lower() != "music":
        return None
    source = str(item.get("source") or item.get("provider") or "").lower()
    if "wikimedia" in source or safe_http.is_wikimedia(url):
        return None  # o download do Wikimedia levaria o contato do usuário no User-Agent
    ext = FILETYPES.get(str(item.get("filetype") or "").lower().strip())
    if ext is None:
        return None
    try:
        duration = float(item.get("duration") or 0) / 1000.0
    except (TypeError, ValueError):
        return None
    if not MIN_S <= duration <= MAX_S:
        return None
    tags = [_clean(t.get("name"), 60).lower() for t in item.get("tags") or [] if isinstance(t, dict) and t.get("name")]
    genres = [_clean(g, 60).lower() for g in item.get("genres") or [] if isinstance(g, str) and g.strip()]
    title = _clean(item.get("title")) or "Sem título"
    score = _score(MOOD_SEARCHES[_mood(mood)], tags, genres, title, duration)
    if score is None:
        return None
    version = _clean(item.get("license_version"), 10)
    license_url = str(item.get("license_url") or "").strip()
    if not license_url.startswith("https://creativecommons.org/"):
        license_url = license_url_for(code, version)
    return FreeTrack(
        id=ident, title=title, author=_clean(item.get("creator"), 120), author_url=str(item.get("creator_url") or ""),
        license=license_name(code, version), license_code=code, license_url=license_url,
        page_url=str(item.get("foreign_landing_url") or ""), download_url=url,
        provider=_PROVIDERS.get(source, source.replace("_", " ").title()), duration_s=round(duration, 1), ext=ext,
        tags=tags, genres=genres, attribution=_clean(item.get("attribution"), 500), score=score, query=query)


# --- busca ----------------------------------------------------------------------------------------------------


def api_client(timeout: httpx.Timeout = API_TIMEOUT) -> httpx.Client:
    return httpx.Client(timeout=timeout, headers={"User-Agent": MEDIA_USER_AGENT}, follow_redirects=True,
                        trust_env=False)


def _api_search(client: httpx.Client, query: str) -> tuple[dict[str, Any] | None, str]:
    """Uma página da busca: (dados, "ok") ou (None, "erro"/"limite"). Repete uma vez quando a API cai (o Openverse
    anônimo responde 500 de vez em quando)."""
    params = {"q": query, "license": ",".join(LICENSES), "category": "music", "page_size": str(PAGE_SIZE),
              "mature": "false"}
    for attempt in range(2):
        try:
            resp = client.get(OPENVERSE_AUDIO_API, params=params)
        except httpx.HTTPError as exc:
            log.warning("busca de músicas no Openverse falhou (%s): %s", query, exc)
            if attempt == 0:
                continue
            return None, "erro"
        if resp.status_code == 429:
            return None, "limite"
        if resp.status_code >= 500 and attempt == 0:
            time.sleep(1.0)
            continue
        if resp.status_code != 200:
            return None, "erro"
        try:
            data = resp.json()
        except ValueError:
            return None, "erro"
        return (data, "ok") if isinstance(data, dict) else (None, "erro")
    return None, "erro"


def search_mood(mood: str, *, http: httpx.Client) -> tuple[list[FreeTrack], str]:
    """Candidatos do clima, do mais ao menos adequado (pontos; empate: a ordem de relevância do Openverse), sem
    repetir faixa (mesmo id ou mesmo título e autor). Status: "ok", "vazio" (nada serviu) ou "erro"/"limite"."""
    key = _mood(mood)
    found: dict[str, FreeTrack] = {}
    names: dict[tuple[str, str], str] = {}
    statuses: list[str] = []
    for query in MOOD_SEARCHES[key].queries:
        data, status = _api_search(http, query)
        statuses.append(status)
        if status == "limite":
            break
        for item in (data or {}).get("results") or []:
            cand = parse_item(item, key, query)
            if cand is None:
                continue
            name = (cand.title.lower(), cand.author.lower())
            same = found.get(cand.id) or found.get(names.get(name, ""))
            if same is None:
                found[cand.id] = cand
                names[name] = cand.id
            elif cand.score > same.score:
                same.score, same.query = cand.score, cand.query
    order = {ident: i for i, ident in enumerate(found)}
    ranked = sorted(found.values(), key=lambda c: (-c.score, order[c.id]))
    if ranked:
        return ranked, "ok"
    failed = [s for s in statuses if s != "ok"]
    return [], (failed[0] if failed and len(failed) == len(statuses) else "vazio")


# --- medida e download -----------------------------------------------------------------------------------------


def _decode_head(path: Path, seconds: float) -> np.ndarray:
    cmd = [get_settings().ffmpeg, "-hide_banner", "-loglevel", "error", "-t", f"{seconds:.1f}", "-i", str(path), "-vn",
           "-ac", "1", "-ar", str(ANALYZE_SR), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=300,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0:
        raise MusicSearchError(proc.stderr.decode(errors="replace").strip()[-300:] or "o FFmpeg não leu o arquivo")
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64)


def measure(x: np.ndarray, sr: int = ANALYZE_SR) -> dict[str, float]:
    """`hf_db`: parte da energia acima de 3 kHz (dB), a mediana dos blocos de 2 s que tocam (até 30 dB abaixo do mais
    alto); `head_db`: volume dos primeiros 8 s contra a mediana (dB)."""
    n, hop = 4096, 2048
    if x.size < n:
        x = np.pad(x, (0, n - x.size))
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    spec = np.abs(np.fft.rfft(frames * np.hanning(n), axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1 / sr)
    total = spec[:, freqs >= 30].sum(axis=1)
    high = spec[:, freqs >= HF_CUTOFF_HZ].sum(axis=1)
    per = max(1, int(HF_BLOCK_S * sr / hop))
    count = max(1, total.size // per)  # faixa mais curta que um bloco: um bloco só
    block_total = total[: count * per].reshape(count, -1).sum(axis=1)
    block_high = high[: count * per].reshape(count, -1).sum(axis=1)
    level = 10 * np.log10(block_total + 1e-20)
    playing = level > level.max() - 30
    shares = 10 * np.log10(np.maximum(block_high[playing], 1e-30) / np.maximum(block_total[playing], 1e-30))
    hf_db = max(-120.0, float(np.median(shares))) if shares.size and block_total.max() > 0 else -120.0
    win = sr // 2
    windows = max(1, x.size // win)
    rms_db = 10 * np.log10(np.mean(x[: windows * win].reshape(windows, -1) ** 2, axis=1) + 1e-12)
    head_db = float(np.mean(rms_db[:16]) - np.median(rms_db))
    return {"hf_db": round(hf_db, 1), "head_db": round(head_db, 1)}


def analyze(path: Path, seconds: float = ANALYZE_S) -> dict[str, float]:
    """Duração total e as medidas do começo da faixa (`measure`)."""
    return {"duration_s": round(duration_of(path), 1), **measure(_decode_head(path, seconds))}


def reject_reason(report: dict[str, float]) -> str | None:
    """Por que a faixa medida não entra (None: entra)."""
    if report.get("duration_s", 0.0) < MIN_S * 0.9:
        return "curta demais"
    if report.get("hf_db", -120.0) < MIN_HF_DB:
        return "quase nada acima de 3 kHz (soa como drone, não como música)"
    if report.get("head_db", 0.0) < MIN_HEAD_DB:
        return "começo quase mudo"
    return None


def _free_files(mood: str | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """(arquivo, dados do `.json`) das músicas livres (de um clima ou de todos)."""
    root = music_library.free_root()
    moods = [mood] if mood else list(MOODS)
    out: list[tuple[Path, dict[str, Any]]] = []
    for key in moods:
        folder = root / key
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() in music_library.AUDIO_EXTS and not p.name.startswith("."):
                out.append((p, music_library.read_sidecar(p) or {}))
    return out


def _rejected_path() -> Path:
    return music_library.free_root() / REJECTED_FILE


def _read_rejected() -> dict[str, Any]:
    try:
        data = json.loads(_rejected_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember_rejected(track: FreeTrack, reason: str, report: dict[str, Any]) -> None:
    data = _read_rejected()
    data[track.id] = {"title": track.title, "author": track.author, "reason": reason,
                      **{k: v for k, v in report.items() if k != "reason"}, "at": datetime.now(UTC).isoformat()}
    path = _rejected_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def download_track(track: FreeTrack, mood: str, *, http: httpx.Client | None = None) -> tuple[str | None, dict[str, Any]]:
    """Baixa e mede a faixa. Entra (o `.json` primeiro, depois o áudio no lugar: o build nunca vê a faixa sem os dados
    do crédito): (caminho relativo na biblioteca, medidas). Não entra: (None, medidas com o `reason`)."""
    key = _mood(mood)
    folder = music_library.free_root() / key
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{_slug(track.title)[:48].strip('-') or 'faixa'}-{track.id[:8]}"
    dest = folder / f"{stem}{track.ext}"
    part = folder / f".{stem}.part"
    fetched = safe_http.fetch(track.download_url, max_bytes=MAX_BYTES, accept=ACCEPT_AUDIO, http=http,
                              wall_clock_s=DOWNLOAD_WALL_S)
    if not fetched.content_type.startswith(_AUDIO_TYPES) or not fetched.content:
        raise MusicSearchError(f"o link da faixa não devolveu áudio ({fetched.content_type or 'sem tipo'})")
    part.write_bytes(fetched.content)
    try:
        report: dict[str, Any] = analyze(part)
    except Exception as exc:  # noqa: BLE001 - arquivo que o FFmpeg não lê não entra
        part.unlink(missing_ok=True)
        return None, {"reason": f"não consegui ler o áudio: {exc}"[:300]}
    reason = reject_reason(report)
    if reason:
        part.unlink(missing_ok=True)
        return None, {**report, "reason": reason}
    meta = {
        "title": track.title,
        "author": track.author,
        "author_url": track.author_url,
        "license": track.license,
        "license_code": track.license_code,
        "license_url": track.license_url,
        "attribution_required": track.license_code != "cc0",
        "page_url": track.page_url,
        "provider": track.provider,
        "source": "openverse",
        "openverse_id": track.id,
        "attribution": track.attribution,
        "mood": key,
        "query": track.query,
        "tags": track.tags,
        "genres": track.genres,
        "duration_s": report["duration_s"],
        "analysis": {"hf_db": report["hf_db"], "head_db": report["head_db"]},
        "downloaded_at": datetime.now(UTC).isoformat(),
    }
    music_library.sidecar_of(dest).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    part.replace(dest)
    return dest.relative_to(music_library.music_root()).as_posix(), report


# --- encher a biblioteca ------------------------------------------------------------------------------------------

_lock = threading.Lock()
_retry_at: dict[str, float] = {}


def _known() -> tuple[set[str], set[tuple[str, str]]]:
    """Ids do Openverse já baixados (em qualquer clima) ou recusados, e os pares (título, autor) já baixados."""
    ids = set(_read_rejected())
    names: set[tuple[str, str]] = set()
    for _path, meta in _free_files():
        if meta.get("openverse_id"):
            ids.add(str(meta["openverse_id"]))
        names.add((str(meta.get("title") or "").lower(), str(meta.get("author") or "").lower()))
    return ids, names


def fill_mood(mood: str, target: int = DEFAULT_PER_MOOD, *, http: httpx.Client | None = None,
              download_http: httpx.Client | None = None, budget_s: float | None = None,
              cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Baixa músicas livres do clima até `_livre/<clima>/` ter `target` delas (teto `MAX_PER_MOOD`).

    `http`: cliente da API (nos testes, o mesmo serve para o download); `download_http`: o do download (padrão: o
    `http`, ou um do `safe_http`). Devolve `{mood, status, have, added: [...], rejected: [...]}`."""
    key = _mood(mood)
    target = max(0, min(MAX_PER_MOOD, int(target)))
    existing = _free_files(key)
    report: dict[str, Any] = {"mood": key, "status": "ok", "have": len(existing), "added": [], "rejected": []}
    if len(existing) >= target:
        return report
    if http is None and get_settings().offline:
        report["status"] = "offline"
        return report
    deadline = time.monotonic() + budget_s if budget_s else None
    api = http or api_client()
    dl = download_http or http or safe_http.new_client()
    try:
        ranked, report["status"] = search_mood(key, http=api)
        ids, names = _known()
        authors = Counter(str(meta.get("author") or "").lower() for _p, meta in existing)
        for cand in ranked:
            if report["have"] + len(report["added"]) >= target:
                break
            if (cancelled and cancelled()) or (deadline and time.monotonic() > deadline):
                break
            name = (cand.title.lower(), cand.author.lower())
            if cand.id in ids or name in names or authors[name[1]] >= PER_AUTHOR:
                continue
            try:
                rel, measures = download_track(cand, key, http=dl)
            except (FetchError, MusicSearchError, OSError) as exc:
                log.warning("download da música livre %s falhou: %s", cand.id, exc)
                continue
            ids.add(cand.id)
            if rel is None:
                _remember_rejected(cand, str(measures.get("reason") or ""), measures)
                report["rejected"].append({"title": cand.title, "author": cand.author, "reason": measures.get("reason")})
                continue
            names.add(name)
            authors[name[1]] += 1
            report["added"].append({"track": rel, "title": cand.title, "author": cand.author, "license": cand.license,
                                    "duration_s": measures.get("duration_s"), "hf_db": measures.get("hf_db")})
    finally:
        if http is None:
            api.close()
        if download_http is None and http is None:
            dl.close()
    report["have"] += len(report["added"])
    return report


def style_moods() -> list[str]:
    """Os climas que os estilos (prontos e do usuário) pedem para a trilha, na ordem de `MOODS`."""
    from studio.core.styles.library import list_styles

    found: set[str] = set()
    for item in list_styles():
        music = (((item.get("style") or {}).get("audio") or {}).get("music") or {})
        if music.get("source", "procedural") != "none":
            found.add(mood_key(music.get("mood")))
    return [m for m in MOODS if m in found]


def library_summary() -> dict[str, Any]:
    """Músicas livres por clima e por licença."""
    per_mood: dict[str, int] = {}
    licenses: Counter[str] = Counter()
    for path, meta in _free_files():
        per_mood[path.parent.name] = per_mood.get(path.parent.name, 0) + 1
        licenses[str(meta.get("license") or "?")] += 1
    return {"per_mood": per_mood, "licenses": dict(licenses), "total": sum(per_mood.values())}


def fill(moods: Iterable[str] | None = None, *, per_mood: int = DEFAULT_PER_MOOD, http: httpx.Client | None = None,
         cancelled: Callable[[], bool] | None = None,
         progress: Callable[[float, str], None] | None = None) -> dict[str, Any]:
    """Enche a biblioteca de músicas livres: `per_mood` faixas por clima (padrão: os climas dos estilos)."""
    keys = list(dict.fromkeys(_mood(m) for m in moods)) if moods else style_moods()
    if http is None and get_settings().offline:
        return {"offline": True, "moods": {k: {"mood": k, "status": "offline", "have": 0, "added": [], "rejected": []}
                                           for k in keys}, "added": 0, **library_summary()}
    api = http or api_client()
    dl = http or safe_http.new_client()
    out: dict[str, Any] = {}
    try:
        for index, key in enumerate(keys):
            if cancelled and cancelled():
                break
            if progress:
                progress(index / max(1, len(keys)), f"Buscando músicas livres: {key}")
            with _lock:
                out[key] = fill_mood(key, per_mood, http=api, download_http=dl, cancelled=cancelled)
            if out[key]["status"] == "limite":
                break  # o Openverse pediu para esperar: os climas seguintes ficam para depois
    finally:
        if http is None:
            api.close()
            dl.close()
    return {"moods": out, "added": sum(len(r["added"]) for r in out.values()), "per_mood": per_mood,
            **library_summary()}


def ensure_mood(mood: str | None, *, avoid: Sequence[str] = (), http: httpx.Client | None = None,
                budget_s: float = ENSURE_BUDGET_S) -> int:
    """Antes da trilha do build: sem nenhuma faixa nova do clima na biblioteca (nenhuma, ou todas tocadas nos últimos
    vídeos do canal, `avoid`), baixa músicas livres dele. Só online; uma busca sem nenhuma faixa nova espera
    `RETRY_AFTER_S` para tentar o mesmo clima de novo (o build seguinte não fica parado nela). Devolve quantas
    faixas entraram."""
    if http is None and get_settings().offline:
        return 0
    key = _mood(mood)
    with _lock:
        tracks = [t for t in music_library.list_tracks() if t.mood == key]
        if any(t.path not in avoid for t in tracks):
            return 0
        if time.monotonic() < _retry_at.get(key, 0.0):
            return 0
        free = sum(1 for t in tracks if t.origin == "free")
        target = min(MAX_PER_MOOD, free + (EXTRA_PER_MOOD if tracks else DEFAULT_PER_MOOD))
        report = fill_mood(key, target, http=http, budget_s=budget_s) if target > free else {"added": []}
        if not report["added"]:
            _retry_at[key] = time.monotonic() + RETRY_AFTER_S
        return len(report["added"])

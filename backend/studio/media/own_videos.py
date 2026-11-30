"""Biblioteca dos vídeos do usuário ("Meus vídeos": gameplay e gravações próprias), por canal.

O usuário grava uma vez e deixa aqui; o vídeo serve a todos os projetos do canal (ou de todos os canais), sem enviar de
novo em cada projeto:

- a coleta do acervo (`workers/pipeline/media_pool`) oferece trechos dele ao storyboard (os que a IA pode usar);
- a cena mostra um trecho escolhido à mão (`POST .../media` com `via="video"`, e o trecho vira um proxy do projeto);
- o vídeo de fundo toca direto daqui (`document.BACKGROUND_FILE_RE`).

Arquivos em `library/videos/<coleção>/<arquivo>`; a coleção é o id do canal ou `geral` (vale para todos os canais). Ao
lado ficam `videos.json` (título, o que aparece, etiquetas, se a IA pode usar e as medidas do arquivo) e
`thumbs/<arquivo>.jpg`. O arquivo largado à mão na pasta também entra: é medido na primeira listagem (e de novo quando
muda de tamanho ou de data), e o nome com "#" ou "%" é trocado (`breaks_url`). O que não abre continua na lista, sem
duração, e não derruba os outros.

Nada aqui apaga nem move o original de fora da biblioteca: o envio é gravado por um temporário e conferido antes de
entrar, e a importação do material de um projeto apagado (`uploads/<projeto>/acervo`) é sempre uma cópia.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

from studio.config import get_settings
from studio.media import clips, reference_video
from studio.media.ffmpeg import FFmpegError

log = logging.getLogger(__name__)

LIBRARY_DIR = "library/videos"
GENERAL = "geral"
"""Coleção que vale para todos os canais (e para o projeto sem canal)."""
SOURCE_PREFIX = "meus"
"""Prefixo da origem do trecho de um vídeo daqui, no item do acervo (`PoolItem.source_id`) e na mídia que o usuário pôs
na cena (`MediaRef.candidate_id`): `meus:<chave do conteúdo>#<início em ms>-<duração em ms>`."""
ANALYSIS_LABEL = ""
"""Rótulo da análise dos planos (`clips.analyze`): vazio de propósito. O título e a nota entram depois, na descrição do
item do acervo: renomear o vídeo não refaz a descrição dos planos (que online chama a visão)."""
MANIFEST = "videos.json"
THUMBS_DIR = "thumbs"
IMPORTED = "importados.json"
"""Chaves (pelo conteúdo) do que já veio de projetos apagados: o aviso não volta se o usuário apagar a cópia depois."""
ORPHAN_DIR = "acervo"
"""Pasta do material próprio de um projeto: `uploads/<projeto>/acervo/`."""
VIDEO_EXTS = clips.VIDEO_EXTS
MAX_BYTES = 2 * 1024**3
THUMB_AT = 0.45
"""Onde sai o quadro da miniatura (fração da duração): longe do menu e da tela de carregamento da abertura."""
THUMB_WIDTH = 480
THUMBS_PER_LISTING = 12
"""Miniaturas que faltam feitas por listagem: uma pasta com 100 vídeos largados à mão não trava a tela (as outras saem
nas listagens seguintes)."""
WORKERS = 4
"""Arquivos medidos ao mesmo tempo (ffprobe e quadro da miniatura)."""
CLIP_MIN_S = 0.5
CLIP_MAX_S = 60.0
"""Duração do trecho que uma cena mostra (`clip_span`)."""
TITLE_MAX = 160
NOTE_MAX = 600
TAG_MAX = 40
TAGS_MAX = 20
FREE_SPACE_MARGIN = 500 * 1024**2
"""Espaço que sobra no disco depois de gravar um vídeo (o banco e o cache também precisam dele)."""
STALE_TEMP_S = 24 * 3600.0
"""Idade em que o temporário de um envio que não terminou (o app caiu no meio) sai do disco: são até 2 GB que a lista não
mostra. Antes disso pode ser um envio em andamento."""
_CHUNK = 1 << 20
_BUSY_TRIES = 12
_BUSY_WAIT_S = 0.25

COLLECTION_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_FILE = r"[^/\\:*?\"<>|\x00-\x1f]{1,240}"
PATH_RE = re.compile(rf"library/videos/({COLLECTION_RE.pattern})/({_FILE})")
_PROJECT_RE = re.compile(r"[A-Za-z0-9_\-]{1,80}")
_SOURCE_RE = re.compile(rf"{SOURCE_PREFIX}:([^#]+)#(\d+)-(\d+)")
_WINDOWS_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                               *(f"lpt{i}" for i in range(1, 10))})
_URL_BREAKING = re.compile(r"[#%]")
_DATE_NAME = re.compile(r"^\d{4}[-_.]\d{2}[-_.]\d{2}")

_lock = threading.RLock()
"""Uma gravação do manifesto por vez; a leitura também passa por ela (no Windows, trocar o arquivo aberto falha)."""
_import_lock = threading.Lock()
"""Uma importação por vez: duas ao mesmo tempo copiariam os mesmos vídeos em dobro."""


class VideoError(ValueError):
    """Pedido inválido ou vídeo recusado (mensagem em português)."""


class VideoTooBig(VideoError):
    """O arquivo passa de `MAX_BYTES`."""


class NoSpace(VideoTooBig):
    """O arquivo não cabe no disco."""


class VideoBusy(VideoError):
    """O Windows não deixou mexer no arquivo: ele está aberto (player, análise, outro programa)."""


@dataclass
class OwnVideo:
    collection: str
    """Id do canal ou `geral`."""
    file: str
    path: str
    """Relativo à pasta de dados, com barras normais: `library/videos/<coleção>/<arquivo>`."""
    title: str
    note: str = ""
    """O que aparece no vídeo, escrito pelo usuário (a IA lê para escolher)."""
    tags: list[str] = field(default_factory=list)
    use_in_scenes: bool = True
    """A IA pode usar trechos dele nas cenas (`media_pool`); desligado, só o fundo e a escolha à mão."""
    size: int = 0
    dur: float = 0.0
    """Segundos; 0: o arquivo não abriu."""
    w: int = 0
    h: int = 0
    fps: float = 0.0
    thumb: str | None = None
    added_at: str = ""


# --------------------------------------------------------------------------------------------
# Pastas, caminhos e nomes
# --------------------------------------------------------------------------------------------


def root() -> Path:
    return get_settings().data_dir / LIBRARY_DIR


def valid_collection(collection: str) -> bool:
    return bool(COLLECTION_RE.fullmatch(collection or ""))


def collection_dir(collection: str) -> Path:
    if not valid_collection(collection):
        raise VideoError("Coleção de vídeos inválida.")
    return root() / collection


def rel_path(collection: str, name: str) -> str:
    return f"{LIBRARY_DIR}/{collection}/{name}"


def _accepted(name: str) -> bool:
    """O arquivo é um vídeo da biblioteca (os temporários do envio começam com ponto)."""
    return not name.startswith(".") and Path(name).suffix.lower() in VIDEO_EXTS


def split_path(path: str) -> tuple[str, str]:
    """(coleção, arquivo) do caminho da biblioteca. `VideoError` (um `ValueError`) fora do formato: nada de "..", barra
    invertida, unidade, subpasta nem arquivo que não seja vídeo."""
    match = PATH_RE.fullmatch(path) if isinstance(path, str) else None
    if match is None or not _accepted(match.group(2)):
        raise VideoError("Caminho de vídeo inválido.")
    return match.group(1), match.group(2)


def resolve(path: str) -> Path:
    """O arquivo do vídeo no disco. `ValueError` com caminho inválido ou sem o arquivo."""
    collection, name = split_path(path)
    full = collection_dir(collection) / name
    if not full.is_file():
        raise VideoError(f"O vídeo {name} não está mais na biblioteca.")
    return full


def safe_name(raw: str | None) -> tuple[str, str]:
    """(nome saneado sem a extensão, extensão) do arquivo enviado. `VideoError` com extensão que não é de vídeo."""
    name = Path(unicodedata.normalize("NFKC", raw or "").replace("\\", "/")).name
    stem, suffix = Path(name).stem, Path(name).suffix.lower()
    if suffix not in VIDEO_EXTS:
        allowed = ", ".join(sorted(ext[1:].upper() for ext in VIDEO_EXTS))
        raise VideoError(f"{name[:80] or 'Arquivo sem nome'}: formato não aceito (use {allowed}).")
    stem = re.sub(r"[^\w\-]+", "_", stem)
    stem = re.sub(r"_{2,}", "_", stem).strip("_-")[:80].strip("_-") or "video"
    if stem.lower() in _WINDOWS_RESERVED:
        stem = f"video-{stem}"
    return stem, suffix


def title_from(raw: str | None) -> str:
    """O título que o vídeo ganha pelo nome do arquivo: "agachamento-com-barra.mp4" vira "Agachamento com barra"; o
    nome com espaços ou com data (o do OBS) fica como está."""
    stem = Path(unicodedata.normalize("NFKC", raw or "").replace("\\", "/")).stem
    text = stem.replace("_", " ")
    if " " not in stem.strip() and not _DATE_NAME.match(stem):
        text = text.replace("-", " ")
    text = " ".join(text.split())[:TITLE_MAX].strip()
    return (text[:1].upper() + text[1:]) or "Vídeo"


def breaks_url(name: str) -> bool:
    """O nome tem "#" ou "%". O plano que o planejador de edição põe dentro da cena toca o arquivo da biblioteca, e o
    renderer não codifica o endereço: com um desses no nome dá 404, que cancela o vídeo final."""
    return bool(_URL_BREAKING.search(name))


def _free_name(folder: Path, stem: str, suffix: str) -> str:
    """O primeiro nome livre na pasta ("jogo.mp4", "jogo-2.mp4"...): nenhum envio pisa num arquivo que já existe."""
    taken = {p.name.lower() for p in folder.iterdir()} if folder.is_dir() else set()
    name, n = f"{stem}{suffix}", 2
    while name.lower() in taken:
        name, n = f"{stem}-{n}{suffix}", n + 1
    return name


def _thumb_path(collection: str, name: str) -> Path:
    return collection_dir(collection) / THUMBS_DIR / f"{name}.jpg"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _when(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat(timespec="milliseconds")


# --------------------------------------------------------------------------------------------
# Manifesto
# --------------------------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _write_json(path: Path, data: Any) -> None:
    """Troca atômica: quem lê nunca vê o arquivo pela metade. Outro processo (as rotinas) pode estar com o arquivo
    aberto no Windows: tenta de novo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:10]}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        _retry_busy(lambda: os.replace(tmp, path))
    finally:
        tmp.unlink(missing_ok=True)


def _load(collection: str) -> dict[str, dict[str, Any]]:
    """As entradas do manifesto por nome de arquivo. Manifesto ilegível (editado à mão) não derruba a lista: fica
    guardado ao lado antes de a próxima gravação trocar ele."""
    path = collection_dir(collection) / MANIFEST
    try:
        raw = _read_json(path)
    except (OSError, ValueError) as exc:
        log.warning("manifesto dos vídeos ilegível (%s): %s", path, exc)
        try:
            shutil.copyfile(path, path.with_name(f"{MANIFEST}.ilegivel"))
        except OSError:
            log.warning("não deu para guardar a cópia do manifesto ilegível", exc_info=True)
        return {}
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return {}
    return {name: dict(entry) for name, entry in items.items() if isinstance(name, str) and isinstance(entry, dict)}


def _save(collection: str, items: dict[str, dict[str, Any]]) -> None:
    _write_json(collection_dir(collection) / MANIFEST, {"version": 1, "items": dict(sorted(items.items()))})
    _parsed.cache_clear()


@lru_cache(maxsize=64)
def _parsed(collection: str, path: str, mtime_ns: int, size: int) -> dict[str, dict[str, Any]]:
    return _load(collection)


def _entries(collection: str) -> dict[str, dict[str, Any]]:
    """O manifesto só para ler, em cache enquanto ele não muda: a Timeline pergunta de que vídeo veio cada cena
    (`source_of`), e um projeto longo tem centenas. Não mexa no que volta (para mudar, `_load` e `_save`)."""
    path = collection_dir(collection) / MANIFEST
    with _lock:
        try:
            st = path.stat()
        except OSError:
            return {}
        return _parsed(collection, str(path), st.st_mtime_ns, st.st_size)


def _retry_busy(action: Callable[[], Any]) -> None:
    """Mexe no arquivo com calma: no Windows ele pode estar aberto por um instante (o player que acabou de fechar, o
    antivírus, a análise). Passou disso, `VideoBusy`."""
    for attempt in range(_BUSY_TRIES):
        try:
            action()
            return
        except PermissionError as exc:
            if attempt == _BUSY_TRIES - 1:
                raise VideoBusy("O vídeo está aberto em outro lugar (um player, a análise ou outro programa): feche e "
                                "tente de novo em alguns segundos.") from exc
            time.sleep(_BUSY_WAIT_S)


def _move(src: Path, dst: Path) -> None:
    """Leva o arquivo para `dst` (que não existe). Sem `shutil.move`: com o arquivo aberto no Windows ele copiaria os
    gigabytes inteiros e só então falharia ao apagar a origem, deixando o vídeo em dobro. Só copia quando a pasta é
    outro disco (uma junção)."""
    try:
        _retry_busy(lambda: os.rename(src, dst))
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        tmp = dst.with_name(f".{uuid.uuid4().hex[:12]}.envio{dst.suffix}")
        try:
            shutil.copyfile(src, tmp)
            os.rename(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
        try:
            _retry_busy(src.unlink)
        except VideoBusy:
            dst.unlink(missing_ok=True)  # a origem está aberta: a cópia sai e o vídeo fica onde estava
            raise


def _text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def _note(value: object) -> str:
    """A nota com as quebras de linha do usuário (sem espaço sobrando)."""
    text = "\n".join(" ".join(line.split()) for line in str(value or "").splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:NOTE_MAX].strip()


def clean_tags(values: Iterable[object]) -> list[str]:
    """Etiquetas sem espaço sobrando, sem "#" na frente e sem repetir (sem diferenciar maiúscula)."""
    out: dict[str, str] = {}
    for value in values:
        tag = _text(str(value or "").lstrip("# "), TAG_MAX)
        if tag:
            out.setdefault(tag.lower(), tag)
    return list(out.values())[:TAGS_MAX]


# --------------------------------------------------------------------------------------------
# Medida dos arquivos e listagem
# --------------------------------------------------------------------------------------------


@lru_cache(maxsize=2048)
def _key_cached(path: str, size: int, mtime_ns: int) -> str:
    return clips.file_key(Path(path))


def content_key(path: Path) -> str:
    """A impressão do arquivo pelo conteúdo (`clips.file_key`, a mesma da análise dos planos), em cache enquanto o
    arquivo não muda."""
    st = path.stat()
    return _key_cached(str(path), st.st_size, st.st_mtime_ns)


def _measure(path: Path) -> dict[str, Any]:
    """Duração, tamanho do quadro, fps e impressão do arquivo. `VideoError` quando não é um vídeo que abre."""
    try:
        info = reference_video.probe(path)
        dur, w, h, fps = float(info["dur"]), int(info["w"]), int(info["h"]), float(info["fps"])
    except (reference_video.ReferenceVideoError, FFmpegError) as exc:
        raise VideoError("não é um vídeo que abre") from exc
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise VideoError(f"não deu para ler o vídeo ({exc})") from exc
    if w <= 0 or h <= 0:
        raise VideoError("não é um vídeo que abre")
    if dur <= 0:
        raise VideoError("o arquivo não diz a duração (gravação interrompida?): converta para MP4 e envie de novo")
    return {"dur": round(dur, 3), "w": w, "h": h, "fps": fps, "key": content_key(path), "error": ""}


def _outdated(entry: dict[str, Any] | None, st: os.stat_result) -> bool:
    """O arquivo ainda não foi medido, ou mudou desde a medida (trocado à mão, cópia que terminou)."""
    return entry is None or entry.get("size") != st.st_size or entry.get("mtime") != st.st_mtime_ns


def _entry_for(name: str, st: os.stat_result, old: dict[str, Any] | None = None) -> dict[str, Any]:
    base = {"title": title_from(name), "note": "", "tags": [], "use_in_scenes": True, "added_at": _when(st.st_mtime)}
    return {**base, **(old or {}), "size": st.st_size, "mtime": st.st_mtime_ns}


def _make_thumb(collection: str, name: str, dur: float) -> bool:
    out = _thumb_path(collection, name)
    src = collection_dir(collection) / name
    for at in (dur * THUMB_AT, 0.0):
        try:
            clips.make_poster(src, at, out, width=THUMB_WIDTH)
            return True
        except Exception as exc:  # noqa: BLE001 - sem miniatura, o vídeo continua na lista
            log.warning("miniatura de %s em %.1f s falhou: %s", src, at, exc)
    return False


def _scan(collection: str) -> dict[str, os.stat_result]:
    """Os vídeos da pasta agora (nome → stat)."""
    folder = collection_dir(collection)
    out: dict[str, os.stat_result] = {}
    if not folder.is_dir():
        return out
    for path in folder.iterdir():
        if not _accepted(path.name) or PATH_RE.fullmatch(rel_path(collection, path.name)) is None:
            continue
        try:
            st = path.stat()
        except OSError:
            continue  # sumiu entre a listagem e aqui
        if path.is_file():
            out[path.name] = st
    return out


def _rename_breaking(collection: str, files: dict[str, os.stat_result]) -> dict[str, os.stat_result]:
    """Troca o nome dos arquivos largados à mão que quebram o endereço (`breaks_url`). É na primeira listagem: nada
    aponta para eles ainda, e o título continua o do nome antigo. O que está aberto (a cópia que ainda não terminou)
    fica para a próxima."""
    folder = collection_dir(collection)
    out = dict(files)
    with _lock:
        items = _load(collection)
        for name in [n for n in files if breaks_url(n)]:
            stem = " ".join(_URL_BREAKING.sub(" ", Path(name).stem).split()).strip(" .") or "video"
            stem = f"video-{stem}" if stem.lower() in _WINDOWS_RESERVED else stem
            new = _free_name(folder, stem, Path(name).suffix)
            try:
                os.rename(folder / name, folder / new)
                _thumb_path(collection, name).unlink(missing_ok=True)
            except OSError as exc:
                log.info("o vídeo %s/%s ficou com o nome que tinha: %s", collection, name, exc)
                continue
            # Sem medida guardada, a data zerada faz a listagem medir agora.
            items[new] = items.pop(name, None) or {**_entry_for(name, files[name]), "mtime": 0}
            out[new] = out.pop(name)
        _save(collection, items)
    return out


def _refresh(collection: str, only: str | None = None) -> dict[str, dict[str, Any]]:
    """As entradas dos vídeos da pasta, com os arquivos novos (ou mudados) medidos e as miniaturas que faltam. O ffmpeg
    roda sem a trava: só a gravação do manifesto passa por ela."""
    files = _scan(collection)
    if any(breaks_url(name) for name in files):
        files = _rename_breaking(collection, files)
    if only is not None:
        files = {name: st for name, st in files.items() if name == only}
    if not files:
        return {}
    with _lock:
        items = _load(collection)
    stale = {name: st for name, st in files.items() if _outdated(items.get(name), st)}

    def measured(name: str) -> tuple[str, dict[str, Any]]:
        try:
            return name, _measure(collection_dir(collection) / name)
        except VideoError as exc:
            log.info("vídeo %s/%s não abriu: %s", collection, name, exc)
            return name, {"dur": 0.0, "w": 0, "h": 0, "fps": 0.0, "key": "", "error": str(exc)}

    if stale:
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(stale))) as pool:
            found = dict(pool.map(measured, stale))
        with _lock:
            items = _load(collection)
            for name, st in stale.items():
                old = items.get(name)
                if old is not None and old.get("key") and old.get("key") != found[name]["key"]:
                    _thumb_path(collection, name).unlink(missing_ok=True)  # o arquivo foi trocado: outro quadro
                items[name] = {**_entry_for(name, st, old), **found[name], "thumb_failed": False}
            _save(collection, items)
    missing = [name for name in files
               if items.get(name, {}).get("dur") and not items[name].get("thumb_failed")
               and not _thumb_path(collection, name).is_file()][:THUMBS_PER_LISTING]
    if missing:
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(missing))) as pool:
            done = dict(zip(missing, pool.map(
                lambda name: _make_thumb(collection, name, float(items[name]["dur"])), missing), strict=True))
        if not all(done.values()):
            with _lock:
                items = _load(collection)
                for name, ok in done.items():
                    if not ok and name in items:
                        items[name]["thumb_failed"] = True  # não tenta de novo a cada listagem
                _save(collection, items)
    return {name: items[name] for name in files if name in items}


def _video(collection: str, name: str, entry: dict[str, Any]) -> OwnVideo:
    thumb = _thumb_path(collection, name)
    return OwnVideo(
        collection=collection, file=name, path=rel_path(collection, name),
        title=_text(entry.get("title"), TITLE_MAX) or title_from(name), note=_note(entry.get("note")),
        tags=clean_tags(entry.get("tags") if isinstance(entry.get("tags"), list) else []),
        use_in_scenes=bool(entry.get("use_in_scenes", True)), size=int(entry.get("size") or 0),
        dur=float(entry.get("dur") or 0.0), w=int(entry.get("w") or 0), h=int(entry.get("h") or 0),
        fps=float(entry.get("fps") or 0.0),
        thumb=f"{LIBRARY_DIR}/{collection}/{THUMBS_DIR}/{thumb.name}" if thumb.is_file() else None,
        added_at=str(entry.get("added_at") or ""))


def videos_of(collection: str) -> list[OwnVideo]:
    """Os vídeos de uma coleção, do mais novo para o mais antigo."""
    out = [_video(collection, name, entry) for name, entry in _refresh(collection).items()]
    out.sort(key=lambda v: v.file.lower())
    out.sort(key=lambda v: v.added_at, reverse=True)
    return out


def collections() -> list[str]:
    """As coleções com vídeo na pasta (a `geral` primeiro), inclusive a de um canal apagado."""
    base = root()
    if not base.is_dir():
        return []
    found = sorted(p.name for p in base.iterdir() if valid_collection(p.name) and p.is_dir() and _scan(p.name))
    return sorted(found, key=lambda c: c != GENERAL)


def list_videos(channel_id: str | None, *, general: bool = True) -> list[OwnVideo]:
    """Os vídeos que valem para o canal: os dele e, com `general`, os de todos os canais (a coleção `geral`). Sem canal
    (projeto sem canal), só os gerais."""
    names = [channel_id] if channel_id and channel_id != GENERAL and valid_collection(channel_id) else []
    if general or channel_id == GENERAL:
        names.append(GENERAL)
    return [video for name in names for video in videos_of(name)]


def all_videos() -> list[OwnVideo]:
    """Todos os vídeos, de todas as coleções."""
    return [video for name in collections() for video in videos_of(name)]


def get(path: str) -> OwnVideo | None:
    """O vídeo do caminho; None com caminho inválido ou sem o arquivo."""
    try:
        collection, name = split_path(path)
    except VideoError:
        return None
    entry = _refresh(collection, name).get(name)
    return _video(collection, name, entry) if entry is not None else None


def keys_of(videos: Iterable[OwnVideo]) -> dict[str, str]:
    """Caminho → impressão do conteúdo (não muda quando o vídeo troca de coleção), lida do manifesto: a lista da tela
    não relê 4 MB de cada arquivo. "" no que não abre."""
    entries: dict[str, dict[str, dict[str, Any]]] = {}
    out: dict[str, str] = {}
    for video in videos:
        if video.collection not in entries:
            entries[video.collection] = _entries(video.collection)
        out[video.path] = str(entries[video.collection].get(video.file, {}).get("key") or "")
    return out


def key_of(video: OwnVideo) -> str:
    return keys_of([video])[video.path]


def source_key(source: object) -> str:
    """A chave do conteúdo numa origem `meus:<chave>#<início>-<duração>`; "" em qualquer outra origem."""
    text, head = str(source or ""), f"{SOURCE_PREFIX}:"
    return text[len(head):].split("#", 1)[0] if text.startswith(head) else ""


def find_by_key(key: str) -> OwnVideo | None:
    """O vídeo da biblioteca com este conteúdo (o item do acervo guarda a chave: o vídeo que trocou de canal depois da
    coleta continua achável)."""
    base = root()
    if not key or not base.is_dir():
        return None
    names = sorted((p.name for p in base.iterdir() if valid_collection(p.name)), key=lambda c: (c != GENERAL, c))
    for collection in names:
        for name, entry in _entries(collection).items():
            if entry.get("key") == key and (base / collection / name).is_file():
                return _video(collection, name, entry)
    return None


def source_of(source: object) -> tuple[OwnVideo, float, float] | None:
    """O vídeo da biblioteca e o trecho dele (início e duração, em segundos) que uma origem `meus:...` aponta: a
    `MediaRef.candidate_id` da cena ou a `PoolItem.source_id`. É o que deixa trocar o pedaço do vídeo que a cena mostra
    (o proxy dela já é só o trecho: `MediaRef.start_s` começa em 0). None: outra origem, ou o vídeo saiu da
    biblioteca."""
    match = _SOURCE_RE.fullmatch(str(source or ""))
    video = find_by_key(match.group(1)) if match is not None else None
    return (video, int(match.group(2)) / 1000, int(match.group(3)) / 1000) if match and video else None


def library_keys() -> set[str]:
    """As chaves de conteúdo de tudo o que está na biblioteca agora."""
    out: set[str] = set()
    for collection in collections():
        out |= {str(entry.get("key")) for entry in _refresh(collection).values() if entry.get("key")}
    return out


def clip_span(video_dur: float, start_s: float, dur_s: float | None) -> tuple[float, float]:
    """O trecho pedido dentro do arquivo, (início, duração): de `CLIP_MIN_S` a `CLIP_MAX_S`, sem passar do fim. Sem
    `dur_s`, até o fim do arquivo (no máximo `CLIP_MAX_S`)."""
    if video_dur < CLIP_MIN_S:
        raise VideoError("O vídeo é curto demais para virar cena.")
    start = min(max(0.0, start_s), video_dur - CLIP_MIN_S)
    want = CLIP_MAX_S if dur_s is None else dur_s
    dur = min(max(CLIP_MIN_S, want), CLIP_MAX_S, video_dur - start)
    return round(start, 3), round(dur, 3)


# --------------------------------------------------------------------------------------------
# Entrar, mudar e sair
# --------------------------------------------------------------------------------------------


def _check_space(folder: Path, size: int) -> None:
    free = shutil.disk_usage(folder).free
    if size + FREE_SPACE_MARGIN > free:
        lacking = f"{(size + FREE_SPACE_MARGIN - free) / 1024**3:.1f}".replace(".", ",")
        raise NoSpace(f"Não cabe no disco: libere mais {lacking} GB e tente de novo.")


def _accept(tmp: Path, filename: str, collection: str) -> OwnVideo:
    """Confere o temporário (já na pasta da coleção) e põe ele na biblioteca com um nome livre."""
    stem, suffix = safe_name(filename)
    try:
        info = _measure(tmp)
    except VideoError as exc:
        raise VideoError(f"{stem}{suffix}: {exc}.") from exc
    folder = collection_dir(collection)
    with _lock:
        name = _free_name(folder, stem, suffix)
        _retry_busy(lambda: os.rename(tmp, folder / name))
        items = _load(collection)
        entry = {**_entry_for(name, (folder / name).stat()), **info, "title": title_from(filename), "added_at": _now()}
        items[name] = entry  # uma entrada antiga com este nome é de um arquivo que já saiu da pasta
        _save(collection, items)
    _thumb_path(collection, name).unlink(missing_ok=True)
    _make_thumb(collection, name, float(info["dur"]))
    return _video(collection, name, entry)


def _temporary(collection: str, suffix: str) -> Path:
    folder = collection_dir(collection)
    folder.mkdir(parents=True, exist_ok=True)
    for left in folder.glob(".*.envio.*"):
        try:
            if time.time() - left.stat().st_mtime > STALE_TEMP_S:
                left.unlink()
        except OSError as exc:
            log.warning("o temporário %s de um envio antigo ficou no disco: %s", left, exc)
    return folder / f".{uuid.uuid4().hex[:12]}.envio{suffix}"


def add_stream(stream: BinaryIO, filename: str, collection: str, *, size: int | None = None) -> OwnVideo:
    """Põe na biblioteca o vídeo enviado: gravado aos pedaços num temporário (até `MAX_BYTES`), conferido pelo ffprobe e
    só então com o nome final, saneado e livre. `size`: o tamanho já sabido, para recusar antes de gravar."""
    stem, suffix = safe_name(filename)
    label = f"{stem}{suffix}"
    if size is not None and size > MAX_BYTES:
        raise VideoTooBig(f"{label}: passa de {MAX_BYTES // 1024**3} GB.")
    tmp = _temporary(collection, suffix)
    if size is not None:
        _check_space(tmp.parent, size)
    total = 0
    try:
        try:
            with open(tmp, "wb") as fh:
                while chunk := stream.read(_CHUNK):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise VideoTooBig(f"{label}: passa de {MAX_BYTES // 1024**3} GB.")
                    fh.write(chunk)
        except OSError as exc:  # disco cheio no meio, pasta sem permissão
            raise VideoError(f"{label}: não deu para gravar ({exc.strerror or exc}).") from exc
        if total == 0:
            raise VideoError(f"{label}: arquivo vazio.")
        return _accept(tmp, filename, collection)
    finally:
        tmp.unlink(missing_ok=True)


def add_file(src: Path, collection: str, *, filename: str | None = None) -> OwnVideo:
    """Copia um vídeo do disco para a biblioteca (o original fica onde está)."""
    name = filename or src.name
    size = src.stat().st_size
    stem, suffix = safe_name(name)
    if size > MAX_BYTES:
        raise VideoTooBig(f"{stem}{suffix}: passa de {MAX_BYTES // 1024**3} GB.")
    tmp = _temporary(collection, suffix)
    _check_space(tmp.parent, size)
    try:
        shutil.copyfile(src, tmp)
        return _accept(tmp, name, collection)
    finally:
        tmp.unlink(missing_ok=True)


def update(path: str, *, title: str | None = None, note: str | None = None, tags: Iterable[object] | None = None,
           use_in_scenes: bool | None = None, collection: str | None = None) -> OwnVideo:
    """Muda os dados do vídeo (só o que veio) e, com `collection`, leva o arquivo e a miniatura para a outra coleção
    (com nome livre lá: o caminho muda)."""
    here, name = split_path(path)
    resolve(path)
    _refresh(here, name)  # arquivo largado à mão e ainda não medido
    with _lock:
        items = _load(here)
        entry = items.get(name)
        if entry is None:
            raise VideoError(f"O vídeo {name} não está mais na biblioteca.")
        if title is not None:
            entry["title"] = _text(title, TITLE_MAX) or title_from(name)
        if note is not None:
            entry["note"] = _note(note)
        if tags is not None:
            entry["tags"] = clean_tags(tags)
        if use_in_scenes is not None:
            entry["use_in_scenes"] = bool(use_in_scenes)
        if collection is None or collection == here:
            _save(here, items)
            return _video(here, name, entry)
        target = collection_dir(collection)
        target.mkdir(parents=True, exist_ok=True)
        new_name = _free_name(target, Path(name).stem, Path(name).suffix)
        _move(collection_dir(here) / name, target / new_name)
        there = _load(collection)
        st = (target / new_name).stat()
        there[new_name] = {**entry, "size": st.st_size, "mtime": st.st_mtime_ns}
        _save(collection, there)
        items.pop(name)
        _save(here, items)
        old_thumb, new_thumb = _thumb_path(here, name), _thumb_path(collection, new_name)
        try:
            new_thumb.unlink(missing_ok=True)
            if old_thumb.is_file():
                new_thumb.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(old_thumb, new_thumb)
        except OSError as exc:  # a miniatura se refaz na próxima listagem
            log.warning("a miniatura de %s não foi junto: %s", path, exc)
    return _video(collection, new_name, there[new_name])


def remove(path: str) -> None:
    """Apaga o vídeo da biblioteca (arquivo, miniatura e dados). `VideoBusy` se ele está aberto."""
    here, name = split_path(path)
    full = resolve(path)
    with _lock:
        _retry_busy(lambda: full.unlink(missing_ok=True))
        _thumb_path(here, name).unlink(missing_ok=True)
        items = _load(here)
        if items.pop(name, None) is not None:
            _save(here, items)


# --------------------------------------------------------------------------------------------
# Vídeos de projetos apagados
# --------------------------------------------------------------------------------------------


def _orphan_files(project_id: str) -> list[Path]:
    folder = get_settings().uploads_dir / project_id / ORPHAN_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and _accepted(p.name) and p.stat().st_size > 0)


def _imported() -> set[str]:
    with _lock:
        try:
            raw = _read_json(root() / IMPORTED)
        except (OSError, ValueError):
            return set()
    keys = raw.get("keys") if isinstance(raw, dict) else None
    return {k for k in keys if isinstance(k, str)} if isinstance(keys, list) else set()


def orphans(existing: Iterable[str]) -> list[dict[str, Any]]:
    """Os vídeos próprios (`uploads/*/acervo`) de projetos que não existem mais, por projeto: `{project_id, files:
    [{name, size}], bytes}`. `existing`: os ids dos projetos do banco. O que já veio para a biblioteca (pelo conteúdo)
    não aparece mais: o original fica na pasta, e o aviso não se repete."""
    alive = set(existing)
    base = get_settings().uploads_dir
    if not base.is_dir():
        return []
    folders = [p.name for p in sorted(base.iterdir()) if p.name not in alive and _PROJECT_RE.fullmatch(p.name)]
    found = {name: files for name in folders if (files := _orphan_files(name))}
    if not found:
        return []
    known = library_keys() | _imported()
    out: list[dict[str, Any]] = []
    for project_id, files in found.items():
        left = [p for p in files if content_key(p) not in known]
        if left:
            listed = [{"name": p.name, "size": p.stat().st_size} for p in left]
            out.append({"project_id": project_id, "files": listed, "bytes": sum(f["size"] for f in listed)})
    return out


def import_orphans(project_id: str, collection: str) -> tuple[list[OwnVideo], int, list[str]]:
    """Copia para a biblioteca os vídeos do projeto apagado: (os que entraram, quantos já estavam, avisos dos que não
    deu). Nunca move nem apaga o original; o que já está na biblioteca, em qualquer coleção, é pulado pelo conteúdo."""
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise VideoError("Projeto inválido.")
    with _import_lock:
        return _import(project_id, collection)


def _import(project_id: str, collection: str) -> tuple[list[OwnVideo], int, list[str]]:
    files = _orphan_files(project_id)
    if not files:
        raise VideoError("Este projeto não tem vídeos guardados.")
    known = library_keys()
    saved: list[OwnVideo] = []
    warnings: list[str] = []
    skipped = 0
    for src in files:
        try:
            key = content_key(src)
            if key in known:
                skipped += 1
                continue
            saved.append(add_file(src, collection))
            known.add(key)
        except NoSpace as exc:
            warnings.append(str(exc))
            break  # os próximos também não cabem
        except (VideoError, OSError) as exc:
            warnings.append(f"{src.name}: {exc}" if src.name not in str(exc) else str(exc))
    if saved:
        with _lock:
            keys = _imported() | {key_of(v) for v in saved}
            _write_json(root() / IMPORTED, {"version": 1, "keys": sorted(k for k in keys if k)})
    return saved, skipped, warnings

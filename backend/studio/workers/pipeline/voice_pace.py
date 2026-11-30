"""Ritmo da voz da prévia calibrado pelo da voz do vídeo final.

A prévia narra com a voz local (Kokoro), que fala uns 15–25% mais rápido que a voz da API do final (no Short do
Atlas, 56,6 s × 65,4 s; no do Epicteto, 46 s × 57 s). As cenas do final ficavam mais longas que as da prévia e tudo o
que depende do tempo mudava: o clipe que congelava, o cartão que ficava mais tempo, o som que passava no orçamento.
Os testadores viam "o final diferente da prévia" (26/11/2026).

Na prévia, cada trecho de narração é esticado (`atempo`, sem mudar o tom) para a duração que ele terá no final:

1. trecho com a gravação final no cache (o mesmo texto, a mesma voz): a duração exata dela;
2. trecho sem gravação final: a razão medida nos outros trechos deste projeto;
3. projeto sem nenhuma gravação final: a razão aprendida para o par de vozes (prévia → final) em outros projetos,
   ou, sem ela, a média do mesmo provedor final no mesmo idioma;
4. sem nada disso: a voz da prévia fica como está.

O aprendizado (passo 3) fica em `library/voice-pace.json`: toda build que acha trechos com as duas gravações
(prévia e final) atualiza a razão do par.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import UTC, datetime
from typing import Any

from studio.config import get_settings

log = logging.getLogger(__name__)

PACE_FILE = "voice-pace.json"
MIN_TEMPO, MAX_TEMPO = 0.7, 1.3
"""Limites do `atempo` aplicado à prévia (fora disso a voz soa arrastada ou apressada demais)."""
MIN_STEP = 0.02
"""Diferença menor que 2% não é aplicada (a prévia fica com a gravação original)."""
MIN_SPEECH_S = 1.0
ALPHA = 0.5
"""Peso da medida nova na razão aprendida (média móvel)."""
MAX_SAMPLES = 60
"""Medidas já contadas que cada par guarda (as mais antigas saem)."""
_LOCK = threading.Lock()


def voice_key(provider: str, voice: str | None, lang: str, speed: float | None) -> str:
    return f"{provider}|{voice or '-'}|{lang}|{round(float(speed or 1.0), 3)}"


def _provider_lang(key: str) -> tuple[str, str]:
    parts = key.split("|")
    return (parts[0], parts[2]) if len(parts) >= 3 else (key, "")


def _path():
    return get_settings().library_dir / PACE_FILE


def load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"pairs": {}}
    except (OSError, ValueError):
        return {"pairs": {}}


def clamp(tempo: float) -> float:
    """O tempo dentro dos limites; perto de 1, exatamente 1 (nada a esticar)."""
    tempo = max(MIN_TEMPO, min(MAX_TEMPO, tempo))
    return 1.0 if abs(tempo - 1.0) < MIN_STEP else round(tempo, 4)


def learn(preview_key: str, final_key: str, preview_s: float, final_s: float) -> None:
    """Atualiza a razão final/prévia do par de vozes com uma medida (as somas dos trechos com as duas gravações). A
    mesma medida só conta uma vez: cada prévia de um projeto já gravado a repetia, o peso do par crescia sozinho, a
    média do provedor andava e a prévia dos outros projetos mudava de duração a cada build (achado de 30/11)."""
    if preview_s < MIN_SPEECH_S or final_s < MIN_SPEECH_S:
        return
    ratio = final_s / preview_s
    if not 1 / MAX_TEMPO <= ratio <= 1 / MIN_TEMPO:
        return  # medida fora do que a prévia aplicaria: não vale como referência
    key = f"{preview_key} > {final_key}"
    sample = f"{preview_s:.2f}/{final_s:.2f}"
    with _LOCK:
        data = load()
        pairs = data.setdefault("pairs", {})
        entry = pairs.get(key) or {}
        samples = [s for s in entry.get("samples") or [] if isinstance(s, str)]
        if sample in samples:
            return
        n = int(entry.get("n") or 0)
        old = float(entry.get("ratio") or ratio)
        value = ratio if n == 0 else old + ALPHA * (ratio - old)
        pairs[key] = {"preview": preview_key, "final": final_key, "ratio": round(value, 4), "n": n + 1,
                      "samples": [*samples, sample][-MAX_SAMPLES:],
                      "updated": datetime.now(UTC).isoformat(timespec="seconds")}
        path = _path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("ritmo das vozes não gravado: %s", exc)


def learned_ratio(preview_key: str, final_key: str) -> tuple[float, str] | None:
    """A razão final/prévia aprendida: a do par exato ("voz") ou, sem ela, a média ponderada dos pares com o mesmo
    provedor de prévia e de final no mesmo idioma ("provedor"). None sem nenhuma medida."""
    pairs = (load().get("pairs") or {}).values()
    exact = next((p for p in pairs if p.get("preview") == preview_key and p.get("final") == final_key), None)
    if exact is not None:
        return float(exact["ratio"]), "voz"
    want = (_provider_lang(preview_key), _provider_lang(final_key))
    alike = [p for p in pairs if (_provider_lang(str(p.get("preview"))), _provider_lang(str(p.get("final")))) == want]
    total = sum(int(p.get("n") or 1) for p in alike)
    if not total:
        return None
    return sum(float(p["ratio"]) * int(p.get("n") or 1) for p in alike) / total, "provedor"


def plan(preview_s: dict[str, float], final_s: dict[str, float | None],
         fallback: tuple[float, str] | None) -> tuple[dict[str, float], str | None]:
    """Tempo de cada trecho da prévia (`preview_s`: durações da voz local; `final_s`: duração da gravação final no
    cache, None sem ela). Devolve ({trecho: tempo}, origem) — origem "final" quando todo trecho tem a gravação final,
    "projeto" quando parte tem, ou a da razão aprendida; None sem calibração."""
    known = {sid: d for sid, d in final_s.items() if d and preview_s.get(sid)}
    tempos: dict[str, float] = {}
    project_ratio = None
    if known:
        project_ratio = sum(known.values()) / sum(preview_s[sid] for sid in known)
    ratio, source = (project_ratio, "projeto") if project_ratio else (fallback or (None, None))
    for sid, dur in preview_s.items():
        if not dur:
            continue
        target = known.get(sid)
        if target:
            tempos[sid] = clamp(dur / target)
        elif ratio:
            tempos[sid] = clamp(1 / ratio)
    if known and len(known) == len([d for d in preview_s.values() if d]):
        source = "final"
    if not any(t != 1.0 for t in tempos.values()):
        return {}, None
    return tempos, source

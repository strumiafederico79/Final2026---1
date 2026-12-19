"""feedback_trainer.py — Fase 2 del feedback loop (recomendación LANDR-gap #4).

Fase 1 (feedback_store.py) recolecta {analysis, params, action} por master.
Esta fase 2 convierte ese dataset en un MODELO DE PRIORES: para cada bucket
de material (género perceptual / centroide tonal), la MEDIANA de los
parámetros de los masters ACCEPTED — es decir, "lo que funcionó en material
como este". Es el ranker más simple defendible con datos escasos (mediana es
robusta a outliers y no necesita el volumen de una red); cuando el dataset
crezca, la misma interface admite un modelo supervisado real sin cambiar
los consumidores.

Interface para el asistente:
    priors = get_param_priors(analysis_dict)   → {"eq4_gain_db": 1.5, ...}
    suggest = blend_with_priors(ai_params, priors, weight=0.3)

El asistente puede mezclar sus sugerencias con los priores (blend ponderado
hacia los aceptados históricamente). El entrenamiento se dispara manual:
    POST /ai/feedback/train  → stats + guarda data/feedback_model.json

Por qué mediana de aceptados y no un clasificador: con cientos de muestras
(un server que recién arranca a recolectar), un modelo por-parámetro no
generaliza; la mediana por bucket sí converge a algo útil con ~10-20
muestras por bucket y es imposible de sobreentrenar.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

try:
    from .feedback_store import FEEDBACK_FILE
except ImportError:  # pragma: no cover
    from feedback_store import FEEDBACK_FILE

logger = logging.getLogger(__name__)

MODEL_FILE = os.getenv("FEEDBACK_MODEL_FILE") or os.path.join(
    os.path.dirname(FEEDBACK_FILE or "."), "feedback_model.json")

# Mínimo de muestras accepted por bucket para publicar priores del bucket.
MIN_SAMPLES_PER_BUCKET = 5
# Peso por defecto del blend hacia los priores (0 = sólo IA, 1 = sólo históricos).
DEFAULT_BLEND_WEIGHT = 0.3

# Keys de análisis que definen el "bucket" de material. Se cuantizan para
# agrupar material similar sin fragmentar el dataset.
_BUCKET_FEATURES = {
    "spectral_centroid_hz": 1000.0,   # buckets de 1 kHz
    "lufs": 3.0,                       # buckets de 3 LU
}
# Parámetros que NO se learnen (el usuario los controla directamente):
# loudness targets, bypasses de stages artísticas, formato de salida.
_EXCLUDED_PARAMS = {
    "use_lufs_normalize", "target_lufs", "target_peak", "output_format",
    "limiter_bypass", "comp_bypass", "nr_bypass",
}


def _bucket_key(analysis: dict) -> Tuple:
    """Clave de bucket cuantizada: (centroid//1000, lufs//3)."""
    parts = []
    for feat, quant in _BUCKET_FEATURES.items():
        v = analysis.get(feat)
        try:
            v = float(v) if v is not None else -999.0
        except (TypeError, ValueError):
            v = -999.0
        parts.append(int(np.floor(v / quant)) if np.isfinite(v) else -999)
    return tuple(parts)


def load_events() -> List[dict]:
    """Lee el JSONL de feedback (todas las acciones)."""
    events: List[dict] = []
    if not os.path.isfile(FEEDBACK_FILE):
        return events
    try:
        with open(FEEDBACK_FILE, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except Exception:
        logger.exception("feedback_trainer: no se pudo leer %s", FEEDBACK_FILE)
    return events


def train_prior_model(min_samples: int = MIN_SAMPLES_PER_BUCKET) -> dict:
    """Entrena el modelo de priores: mediana de params de ACCEPTED por bucket.

    Devuelve {"model": {...}, "stats": {...}} y guarda MODEL_FILE.
    """
    events = load_events()
    accepted = [e for e in events if e.get("action") == "accepted"]
    remastered = [e for e in events if e.get("action") == "remastered"]

    # accepted por bucket
    buckets: Dict[Tuple, List[dict]] = {}
    for ev in accepted:
        params = {k: v for k, v in (ev.get("params") or {}).items()
                  if k not in _EXCLUDED_PARAMS and isinstance(v, (int, float))}
        if not params:
            continue
        buckets.setdefault(_bucket_key(ev.get("analysis") or {}), []).append(params)

    model_buckets = {}
    for key, param_dicts in buckets.items():
        if len(param_dicts) < min_samples:
            continue
        # Unión de keys presentes; NaN donde un evento no lo trajo.
        keys = sorted(set().union(*[set(d) for d in param_dicts]))
        priors = {}
        for k in keys:
            vals = [d[k] for d in param_dicts if k in d]
            if len(vals) >= min_samples:
                priors[k] = round(float(np.median(vals)), 3)
        if priors:
            model_buckets["|".join(str(x) for x in key)] = priors

    model = {
        "version": 1,
        "trained_at": round(time.time(), 3),
        "n_accepted": len(accepted),
        "n_remastered": len(remastered),
        "min_samples_per_bucket": min_samples,
        "buckets": model_buckets,
    }
    try:
        os.makedirs(os.path.dirname(MODEL_FILE), exist_ok=True)
        with open(MODEL_FILE, "w", encoding="utf-8") as fh:
            json.dump(model, fh, ensure_ascii=False, indent=1)
    except Exception:
        logger.exception("feedback_trainer: no se pudo guardar %s", MODEL_FILE)

    return {
        "model": model,
        "stats": {
            "total_events": len(events),
            "accepted": len(accepted),
            "remastered": len(remastered),
            "buckets_published": len(model_buckets),
            "model_file": MODEL_FILE,
            "enough_data": len(accepted) >= min_samples,
        },
    }


def load_model() -> Optional[dict]:
    try:
        with open(MODEL_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def get_param_priors(analysis: dict) -> Dict[str, float]:
    """Priors del bucket del material dado (vacío si no hay modelo/datos)."""
    model = load_model()
    if not model or not model.get("buckets"):
        return {}
    key = "|".join(str(x) for x in _bucket_key(analysis))
    # Bucket exacto; si no existe, el más cercano en LUFS (última componente).
    if key in model["buckets"]:
        return dict(model["buckets"][key])
    my_lufs = key.split("|")[-1]
    best, best_d = None, 1 << 30
    for bkey in model["buckets"]:
        try:
            d = abs(int(bkey.split("|")[-1]) - int(my_lufs))
        except (ValueError, IndexError):
            continue
        if d < best_d:
            best, best_d = bkey, d
    return dict(model["buckets"][best]) if best is not None else {}


def blend_with_priors(ai_params: dict, priors: Dict[str, float],
                      weight: float = DEFAULT_BLEND_WEIGHT) -> dict:
    """Mezcla las sugerencias de la IA con los priores aprendidos.

    weight=0 → sólo IA; weight=1 → sólo el histórico aceptado. Default 0.3:
    el histórico inclina pero no dicta (los priores son mediana de lo que
    ya funcionó, no una verdad absoluta).
    """
    if not priors or weight <= 0:
        return dict(ai_params)
    weight = float(np.clip(weight, 0.0, 1.0))
    out = dict(ai_params)
    for k, prior in priors.items():
        ai_val = out.get(k)
        if isinstance(ai_val, (int, float)) and np.isfinite(ai_val):
            out[k] = round(float(ai_val) * (1.0 - weight) + float(prior) * weight, 3)
        else:
            # La IA no sugirió nada para este param y el histórico sí → el
            # prior entra como valor base.
            out[k] = prior
    return out


__all__ = [
    "train_prior_model",
    "load_events",
    "get_param_priors",
    "blend_with_priors",
    "load_model",
    "MIN_SAMPLES_PER_BUCKET",
    "DEFAULT_BLEND_WEIGHT",
    "MODEL_FILE",
]

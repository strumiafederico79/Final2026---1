"""Remaster probe / análisis de masters viejos — roadmap #15.

El usuario sube un archivo YA masterizado y el sistema estima qué le hicieron
(limitación, compresión, balance tonal, DC, mono) y propone una restauración.

Dos funciones, separación clara de responsabilidades:
  - analyze_mastered_file(audio, sr): MEDICIÓN real, con las mismas funciones
    de mastering.py que usa la cadena (measure_lufs_integrated, true_peak_dbfs,
    spectral_energy_at_bands, stereo_correlation, measure_dc_offset). Nada de
    heurísticas acá: números medidos.
  - build_remaster_proposal(probe): INTERPRETACIÓN puramente heurística
    (reglas claras, sin Gemini — la interpretación IA puede sumarse después
    encima de este dict). Devuelve hallazgos + params sugeridos; es una
    PROPUESTA para el front, nunca un render.

Heurística de limitación (por qué no alcanza con clipping_ratio):
  clipping_ratio() de mastering.py usa threshold ABSOLUTO (|x| >= 0.999), así
  que un master limitado a -0.5 dBFS da 0.0 aunque esté aplastado. Acá el
  techo se mide RELATIVO al pico del propio archivo:
  - pct_clavadas: muestras IGUALES al pico global (tolerancia 1e-4). Firma del
    clip duro: todas las muestras recortadas comparten el valor EXACTO del
    techo; un material limpio casi no las tiene (un seno deja ~3% por
    geometría de la sinusoide cerca del máximo).
  - pct_cerca: muestras a menos de 0.1 dB del pico. Un seno limpio deja ~9.7%
    (linea de base conocida), un limiter con release deja mucho más (meseta
    redondeada). Se descuenta esa línea de base antes de puntuar.
"""
from __future__ import annotations

import numpy as np

try:
    from .mastering import (
        measure_dc_offset,
        measure_lufs_integrated,
        spectral_energy_at_bands,
        stereo_correlation,
        true_peak_dbfs,
    )
except ImportError:  # pragma: no cover - ejecucion directa de scripts
    from mastering import (
        measure_dc_offset,
        measure_lufs_integrated,
        spectral_energy_at_bands,
        stereo_correlation,
        true_peak_dbfs,
    )

# Bandas fijas (Hz) para el balance tonal. Fijas (no log-spaced hasta
# nyquist) para poder comparar el probe contra propuestas aunque los archivos
# tengan sample rates distintos — mismo criterio que spectral_energy_at_bands.
REMASTER_BANDS: list = [
    (20.0, 80.0),
    (80.0, 250.0),
    (250.0, 2000.0),
    (2000.0, 6000.0),
    (6000.0, 20000.0),
]
REMASTER_BAND_NAMES: list = ["sub_graves", "graves", "medios", "presencia", "agudos"]

# Umbrales de las heurísticas (en un solo lugar para que el front pueda
# mostrar "cómo se calculó" y para que los tests los referencien).
LIMITING_STRONG = 0.6
LIMITING_MODERATE = 0.3
CREST_COMPRESION_DB = 6.0      # crest < 6 dB → compresión fuerte
BAND_IMBALANCE_DB = 3.0        # desbalance tonal significativo
DC_OFFSET_MAX = 0.001
CORRELATION_MONO_MIN = 0.2     # debajo de esto la imagen colapsa en mono


def _as_channels_first(audio: np.ndarray) -> np.ndarray:
    """Normaliza a (canales, muestras). soundfile devuelve (n, ch); el DSP del
    repo trabaja channels-first (mismo convenio que /normalize-streaming-target)."""
    a = np.asarray(audio)
    if a.ndim == 2 and a.shape[0] > a.shape[1] and a.shape[1] <= 8:
        return a.T
    return a


def _limiting_severity(mono: np.ndarray) -> tuple[float, float]:
    """Severidad de limitación/clipping (0-1) + % de muestras clavadas al techo.

    Ver docstring del módulo para la justificación de las dos métricas."""
    peak = float(np.max(np.abs(mono))) if mono.size else 0.0
    if peak < 1e-6:
        return 0.0, 0.0
    abs_mono = np.abs(mono)
    # Muestras clavadas: iguales al pico dentro de una tolerancia relativa
    # minúscula (1e-4). Con max(1.0, peak) la tolerancia no se desinfla si el
    # archivo viene muy bajo de nivel.
    pct_clavadas = float(np.mean(abs_mono >= peak - 1e-4 * max(1.0, peak)))
    # Muestras a menos de 0.1 dB del techo (la meseta del limiter).
    pct_cerca = float(np.mean(abs_mono >= peak * 10.0 ** (-0.1 / 20.0)))
    severidad = min(1.0, 2.0 * pct_clavadas + 0.8 * max(0.0, pct_cerca - 0.12))
    return severidad, pct_clavadas


def analyze_mastered_file(audio, sr: int) -> dict:
    """Mide un archivo ya masterizado. `audio` en (canales, muestras) o mono 1D.

    Devuelve SOLO escalares/listas de escalares (persistible a JSON tal cual,
    mismo criterio que chain_meters)."""
    a = _as_channels_first(np.asarray(audio, dtype=np.float64))
    if a.ndim == 1:
        a = a[np.newaxis, :]
    if a.ndim != 2 or a.shape[0] < 1 or a.shape[1] < 16:
        raise ValueError("Audio demasiado corto o con forma invalida")
    sr = int(sr)
    if sr <= 0:
        raise ValueError("Sample rate invalido")
    mono = a.mean(axis=0)
    n = mono.size

    lufs = float(measure_lufs_integrated(a, sr))
    tp = float(true_peak_dbfs(a, sr))

    # Crest factor global (pico muestral - RMS) y percentil 10 del crest por
    # ventana de 100 ms: el p10 representa la parte MÁS comprimida del track
    # (el crest global promedia y esconde los pasajes aplastados).
    rms_db = float(20.0 * np.log10(np.sqrt(np.mean(mono ** 2)) + 1e-12))
    peak_db = float(20.0 * np.log10(np.max(np.abs(mono)) + 1e-12))
    crest = peak_db - rms_db
    win = max(1, int(sr * 0.1))
    n_win = n // win
    if n_win >= 4:
        blocks = mono[: n_win * win].reshape(n_win, win)
        rms_w = np.sqrt(np.mean(blocks ** 2, axis=1)) + 1e-12
        peak_w = np.max(np.abs(blocks), axis=1) + 1e-12
        crest_w = 20.0 * np.log10(peak_w) - 20.0 * np.log10(rms_w)
        crest_pctil = float(np.percentile(crest_w, 10))
    else:
        # Material demasiado corto para ventanas: el global es lo honesto.
        crest_pctil = crest

    band_balance = spectral_energy_at_bands(a, sr, REMASTER_BANDS)
    # Sanear bandas sin energía: con un material de banda angosta (p.ej. un
    # seno) el promedio espectral de las bandas vacías puede dar -inf (log de
    # 0). Se canonicen a -120 dB para que el probe sea estrictamente
    # serializable a JSON (Infinity no es JSON válido) y comparable.
    band_balance = [float(b) if np.isfinite(b) else -120.0 for b in band_balance]
    severidad, pct_clavadas = _limiting_severity(mono)
    dc = float(measure_dc_offset(a))
    corr = float(stereo_correlation(a)) if a.shape[0] == 2 else 1.0

    return {
        "lufs": round(lufs, 2),
        "true_peak": round(tp, 2),
        "crest": round(crest, 2),
        "crest_pctil": round(crest_pctil, 2),
        "band_balance": [round(float(b), 2) for b in band_balance],
        "band_names": list(REMASTER_BAND_NAMES),
        "limiting_severity": round(severidad, 3),
        "clipped_pct": round(pct_clavadas * 100.0, 2),
        "dc_offset": round(dc, 5),
        "correlation": round(corr, 3),
        "channels": int(a.shape[0]),
        "sample_rate": sr,
        "duration": round(n / sr, 3),
    }


def build_remaster_proposal(probe: dict) -> dict:
    """Interpreta un probe y propone restauración. PURAMENTE heurístico:
    reglas explícitas, sin llamadas a Gemini (la interpretación IA puede
    agregarse DESPUÉS leyendo este mismo dict).

    Los params sugeridos usan los MISMO nombres de kwargs de process_audio()
    para que el front pueda ofrecer "aplicar propuesta" mandándolos tal cual
    al /master existente. Toda EQ sugerida es moderada (|gain| <= 3 dB): el
    objetivo es restaurar, no re-masterizar distinto.
    """
    findings: list = []
    sugeridos: dict = {}

    lufs = float(probe.get("lufs", -100.0))
    sev = float(probe.get("limiting_severity", 0.0))
    clipped_pct = float(probe.get("clipped_pct", 0.0))
    crest = float(probe.get("crest", 12.0))
    crest_pctil = float(probe.get("crest_pctil", crest))
    band = [float(b) for b in (probe.get("band_balance") or [])]
    dc = float(probe.get("dc_offset", 0.0))
    corr = float(probe.get("correlation", 1.0))
    channels = int(probe.get("channels", 2))
    tp = float(probe.get("true_peak", 0.0))

    # 1) Limitación / techo alcanzado (la queja #1 de los masters viejos).
    if sev >= LIMITING_STRONG:
        findings.append(
            f"Limitacion fuerte: el techo se alcanzo en el {clipped_pct:.1f}% de las muestras "
            f"(severidad {sev:.2f}, pico en {tp:.1f} dBTP). El material fue clippeado o "
            "limitado agresivamente."
        )
        # Re-master con target LUFS menor: bajar ~3 LU respecto del actual,
        # acotado a -14 (target musical de streaming; un master a -4 LUFS no
        # puede "bajar 3 LU" y seguir siendo un master comercial — el punto
        # es devolverle dinámica, no cambiarle el formato).
        sugeridos["use_lufs_normalize"] = True
        sugeridos["target_lufs"] = round(min(lufs - 3.0, -14.0), 1)
        sugeridos["limiter_ceiling"] = round(10.0 ** (-1.0 / 20.0), 5)
        # Expansión transitoria leve: devuelve parte del punch que el limiter
        # aplastó (attack sube los transientes, sustain los hunde apenas).
        sugeridos["transient_attack"] = 0.15
        sugeridos["transient_sustain"] = -0.05
    elif sev >= LIMITING_MODERATE:
        findings.append(
            f"Limitacion moderada: {clipped_pct:.1f}% de las muestras cerca o en el techo "
            f"(severidad {sev:.2f})."
        )
        sugeridos["use_lufs_normalize"] = True
        sugeridos["target_lufs"] = round(min(lufs - 1.5, -14.0), 1)

    # 2) Compresión fuerte (crest bajo).
    if crest < CREST_COMPRESION_DB:
        findings.append(
            f"Compresion fuerte: crest factor {crest:.1f} dB (p10 por ventana de 100 ms: "
            f"{crest_pctil:.1f} dB). Un master musical sano vive entre 8 y 12 dB."
        )
        sugeridos.setdefault("comp_ratio", 2.5)   # si re-masteriza, compresión suave
        sugeridos.setdefault("glue_ratio", 1.5)

    # 3) Balance tonal (siempre contra los medios, la referencia del mix).
    if len(band) >= 5:
        sub_g, graves, medios, presencia, agudos = band[:5]
        low_dominante = max(sub_g, graves)
        if low_dominante - medios > BAND_IMBALANCE_DB:
            findings.append(
                f"Balance tonal inclinado a graves: superan a los medios en "
                f"{low_dominante - medios:.1f} dB."
            )
            sugeridos["low_shelf_gain_db"] = -2.5
            sugeridos["low_shelf_freq_hz"] = 120.0
        elif medios - low_dominante > BAND_IMBALANCE_DB:
            findings.append(
                f"Cuerpo ausente: los medios superan a los graves en {medios - low_dominante:.1f} dB."
            )
            sugeridos["low_shelf_gain_db"] = 1.5
            sugeridos["low_shelf_freq_hz"] = 120.0
        if agudos - medios > BAND_IMBALANCE_DB:
            findings.append(
                f"Balance tonal inclinado a agudos: superan a los medios en {agudos - medios:.1f} dB."
            )
            sugeridos["high_shelf_gain_db"] = -2.0
            sugeridos["high_shelf_freq_hz"] = 8000.0
        elif medios - agudos > 2.0 * BAND_IMBALANCE_DB:
            findings.append(
                f"Agudos apagados: los medios superan a los agudos en {medios - agudos:.1f} dB."
            )
            sugeridos["high_shelf_gain_db"] = 1.5
            sugeridos["high_shelf_freq_hz"] = 9000.0

    # 4) Higiene de señal.
    if abs(dc) > DC_OFFSET_MAX:
        findings.append(
            f"DC offset detectado ({dc:.4f}): conviene filtrarlo antes de re-masterizar."
        )
        sugeridos.setdefault("hp_cutoff", 40.0)
    if channels >= 2 and corr < CORRELATION_MONO_MIN:
        findings.append(
            f"Correlacion estereo baja ({corr:.2f}): la imagen puede colapsar o "
            "cancelarse en reproduccion mono."
        )
        sugeridos["low_end_mono_amount"] = 1.0
        sugeridos["low_end_mono_freq"] = 120.0
    if lufs > -9.0:
        findings.append(
            f"Loudness extremo ({lufs:.1f} LUFS): muy por encima de los targets de "
            "streaming (-14 a -16 LUFS)."
        )

    if not findings:
        findings.append(
            "Sin problemas relevantes detectados: el material esta dentro de rangos "
            "sanos de loudness, dinamica y balance tonal."
        )

    resumen = (
        f"Probe: {lufs:.1f} LUFS, {tp:.1f} dBTP, crest {crest:.1f} dB, "
        f"limitacion {sev:.2f}. Propuesta con {len(findings)} hallazgo(s) y "
        f"{len(sugeridos)} parametro(s) sugerido(s)."
    )
    return {
        "findings": findings,
        "suggested_params": sugeridos,
        "suggested_target_lufs": sugeridos.get("target_lufs"),
        "summary": resumen,
    }

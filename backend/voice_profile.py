"""Modo "voz hablada" (podcast/voz) — roadmap #14.

Un preset de cadena pre-configurado para voz hablada, distinto del musical.
Vive en un módulo propio (NO en mastering.py) por dos razones:
  (a) mastering.py es crítico (7900+ líneas) y el preset no es DSP, es
      configuración — mezclarlos solo engorda el módulo caliente.
  (b) única fuente de verdad: el endpoint GET /voice/preset y el merge de
      voz en routers/mastering.py (_apply_voice_mode) leen EXACTAMENTE este
      dict, así que lo que el front muestra es lo que el motor aplica.

Todas las keys de VOICE_OVER_PARAMS son kwargs reales de process_audio() /
apply_mastering_chain() — test_voice_mode.py lo aserta contra la firma para
que un renombre futuro en el motor rompa el test y no la cadena en silencio.

Decisiones de diseño (por qué estos valores):
  - target_lufs -16: estándar de facto para podcast/voz (Spotify/Apple
    recomiendan -16 LUFS estéreo para podcasts; el musical usa -14).
  - Techo -1.5 dBTP (limiter_ceiling lineal 10^(-1.5/20)): la voz se
    escucha en parlantes de celular y en mono; margen extra de true peak
    evita clipping en DACs baratos (misma lógica que el limiter TP del
    motor, ver docstring de limiter()).
  - De-esser agresivo (dynamic_eq_band en 6 kHz, ratio 4): el de-esser de
    la cadena ES el dynamic EQ de banda única (etapa 7 de
    apply_mastering_chain); threshold_db es RELATIVO al RMS de la banda
    (ver dynamic_eq_band BUGFIX 2), así que -20 significa "dispara 20 dB
    sobre el RMS medio de la banda de 6 kHz".
  - Compresión de voz: ratio 2.5 (rango pedido 2.5-3), attack 3 ms (rápido,
    doma transitorias de consonantes sin aplastar la palabra), release
    150 ms. Threshold -18 dBFS absoluto: un threshold más bajo (p.ej. -24)
    resta demasiada sonoridad al material de voz y el LUFS safety check del
    motor (max_iters=2 reintentos) no llega a converger al target; el
    carácter de "compresión de voz" lo dan el ratio moderado y el attack
    rápido.
  - Mono compatible: sin widening (mb_stereo_bypass=True, width 1.0) y con
    monofización de sub activa (low_end_mono_amount=1.0 bajo 120 Hz). La
    verificación de correlación es POST-proceso, no parte del preset: ver
    chequear_mono_compat().
  - Sin saturación musical: saturation_drive/saturation_mix en 0 y clipper
    en bypass — el clipper tapa las consonantes y la saturación pasa la voz
    a "radio".
  - Gate/expansión suave: la cadena actual NO tiene etapa de gate/expander
    (deuda del roadmap). No se simula con compresión (sería mentir en el
    preset); queda documentado en VOICE_OVER_META como pendiente. La
    limpieza de fondo entre palabras hoy la cubre noise_reduction
    (nr_*) si el usuario la activa encima.
"""
from __future__ import annotations

# Techo -1.5 dBTP en lineal (lo que acepta el motor; ver /master: el FE
# manda dB y el backend convierte con 10^(dB/20) — mismo convenio acá).
VOICE_CEILING_DBTP = -1.5
VOICE_LIMITER_CEILING = 10.0 ** (VOICE_CEILING_DBTP / 20.0)

# Preset completo del modo voz. SOLO keys que existen en la firma de
# process_audio() (testVoiceMode lo verifica) para que el merge de
# _apply_voice_mode nunca inyecte kwargs desconocidos.
VOICE_OVER_PARAMS: dict = {
    # ── Loudness ────────────────────────────────────────────────────────
    "use_lufs_normalize": True,
    "target_lufs": -16.0,
    # ── Limpieza ────────────────────────────────────────────────────────
    "hp_cutoff": 80.0,          # high-pass 80 Hz: saca plosivas/rumble
    "lp_bypass": True,          # sin low-pass (el air de la voz es útil)
    "nr_bypass": True,          # noise reduction opt-in, no forzado
    # ── Compresión de voz (banda ancha, etapa 5) ────────────────────────
    "comp_bypass": False,
    "comp_threshold_db": -18.0,
    "comp_ratio": 2.5,
    "comp_attack_ms": 3.0,
    "comp_release_ms": 150.0,
    "comp_makeup_db": 0.0,      # la normalización LUFS final fija el nivel
    # ── De-esser (dynamic EQ banda única, etapa 7) ──────────────────────
    "dyneq_bypass": False,
    "dyneq_freq": 6000.0,       # zona sibilante típica (5.5-6.5 kHz)
    "dyneq_q": 2.2,
    "dyneq_threshold_db": -20.0,  # relativo al RMS de la banda (ver docstring)
    "dyneq_ratio": 4.0,         # agresivo: la eses cantan en podcast
    "dyneq_attack_ms": 1.0,
    "dyneq_release_ms": 60.0,
    "dyneq_max_reduction_db": 10.0,
    # ── Sin procesado "musical" ─────────────────────────────────────────
    "mb_bypass": True,          # multibanda: innecesaria en voz
    "glue_bypass": True,        # glue: es un color de bus musical
    "saturation_drive": 0.0,
    "saturation_mix": 0.0,
    "clipper_bypass": True,     # el clipper tapa consonantes
    "transient_attack": 0.0,
    "transient_sustain": 0.0,
    "reverb_wet": 0.0,
    # ── Mono compatible ─────────────────────────────────────────────────
    "stereo_bypass": False,
    "stereo_width_amount": 1.0,      # sin widening
    "mb_stereo_bypass": True,        # sin multibanda estéreo
    "low_end_mono_amount": 1.0,      # sub por debajo de 120 Hz al centro
    "low_end_mono_freq": 120.0,
    # ── Limitador (siempre cierra la cadena) ────────────────────────────
    "limiter_bypass": False,
    "limiter_ceiling": round(VOICE_LIMITER_CEILING, 5),
}

# Documentación para el front (GET /voice/preset devuelve preset + meta).
# Strings, no lógica: el front puede mostrar esto como tooltip/ayuda.
VOICE_OVER_META: dict = {
    "nombre": "voz_hablada",
    "descripcion": (
        "Modo pre-configurado para voz hablada (podcast, doblaje, "
        "audiolibro): high-pass 80 Hz, compresion de voz 2.8:1 con attack "
        "rapido, de-esser agresivo en 6 kHz, sin saturacion musical, techo "
        "-1.5 dBTP y salida a -16 LUFS."
    ),
    "target_lufs": VOICE_OVER_PARAMS["target_lufs"],
    "techo_dbtp": VOICE_CEILING_DBTP,
    "mono_compatible": True,
    "gate_soportado": False,
    "gate_nota": (
        "La cadena actual no tiene etapa de gate/expander (deuda roadmap "
        "#14). La limpieza entre palabras queda como noise reduction "
        "opt-in (nr_bypass=False + nr_strength) encima del preset."
    ),
    "deesser": (
        "Dynamic EQ de banda unica en 6 kHz (etapa 7 de la cadena); el "
        "threshold es relativo al RMS de la banda, no absoluto."
    ),
    "chequeo_mono": (
        "Post-proceso: chequear_mono_compat(audio) devuelve la correlacion "
        "L/R; valores por debajo de 0.9 en voz indican material con fase "
        "que conviene revisar antes de publicar."
    ),
}

# Umbrales del chequeo de mono compat (voice/podcast: la voz vive en el
# centro; un master de voz deberia tener correlacion casi 1).
VOICE_MONO_CORRELATION_MIN = 0.9


def merge_voice_over_params(user_params: dict | None = None) -> dict:
    """Devuelve el preset de voz con los overrides del usuario encima.

    Semantica del merge (roadmap #14): el preset es BASE y el usuario GANA —
    cualquier key explicita (no None) de ``user_params`` pisa el preset. Las
    keys con valor None se descartan para que un placeholder vacio del front
    no borre una decision del preset.
    """
    merged = dict(VOICE_OVER_PARAMS)
    if user_params:
        merged.update({k: v for k, v in user_params.items() if v is not None})
    return merged


def chequear_mono_compat(audio) -> dict:
    """Chequeo de compatibilidad mono del preset de voz (roadmap #14).

    La voz hablada se consume en parlantes mono (celulares, smart speakers);
    el preset mantiene la imagen casi al centro y este chequeo verifica el
    resultado POST-cadena. Devuelve {'correlation': float, 'mono_ok': bool}.
    En mono (1 canal) la correlacion es trivialmente 1.0.
    """
    import numpy as np

    try:
        from .mastering import stereo_correlation
    except ImportError:  # pragma: no cover - ejecucion directa
        from mastering import stereo_correlation

    a = np.asarray(audio)
    if a.ndim == 2 and a.shape[0] > a.shape[1] and a.shape[1] <= 8:
        a = a.T  # convenio soundfile (n, ch) → channels-first
    corr = float(stereo_correlation(a)) if (a.ndim == 2 and a.shape[0] == 2) else 1.0
    return {
        "correlation": round(corr, 3),
        "mono_ok": bool(corr >= VOICE_MONO_CORRELATION_MIN),
    }

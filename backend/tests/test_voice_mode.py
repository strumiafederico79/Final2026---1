"""Tests del modo "voz hablada" (podcast/voz) — roadmap #14.

Cubre:
  - Preset válido: todas las keys son kwargs reales de process_audio() (si el
    motor renombra un parámetro, el test rompe antes de que el merge inyecte
    kwargs desconocidos en silencio) y los valores clave del contrato de voz
    (-16 LUFS, high-pass 80, ratio 2.5-3, de-esser 5.5-6.5 kHz, techo -1.5 dBTP,
    sin saturación).
  - Merge: el usuario gana sobre el preset.
  - _apply_voice_mode (routers/mastering): flag on/off + techo de seguridad
    del limiter (min entre request y preset).
  - GET /voice/preset: 200 con auth, 401 sin auth.
  - La cadena corre con el preset completo sobre voz sintética (ruido
    band-pass con envolvente de palabras) sin NaN y aterriza a ±1 LU del
    target -16 (vía process_audio, que es el camino real con la normalización
    LUFS + safety check).
"""
import inspect

import numpy as np
import soundfile as sf

from voice_profile import (
    VOICE_CEILING_DBTP,
    VOICE_MONO_CORRELATION_MIN,
    VOICE_OVER_META,
    VOICE_OVER_PARAMS,
    chequear_mono_compat,
    merge_voice_over_params,
)


# ── helpers ──────────────────────────────────────────────────────────────────

def _voz_sintetica(dur: float = 4.0, sr: int = 22050, seed: int = 7, amp: float = 0.65) -> np.ndarray:
    """Habla simulada: ruido blanco filtrado 120-8000 Hz con envolvente de
    palabras (palabras de 0.15-0.5 s con modulación silábica ~4 Hz, pausas
    intermedias). Devuelve (2, n) estéreo duplicado, como una voz centrada.

    amp=0.65 por defecto ≈ -14.5 LUFS pre-cadena: el safety check del motor
    tiene max_iters=2, así que el test parte de un material ya cerca del
    target (igual que una voz bien grabada de la realidad) y la convergencia
    del test no depende de la paciencia del limitador."""
    from scipy.signal import butter, sosfiltfilt

    rng = np.random.default_rng(seed)
    n = int(sr * dur)
    voz = sosfiltfilt(butter(4, [120.0, 8000.0], btype="bandpass", fs=sr, output="sos"),
                      rng.standard_normal(n))
    env = np.zeros(n)
    i = 0
    while i < n:
        j = min(n, i + int(sr * rng.uniform(0.15, 0.5)))
        t = np.arange(j - i) / sr
        env[i:j] = 0.6 + 0.4 * np.abs(np.sin(2.0 * np.pi * 4.0 * t))
        i = j + int(sr * rng.uniform(0.05, 0.3))
    voz = voz * env
    voz = voz / (np.max(np.abs(voz)) + 1e-9) * amp
    return np.stack([voz, voz])


# ── preset ───────────────────────────────────────────────────────────────────

def test_preset_solo_keys_reales_de_process_audio():
    """Toda key del preset debe existir en la firma de process_audio."""
    from mastering import process_audio

    firma = set(inspect.signature(process_audio).parameters)
    desconocidas = set(VOICE_OVER_PARAMS) - firma
    assert not desconocidas, f"Keys del preset que process_audio no acepta: {desconocidas}"


def test_preset_valores_del_contrato_de_voz():
    assert VOICE_OVER_PARAMS["target_lufs"] == -16.0
    assert VOICE_OVER_PARAMS["use_lufs_normalize"] is True
    assert VOICE_OVER_PARAMS["hp_cutoff"] == 80.0
    # Compresión de voz: ratio 2.5-3, attack rápido
    assert 2.5 <= VOICE_OVER_PARAMS["comp_ratio"] <= 3.0
    assert VOICE_OVER_PARAMS["comp_attack_ms"] <= 5.0
    assert VOICE_OVER_PARAMS["comp_bypass"] is False
    # De-esser agresivo en la zona 5.5-6.5 kHz
    assert 5500.0 <= VOICE_OVER_PARAMS["dyneq_freq"] <= 6500.0
    assert VOICE_OVER_PARAMS["dyneq_bypass"] is False
    assert VOICE_OVER_PARAMS["dyneq_ratio"] >= 3.0
    # Sin saturación musical
    assert VOICE_OVER_PARAMS["saturation_drive"] == 0.0
    assert VOICE_OVER_PARAMS["clipper_bypass"] is True
    # Mono compatible
    assert VOICE_OVER_PARAMS["mb_stereo_bypass"] is True
    assert VOICE_OVER_PARAMS["stereo_width_amount"] == 1.0
    # Techo -1.5 dBTP (lineal, tolerancia de redondeo)
    esperado = 10.0 ** (VOICE_CEILING_DBTP / 20.0)
    assert abs(VOICE_OVER_PARAMS["limiter_ceiling"] - esperado) < 1e-4


def test_merge_usuario_gana():
    merged = merge_voice_over_params({"comp_ratio": 4.0, "target_lufs": -18.0, "hp_cutoff": None})
    assert merged["comp_ratio"] == 4.0          # override del usuario
    assert merged["target_lufs"] == -18.0       # override del usuario
    assert merged["dyneq_freq"] == VOICE_OVER_PARAMS["dyneq_freq"]  # base del preset
    assert merged["hp_cutoff"] == VOICE_OVER_PARAMS["hp_cutoff"]    # None se descarta


def test_chequear_mono_compat():
    sr = 8000
    t = np.arange(sr) / sr
    misma = np.stack([0.3 * np.sin(2 * np.pi * 220 * t)] * 2)
    res = chequear_mono_compat(misma)
    assert res["correlation"] > 0.99 and res["mono_ok"] is True
    mono = 0.3 * np.sin(2 * np.pi * 220 * t)
    assert chequear_mono_compat(mono)["correlation"] == 1.0
    # correlación mínima coherente con el chequeo
    assert VOICE_MONO_CORRELATION_MIN >= 0.0


# ── _apply_voice_mode (merge en la capa de routers) ─────────────────────────

def test_apply_voice_mode_activa_preset_y_techo():
    from routers.mastering import _apply_voice_mode

    p = _apply_voice_mode({
        "voice_mode": "true",
        "comp_ratio": 3.0,          # el usuario gana
        "ceiling_db": "-0.3",       # default del endpoint: NO debe pisa el preset
        "output_format": "wav",
    })
    assert "voice_mode" not in p and "mode" not in p  # flags consumidos
    assert p["comp_ratio"] == 3.0
    assert p["target_lufs"] == -16.0
    assert p["use_lufs_normalize"] is True
    assert "ceiling_db" not in p  # normalizado a limiter_ceiling
    assert p["limiter_ceiling"] <= VOICE_OVER_PARAMS["limiter_ceiling"] + 1e-9


def test_apply_voice_mode_techo_usuario_mas_estricto_gana():
    from routers.mastering import _apply_voice_mode

    p = _apply_voice_mode({"mode": "voice", "ceiling_db": "-2.0"})
    esperado = 10.0 ** (-2.0 / 20.0)
    assert abs(p["limiter_ceiling"] - esperado) < 1e-6  # el usuario pidió más bajo


def test_apply_voice_mode_apagado_no_inyecta_preset():
    from routers.mastering import _apply_voice_mode

    p = _apply_voice_mode({"voice_mode": "false", "target_lufs": -10.0})
    assert p == {"target_lufs": -10.0}  # ni el flag ni el preset quedan
    p2 = _apply_voice_mode({"target_lufs": -10.0})  # sin flag: intacto
    assert p2 == {"target_lufs": -10.0}


# ── endpoints ────────────────────────────────────────────────────────────────

def test_get_voice_preset_con_auth(client, auth_headers):
    resp = client.get("/voice/preset", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["preset"]["target_lufs"] == -16.0
    assert data["meta"]["nombre"] == "voz_hablada"
    assert data["meta"]["gate_soportado"] is False  # deuda documentada, no oculta


def test_get_voice_preset_sin_auth(clean_client):
    resp = clean_client.get("/voice/preset")
    assert resp.status_code in (401, 403)


# ── cadena completa con el preset sobre voz sintética ───────────────────────

def test_cadena_voz_sin_nan_y_lufs_en_target(tmp_path, monkeypatch):
    """process_audio con el preset completo sobre habla simulada: sin NaN y
    LUFS final dentro de ±1 del target -16 (el safety check converge)."""
    from mastering import process_audio

    sr = 22050
    voz = _voz_sintetica(dur=4.0, sr=sr, amp=0.5)
    assert np.all(np.isfinite(voz))

    wav = tmp_path / "voz_test.wav"
    sf.write(wav, voz.T, sr, subtype="PCM_16", format="WAV")

    # process_audio escribe la salida en ./processed relativo al cwd → se
    # corre con cwd en tmp_path para no ensuciar el repo (el output queda en
    # el tmp de pytest y se borra solo).
    monkeypatch.chdir(tmp_path)
    resultado = process_audio(str(wav), **merge_voice_over_params())

    audio_out, sr_out = sf.read(resultado["output_path"], always_2d=True)
    assert audio_out.size > 0
    assert np.all(np.isfinite(audio_out)), "La cadena produjo NaN/Inf con el preset de voz"

    lufs_final = float(resultado["analysis_after"]["lufs"])
    assert abs(lufs_final - (-16.0)) <= 1.0, f"LUFS final {lufs_final} fuera de -16±1"

    safety = resultado["chain_meters"]["lufs_safety"]
    assert safety["enabled"] is True
    assert safety["target_lufs"] == -16.0

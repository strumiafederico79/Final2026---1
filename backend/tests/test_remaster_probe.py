"""Tests del remaster probe (análisis de masters viejos) — roadmap #15.

Cubre:
  - analyze_mastered_file sobre materiales sintéticos:
      (a) seno limpio a -20 dBFS → limiting_severity BAJA, LUFS ≈ -20,
          true peak ≈ -20;
      (b) seno clippeado a -0.1 dBFS → limiting_severity ALTA + hallazgo de
          limitación presente en la propuesta.
  - Estructura del probe (bandas, escalares) y de la propuesta (hallazgos +
    params sugeridos con nombres de kwargs de process_audio).
  - POST /remaster/probe: 200 con auth (multipart real vía TestClient) y 401
    sin auth.
"""
import io
import math

import numpy as np
import soundfile as sf

from remaster_probe import (
    REMASTER_BAND_NAMES,
    analyze_mastered_file,
    build_remaster_proposal,
)

SR = 22050


def _seno(freq=1000.0, amp=0.1, dur=2.0, sr=SR, fase_r=0.0):
    t = np.arange(int(sr * dur)) / sr
    left = amp * np.sin(2 * np.pi * freq * t)
    right = amp * np.sin(2 * np.pi * freq * t + fase_r)
    return np.stack([left, right])


def _seno_clippeado(ceiling_db=-0.1, drive=1.3, freq=1000.0, dur=2.0, sr=SR):
    """Seno sobredimensionado y clipeado al techo: firma de un master
    limitado/clipeado (meseta plana en el techo)."""
    ceiling = 10.0 ** (ceiling_db / 20.0)
    x = _seno(freq=freq, amp=ceiling * drive, dur=dur, sr=sr)
    return np.clip(x, -ceiling, ceiling)


# ── medición ─────────────────────────────────────────────────────────────────

def test_seno_limpio_severity_baja():
    probe = analyze_mastered_file(_seno(amp=0.1), SR)  # 0.1 ≈ -20 dBFS
    assert probe["limiting_severity"] < 0.2, probe
    assert probe["clipped_pct"] < 5.0
    assert abs(probe["lufs"] - (-20.0)) < 1.5   # seno 1 kHz → LUFS ≈ pico dBFS
    assert abs(probe["true_peak"] - (-20.0)) < 0.5
    assert probe["crest"] > 2.0
    assert probe["duration"] == 2.0
    assert probe["sample_rate"] == SR


def test_seno_clippeado_severity_alta_y_hallazgo():
    probe = analyze_mastered_file(_seno_clippeado(), SR)
    assert probe["limiting_severity"] > 0.6, probe
    assert probe["clipped_pct"] > 20.0  # meseta clavada en el techo
    propuesta = build_remaster_proposal(probe)
    assert any("limitacion" in f.lower() for f in propuesta["findings"]), propuesta
    # la propuesta de limitación fuerte propone re-master más suave
    assert propuesta["suggested_params"].get("target_lufs", 0) < -10.0
    assert "transient_attack" in propuesta["suggested_params"]


def test_probe_estructura_completa():
    probe = analyze_mastered_file(_seno(fase_r=0.7), SR)
    for key in ("lufs", "true_peak", "crest", "crest_pctil", "band_balance",
                "limiting_severity", "dc_offset", "correlation", "sample_rate", "duration"):
        assert key in probe, key
    assert len(probe["band_balance"]) == len(REMASTER_BAND_NAMES) == 5
    # todo escalar serializable (nada de numpy como valor suelto, nada de inf/nan);
    # las listas son de floats (band_balance) o de strings (band_names)
    for v in probe.values():
        if isinstance(v, list):
            assert all(isinstance(b, (float, str)) for b in v)
            assert all(math.isfinite(b) for b in v if isinstance(b, float))
        elif isinstance(v, float):
            assert math.isfinite(v)


def test_proposal_band_balance_inclinado_a_graves():
    probe = {
        "lufs": -12.0, "true_peak": -0.2, "crest": 5.0, "crest_pctil": 4.0,
        "band_balance": [-2.0, 0.5, -6.0, -8.0, -12.0],  # graves >> medios
        "limiting_severity": 0.1, "clipped_pct": 0.0,
        "dc_offset": 0.0, "correlation": 0.9, "channels": 2,
        "sample_rate": SR, "duration": 120.0,
    }
    propuesta = build_remaster_proposal(probe)
    assert any("graves" in f.lower() for f in propuesta["findings"])
    eq = propuesta["suggested_params"]
    assert eq.get("low_shelf_gain_db", 0.0) < 0.0      # cut moderado
    assert all(abs(v) <= 3.5 for k, v in eq.items() if k.endswith("gain_db"))


def test_proposal_dc_offset_y_compresion():
    probe = {
        "lufs": -11.0, "true_peak": -0.5, "crest": 4.0, "crest_pctil": 3.5,
        "band_balance": [-10.0, -6.0, -7.0, -9.0, -14.0],
        "limiting_severity": 0.05, "clipped_pct": 0.0,
        "dc_offset": 0.02, "correlation": 0.95, "channels": 2,
        "sample_rate": SR, "duration": 90.0,
    }
    propuesta = build_remaster_proposal(probe)
    texto = " | ".join(propuesta["findings"]).lower()
    assert "dc offset" in texto
    assert "compresion fuerte" in texto          # crest 4 < 6
    params = propuesta["suggested_params"]
    assert params["hp_cutoff"] >= 40.0
    assert params["comp_ratio"] <= 3.0           # si re-masteriza: compresión suave


def test_proposal_material_sano():
    probe = analyze_mastered_file(_seno(amp=0.02), SR)  # ~-34 dBFS, sin techo
    propuesta = build_remaster_proposal(probe)
    assert isinstance(propuesta["findings"], list) and propuesta["findings"]
    assert isinstance(propuesta["suggested_params"], dict)
    assert "summary" in propuesta


# ── endpoint ─────────────────────────────────────────────────────────────────

def _wav_bytes(audio, sr=SR):
    buf = io.BytesIO()
    sf.write(buf, audio.T, sr, subtype="PCM_16", format="WAV")
    buf.seek(0)
    return buf.read()


def test_endpoint_probe_con_auth(client, auth_headers):
    resp = client.post(
        "/remaster/probe",
        headers=auth_headers,
        files={"file": ("master_viejo.wav", _wav_bytes(_seno(amp=0.1)), "audio/wav")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["probe"]["sample_rate"] == SR
    assert data["probe"]["channels"] == 2
    assert isinstance(data["proposal"]["findings"], list)
    assert "suggested_params" in data["proposal"]


def test_endpoint_probe_sin_auth(clean_client):
    resp = clean_client.post(
        "/remaster/probe",
        files={"file": ("master_viejo.wav", _wav_bytes(_seno(amp=0.1)), "audio/wav")},
    )
    assert resp.status_code in (401, 403)

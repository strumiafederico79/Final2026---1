"""Tests del reporte por etapa (stage_report) — roadmap #20 (parte backend).

apply_mastering_chain ahora acumula chain_meters["stage_report"]: una entrada
{stage, enabled, ...métricas} por etapa principal, SOLO con datos ya
calculados y solo escalares. El front lo consume para los tooltips de
"por qué suena así" en un punto del timeline.

Se verifica:
  - presencia y cap (<= 20 entradas, una por etapa);
  - etapas esperadas de una cadena típica (comp + de-esser + multibanda +
    glue + limiter siempre visibles, estén enabled o no);
  - TODOS los valores son escalares serializables (bool/int/float/str,
    finitos) — sin curvas ni arrays;
  - sobrevive _json_safe + json.dumps (preview_service persiste chain_meters
    a JSON con esa función, ver ~línea 593);
  - coherencia enabled/bypass (comp_bypass=True → entrada enabled=False).
"""
import json
import math

import numpy as np

from mastering import apply_mastering_chain
from preview_service import _json_safe

SR = 22050


def _estereo(dur=1.5, sr=SR):
    t = np.arange(int(sr * dur)) / sr
    left = 0.3 * np.sin(2 * np.pi * 220.0 * t) + 0.1 * np.sin(2 * np.pi * 3000.0 * t)
    right = 0.3 * np.sin(2 * np.pi * 220.0 * t + 0.5) + 0.1 * np.sin(2 * np.pi * 3000.0 * t)
    return np.stack([left, right])


def _run(audio=None, **overrides):
    kwargs = dict(
        comp_bypass=False, comp_threshold_db=-18.0, comp_ratio=2.5,
        dyneq_bypass=False, dyneq_freq=6000.0,
        mb_bypass=False, glue_bypass=False,
        saturation_drive=0.0,
        limiter_bypass=False,
    )
    kwargs.update(overrides)
    return apply_mastering_chain(audio if audio is not None else _estereo(), SR, **kwargs)


def test_stage_report_presente_con_etapas_esperadas():
    _, meters = _run()
    reporte = meters.get("stage_report")
    assert isinstance(reporte, list)
    assert 1 <= len(reporte) <= 20  # cap duro del roadmap
    stages = {e["stage"] for e in reporte}
    esperadas = {
        "input_gain", "filtros", "eq_correctiva", "dynamic_eq_reso",
        "compresor", "deesser", "multibanda", "glue", "clipper", "limitador",
    }
    assert esperadas <= stages, f"Faltan etapas: {esperadas - stages}"
    # sin etapas repetidas
    assert len(stages) == len(reporte)


def test_stage_report_solo_escalares_serializables():
    _, meters = _run()
    for entry in meters["stage_report"]:
        assert set(entry) >= {"stage", "enabled"}
        assert isinstance(entry["enabled"], bool)
        for k, v in entry.items():
            assert isinstance(v, (bool, int, float, str)), f"{entry['stage']}.{k} = {v!r} no es escalar"
            if isinstance(v, float):
                assert math.isfinite(v), f"{entry['stage']}.{k} no es finito"


def test_stage_report_sobrevive_json_safe_y_dumps():
    _, meters = _run()
    seguro = _json_safe(meters)
    # json.dumps es exactamente lo que preview_service hace al persistir
    # chain_meters (snapshot de preview); debe funcionar sin TypeErrors.
    reconstruido = json.loads(json.dumps(seguro))
    assert reconstruido["stage_report"] == meters["stage_report"]


def test_stage_report_refleja_bypass():
    _, meters_bypass = _run(comp_bypass=True, dyneq_bypass=True, mb_bypass=True, glue_bypass=True)
    por_stage = {e["stage"]: e for e in meters_bypass["stage_report"]}
    assert por_stage["compresor"]["enabled"] is False
    assert por_stage["deesser"]["enabled"] is False
    assert por_stage["multibanda"]["enabled"] is False
    assert por_stage["glue"]["enabled"] is False
    # el limitador SIEMPRE corre (cierra la cadena, no es opt-in)
    assert por_stage["limitador"]["enabled"] is True
    # y los umbrales configurados llegan al tooltip aunque la etapa esté en bypass
    assert por_stage["compresor"]["threshold_db"] == -18.0


def test_stage_report_metricas_de_gr_existen_cuando_activo():
    _, meters = _run()
    por_stage = {e["stage"]: e for e in meters["stage_report"]}
    # con la etapa activa, las métricas de GR que el compresor ya calculó
    # deben estar (no se inventan: vienen de comp_meters/gr_db)
    assert "gr_db" in por_stage["compresor"]
    assert por_stage["compresor"]["gr_db"] <= 0.0
    assert "freq_hz" in por_stage["deesser"] and por_stage["deesser"]["freq_hz"] == 6000.0
    assert "ceiling_db" in por_stage["limitador"]

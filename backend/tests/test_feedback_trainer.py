"""Tests del feedback trainer (recomendación LANDR-gap #4, fase 2).

Invariante: con masters ACCEPTED registrados para un bucket de material, el
trainer publica la mediana de sus params como priores, y el asistente
(blend_with_priors) se inclina hacia ellos sin dictar (weight < 1).
"""
import json
import os

import numpy as np
import pytest

import feedback_store as fs
import feedback_trainer as ft


@pytest.fixture()
def _synth_feedback(tmp_path, monkeypatch):
    """Dataset sintético: 6 accepted en un bucket, 2 en otro, 3 remastered."""
    fb_file = str(tmp_path / "feedback.jsonl")
    model_file = str(tmp_path / "feedback_model.json")
    monkeypatch.setattr(fs, "FEEDBACK_FILE", fb_file)
    monkeypatch.setattr(ft, "FEEDBACK_FILE", fb_file)
    monkeypatch.setattr(ft, "MODEL_FILE", model_file)

    # Bucket A: centroid 3.5 kHz, LUFS -14 (bucket key: (3, -5))
    for i in range(6):
        fs.record_feedback(
            "accepted",
            analysis_features={"spectral_centroid_hz": 3500.0, "lufs": -14.0 - 0.5 * (i % 2)},
            applied_params={"eq4_gain_db": 1.0 + 0.1 * i, "comp_ratio": 3.5, "stereo_width_amount": 1.1},
            user_email="u@t",
        )
    # Bucket B: material brillante
    for _ in range(5):
        fs.record_feedback(
            "accepted",
            analysis_features={"spectral_centroid_hz": 6500.0, "lufs": -10.0},
            applied_params={"eq4_gain_db": -0.5, "comp_ratio": 2.5},
        )
    # Remastered: no cuentan como accepted
    for _ in range(3):
        fs.record_feedback(
            "remastered",
            analysis_features={"spectral_centroid_hz": 3500.0, "lufs": -14.0},
            applied_params={"eq4_gain_db": 9.0},
        )
    yield {"bucket_a": {"spectral_centroid_hz": 3500.0, "lufs": -14.0},
           "bucket_b": {"spectral_centroid_hz": 6500.0, "lufs": -10.0}}


def test_trainer_publishes_median_of_accepted(_synth_feedback):
    result = ft.train_prior_model(min_samples=5)
    assert result["stats"]["accepted"] == 11
    assert result["stats"]["remastered"] == 3
    assert result["stats"]["buckets_published"] == 2
    # Bucket A: mediana de eq4_gain_db de [1.0..1.5] = 1.25 (i=0..5)
    priors_a = ft.get_param_priors(_synth_feedback["bucket_a"])
    assert abs(priors_a["eq4_gain_db"] - 1.25) < 0.01
    assert priors_a["comp_ratio"] == 3.5
    # El remastered con eq4=9.0 NO contamina la mediana.
    assert priors_a["eq4_gain_db"] < 2.0


def test_priors_bucket_resolution(_synth_feedback):
    ft.train_prior_model(min_samples=5)
    # Material del mismo bucket (aunque no idéntico) → mismos priores.
    priors = ft.get_param_priors({"spectral_centroid_hz": 3400.0, "lufs": -13.2})
    assert "eq4_gain_db" in priors
    # Bucket distinto → los priores del otro bucket.
    priors_b = ft.get_param_priors({"spectral_centroid_hz": 6600.0, "lufs": -9.5})
    assert priors_b["comp_ratio"] == 2.5


def test_blend_inclines_without_dictating(_synth_feedback):
    """blend 30%: la IA sugiere 0.0, el histórico 1.25 → resultado ~0.375."""
    ft.train_prior_model(min_samples=5)
    priors = ft.get_param_priors(_synth_feedback["bucket_a"])
    ai_params = {"eq4_gain_db": 0.0, "comp_ratio": 4.0, "nuevo_sin_prior": 7}
    blended = ft.blend_with_priors(ai_params, priors, weight=0.3)
    assert abs(blended["eq4_gain_db"] - 0.375) < 0.001
    assert abs(blended["comp_ratio"] - (4.0 * 0.7 + 3.5 * 0.3)) < 0.001
    # Params sin prior se preservan intactos.
    assert blended["nuevo_sin_prior"] == 7


def test_trainer_without_data_publishes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "FEEDBACK_FILE", str(tmp_path / "nope.jsonl"))
    monkeypatch.setattr(ft, "FEEDBACK_FILE", str(tmp_path / "nope.jsonl"))
    monkeypatch.setattr(ft, "MODEL_FILE", str(tmp_path / "nope_model.json"))
    result = ft.train_prior_model()
    assert result["model"]["buckets"] == {}
    assert not result["stats"]["enough_data"]
    assert ft.get_param_priors({"spectral_centroid_hz": 3000, "lufs": -14}) == {}

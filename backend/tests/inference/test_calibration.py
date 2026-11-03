"""R9: temperature scaling recovers a known over-confidence and lowers the calibration error."""

import torch

from inference.calibration import calibrate, expected_calibration_error, fit_temperature


def _overconfident(n: int = 4000, classes: int = 10, true_t: float = 3.0):
    generator = torch.Generator().manual_seed(0)
    calibrated = torch.randn(n, classes, generator=generator) * 2
    labels = torch.distributions.Categorical(logits=calibrated).sample()
    return calibrated * true_t, labels  # logits 3x too sharp


def test_the_fitted_temperature_undoes_a_known_overconfidence():
    logits, labels = _overconfident()
    assert abs(fit_temperature(logits, labels) - 3.0) < 0.3


def test_calibration_lowers_the_ece_and_keeps_the_ranking():
    logits, labels = _overconfident()
    result = calibrate(logits, labels)
    assert result["ece_after"] < result["ece_before"]
    assert result["ece_after"] <= 0.05  # the prd/03 §10.2 gate
    t = result["temperature"]
    assert torch.equal((logits / t).argmax(dim=1), logits.argmax(dim=1))


def test_a_perfectly_calibrated_model_has_a_small_ece():
    probs = torch.tensor([[0.9, 0.1]] * 10)
    labels = torch.tensor([0] * 9 + [1])
    assert expected_calibration_error(probs, labels) < 1e-6

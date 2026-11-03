"""
inference/calibration.py
========================

WHY THIS FILE EXISTS
--------------------
The decision rules trust a 0.60 confidence (prd/03 §3.5). That only means something if a 0.60
is right about 60% of the time, so every model is calibrated before it's registered (R9):
temperature scaling on the validation split, with the expected calibration error reported
before and after (prd/03 §10.1) and gated at 0.05 (§10.2).

HOW IT WORKS
------------
- `fit_temperature`: the single `T > 0` minimising the negative log-likelihood of
  `softmax(logits / T)`, fitted on log T with L-BFGS so T stays positive. Dividing every
  logit by one number never changes which class wins, so accuracy is untouched.
- `expected_calibration_error`: confidences in 15 equal bins; the average gap between each
  bin's accuracy and its mean confidence, weighted by the bin's share of samples.
- `training/calibrate.py` runs both on a saved validation run and writes `temperature` for
  `scripts/register_model.py --temperature T --calibrated`.
"""

from __future__ import annotations

import torch


def fit_temperature(logits: torch.Tensor, labels: torch.Tensor, steps: int = 200) -> float:
    log_t = torch.zeros(1, requires_grad=True)
    optimiser = torch.optim.LBFGS([log_t], lr=0.1, max_iter=steps)
    loss_fn = torch.nn.CrossEntropyLoss()

    def closure() -> torch.Tensor:
        optimiser.zero_grad()
        loss = loss_fn(logits / log_t.exp(), labels)
        loss.backward()
        return loss

    optimiser.step(closure)
    return float(log_t.exp().item())


def expected_calibration_error(probs: torch.Tensor, labels: torch.Tensor, bins: int = 15) -> float:
    confidence, predicted = probs.max(dim=1)
    correct = predicted.eq(labels).float()
    edges = torch.linspace(0, 1, bins + 1)
    ece = torch.zeros(1)
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        in_bin = (confidence > lo) & (confidence <= hi)
        share = in_bin.float().mean()
        if share > 0:
            ece += (confidence[in_bin].mean() - correct[in_bin].mean()).abs() * share
    return float(ece.item())


def calibrate(logits: torch.Tensor, labels: torch.Tensor) -> dict[str, float]:
    """The temperature and the ECE before and after, for the model's registration metrics."""
    t = fit_temperature(logits, labels)
    return {
        "temperature": round(t, 4),
        "ece_before": round(expected_calibration_error(logits.softmax(dim=1), labels), 4),
        "ece_after": round(expected_calibration_error((logits / t).softmax(dim=1), labels), 4),
    }

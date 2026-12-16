"""Small CPU classifier; frozen JSON weights, never a trading predictor."""

from __future__ import annotations

from copy import deepcopy
from statistics import fmean, pstdev
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.integrations.supervised_adapters import calibration_partition
from alodbe.ai.supervised import FEATURES, evaluate, make_split

HIDDEN = 16
EPOCHS = 32
PATIENCE = 5
SEED = 42
CLIP = 10.0


def fit_scaler(rows):
    means = {f: fmean(s.x[f] for s in rows) for f in FEATURES}
    scales = {f: max(pstdev(s.x[f] for s in rows), 1e-12) for f in FEATURES}
    return means, scales


def normalized(row, means, scales):
    return [max(-CLIP, min(CLIP, (row.x[f] - means[f]) / scales[f])) for f in FEATURES]


def train_pytorch(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    if params:
        raise ValueError("supervised_v1_requires_fixed_default_parameters")
    split = make_split(dataset)
    import torch
    from torch import nn

    fitting, stopping = calibration_partition(split.train)
    means, scales = fit_scaler(fitting)

    def matrix(rows):
        return torch.tensor(
            [normalized(s, means, scales) for s in rows], dtype=torch.float32, device="cpu"
        )

    threads = torch.get_num_threads()
    try:
        torch.set_num_threads(1)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(SEED)
            model = nn.Sequential(nn.Linear(len(FEATURES), HIDDEN), nn.ReLU(), nn.Linear(HIDDEN, 1))
            optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
            loss_fn = nn.BCEWithLogitsLoss()
            x, x_stop = matrix(fitting), matrix(stopping)
            y = torch.tensor([s.y for s in fitting], dtype=torch.float32)
            y_stop = torch.tensor([s.y for s in stopping], dtype=torch.float32)
            best = None
            best_epoch, best_loss = 0, float("inf")
            for epoch in range(1, EPOCHS + 1):
                model.train()
                optimizer.zero_grad(set_to_none=True)
                loss = loss_fn(model(x).squeeze(-1), y)
                if not torch.isfinite(loss):
                    raise ValueError("nonfinite_torch_loss")
                loss.backward()
                optimizer.step()
                model.eval()
                with torch.no_grad():
                    held_loss = float(loss_fn(model(x_stop).squeeze(-1), y_stop))
                if held_loss < best_loss - 1e-6:
                    best_epoch, best_loss = epoch, held_loss
                    best = deepcopy(model.state_dict())
                elif epoch - best_epoch >= PATIENCE:
                    break
            if best is None:
                raise ValueError("nonfinite_torch_checkpoint")
            model.load_state_dict(best)
            model.eval()
            with torch.no_grad():
                validation = torch.sigmoid(model(matrix(split.validation))).flatten().tolist()
                test = torch.sigmoid(model(matrix(split.test))).flatten().tolist()
            weights = {k: v.detach().cpu().tolist() for k, v in model.state_dict().items()}
    finally:
        torch.set_num_threads(threads)

    metrics = evaluate(
        split, validation, test, "pytorch", str(torch.__version__), market_id=dataset.market_id
    )
    metrics.update(
        device="cpu",
        epochs=epoch,
        best_epoch=best_epoch,
        early_stopped=epoch < EPOCHS,
        checkpoint_validation_loss=best_loss,
        training_threads=1,
        hidden_units=HIDDEN,
    )
    artifact = {
        "format": "pytorch_mlp_snapshot_v1",
        "features": list(FEATURES),
        "means": means,
        "scales": scales,
        "clip": CLIP,
        "hidden_units": HIDDEN,
        "state": weights,
    }
    return TrainingResult(metrics, research_artifact=artifact)

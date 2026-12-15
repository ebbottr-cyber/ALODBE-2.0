"""Small CPU classifier; frozen JSON weights, never a trading predictor."""

from __future__ import annotations

from statistics import fmean, pstdev
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.supervised import FEATURES, evaluate, make_split

HIDDEN = 16
EPOCHS = 32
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

    means, scales = fit_scaler(split.train)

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
            x = matrix(split.train)
            y = torch.tensor([s.y for s in split.train], dtype=torch.float32)
            model.train()
            for _ in range(EPOCHS):
                optimizer.zero_grad(set_to_none=True)
                loss = loss_fn(model(x).squeeze(-1), y)
                if not torch.isfinite(loss):
                    raise ValueError("nonfinite_torch_loss")
                loss.backward()
                optimizer.step()

            model.eval()
            with torch.no_grad():
                validation = torch.sigmoid(model(matrix(split.validation))).flatten().tolist()
                test = torch.sigmoid(model(matrix(split.test))).flatten().tolist()
            weights = {k: v.detach().cpu().tolist() for k, v in model.state_dict().items()}
    finally:
        torch.set_num_threads(threads)

    metrics = evaluate(split, validation, test, "pytorch", str(torch.__version__))
    metrics.update(device="cpu", epochs=EPOCHS, training_threads=1, hidden_units=HIDDEN)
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

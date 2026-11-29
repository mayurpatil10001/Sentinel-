"""
Optional deep autoencoder (architecture L3) — the ONLY place PyTorch is allowed.

Off unless ENABLE_DEEP=true AND PyTorch is installed. Trains from random
initialisation on local data only (no weights from elsewhere), uses the GPU when
available. Input: 20-day windows of L1 residual features, flattened;
reconstruction error is the anomaly score, per-feature error the attribution.
Weights are kept as JSON lists (state_dict), never a binary checkpoint.
"""
from __future__ import annotations

import os

import numpy as np

WINDOW = 20


def torch_available() -> bool:
    try:
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def enabled() -> bool:
    return os.environ.get("ENABLE_DEEP", "false").strip().lower() in ("1", "true", "yes") and torch_available()


class SequenceAutoencoder:
    def __init__(self, n_features: int, window: int = WINDOW, hidden: int = 32, seed: int = 7):
        if not torch_available():
            raise RuntimeError("The deep autoencoder needs PyTorch (optional; set ENABLE_DEEP=true after installing).")
        import torch
        from torch import nn

        torch.manual_seed(seed)
        self.n_features, self.window = n_features, window
        d = n_features * window
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.net = nn.Sequential(nn.Linear(d, hidden), nn.ReLU(), nn.Linear(hidden, hidden // 2), nn.ReLU(),
                                 nn.Linear(hidden // 2, hidden), nn.ReLU(), nn.Linear(hidden, d)).to(self.device)
        self.opt = torch.optim.Adam(self.net.parameters(), lr=1e-3)

    def _t(self, X):
        import torch
        return torch.as_tensor(np.nan_to_num(np.asarray(X, dtype=np.float32)).reshape(len(X), -1), device=self.device)

    def update(self, windows: np.ndarray, epochs: int = 5) -> float:
        """windows: (N, window, F). A few epochs on today's windows (streaming, no full retrain)."""
        import torch
        x = self._t(windows)
        loss = torch.tensor(0.0)
        for _ in range(epochs):
            self.opt.zero_grad()
            loss = torch.mean((self.net(x) - x) ** 2)
            loss.backward()
            self.opt.step()
        return float(loss)

    def score(self, windows: np.ndarray):
        """(reconstruction error per window, per-feature error (N, F))."""
        import torch
        with torch.no_grad():
            x = self._t(windows)
            err = ((self.net(x) - x) ** 2).cpu().numpy().reshape(len(windows), self.window, self.n_features)
        return err.mean(axis=(1, 2)), err.mean(axis=1)

    def state_dict(self) -> dict:
        return {k: v.detach().cpu().numpy().tolist() for k, v in self.net.state_dict().items()}

    def load_state_dict(self, st: dict) -> None:
        import torch
        self.net.load_state_dict({k: torch.tensor(v) for k, v in st.items()})

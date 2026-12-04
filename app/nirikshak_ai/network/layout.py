"""Force-directed layout (Fruchterman–Reingold). NumPy, seeded: the same graph always gets the same picture."""
from __future__ import annotations

import numpy as np


def layout(nodes: list, edges: list, size: float = 1000.0) -> dict:
    """edges: (a, b) pairs → {node: (x, y)} inside a size × size square."""
    n = len(nodes)
    if n < 2:
        return {v: (size / 2, size / 2) for v in nodes}
    at = {v: i for i, v in enumerate(nodes)}
    pos = np.random.default_rng(7).random((n, 2)) * size
    ends = np.array([(at[a], at[b]) for a, b in edges if a != b], dtype=int).reshape(-1, 2)
    k, step = size / np.sqrt(n), size / 10
    for _ in range(150):
        d = pos[:, None] - pos[None]
        dist = np.maximum(np.linalg.norm(d, axis=2), 1e-6)
        move = (d * (k * k / dist ** 2)[..., None]).sum(axis=1)
        pull = pos[ends[:, 0]] - pos[ends[:, 1]]
        pull = pull * np.linalg.norm(pull, axis=1, keepdims=True) / k
        np.add.at(move, ends[:, 0], -pull)
        np.add.at(move, ends[:, 1], pull)
        length = np.maximum(np.linalg.norm(move, axis=1, keepdims=True), 1e-6)
        pos = np.clip(pos + move / length * np.minimum(length, step), 0, size)
        step *= 0.97
    return {v: (float(pos[i, 0]), float(pos[i, 1])) for v, i in at.items()}

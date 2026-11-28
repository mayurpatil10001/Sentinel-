"""L3 unsupervised anomaly models (from scratch): Half-Space Trees, peer Mahalanobis, optional autoencoder."""
from app.nirikshak_ai.anomaly.engine import AnomalyEngine, AnomalyResult
from app.nirikshak_ai.anomaly.half_space_trees import HalfSpaceTrees
from app.nirikshak_ai.anomaly.mahalanobis import PeerMahalanobis

__all__ = ["AnomalyEngine", "AnomalyResult", "HalfSpaceTrees", "PeerMahalanobis"]

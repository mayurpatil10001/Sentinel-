"""
Cluster (SEBI-scale) profile adapters: stubs only.

They import nothing beyond the ports, so selecting the cluster profile fails
with a clear NotImplementedError when an adapter is built, never an
ImportError. Real adapters (Kafka bus, columnar warehouse, ...) are described
in docs/ARCHITECTURE_CLUSTER.md (architecture Phase I).
"""
from app.platform.ports import EventBus, FeatureStore, GraphStore, JobRunner, MarketStore, ModelStore

MESSAGE = "cluster adapter: see docs/ARCHITECTURE_CLUSTER.md"


class _Stub:
    port = ""

    def __new__(cls, *args, **kwargs):  # __new__, so it fires before ABC's abstract-method check
        raise NotImplementedError(f"{MESSAGE} ({cls.port} is not implemented for the cluster profile)")


class ClusterEventBus(_Stub, EventBus):
    port = "EventBus"


class ClusterMarketStore(_Stub, MarketStore):
    port = "MarketStore"


class ClusterGraphStore(_Stub, GraphStore):
    port = "GraphStore"


class ClusterFeatureStore(_Stub, FeatureStore):
    port = "FeatureStore"


class ClusterModelStore(_Stub, ModelStore):
    port = "ModelStore"


class ClusterJobRunner(_Stub, JobRunner):
    port = "JobRunner"

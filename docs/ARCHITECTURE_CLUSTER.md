# NIRIKSHAK at regulator scale — reference architecture

> A **design document**, not running code. Nothing here has been built or measured at this scale. The
> laptop runs the same Brain (L0–L6) on public data, and runs the order-level (T3) code path on **synthetic**
> order flow only (`tools/t3_replay.py`, `docs/SCALE_TEST.md`). This document makes **no numeric
> performance claims**.

## 1. Data flow

```
Exchange order + trade logs (all members, real-time drop copy)
   │
   ▼
Event bus (partitioned by instrument) ──► Stream processors: real-time features
   │                                        (cancel ratios per client, order-to-trade ratio,
   │                                         LOB imbalance, quote stuffing rates)
   ├──► Hot store (columnar, days)          ──► Real-time scoring (spoofing/layering, seconds)
   ├──► Data lake (Parquet/Iceberg, years)  ──► Batch: EOD pump, insider, collusion models
   └──► Entity + trade graph pipeline       ──► Graph models: circular trading, account rings
          (PAN/KYC/address/phone/bank linkage → entity resolution)
   │
   ▼
Feature store (point-in-time correct) ──► Model registry ──► Same L0–L6 Brain, cluster adapters
   │
   ▼
Case management + analyst review ──► Verdicts ──► back into L4 (the same learning loop)
```

The Brain doesn't know which profile it runs on. It talks only to the ports in `app/platform/ports.py`
(`Clock`, `EventBus`, `MarketStore`, `GraphStore`, `FeatureStore`, `ModelStore`, `JobRunner`). The
`cluster` profile selects different adapters. Today those adapters are stubs that raise
`NotImplementedError` (`app/platform/adapters/cluster/`).

## 2. Latency tiers

| Tier | What | Detectors / models | Where it runs |
|---|---|---|---|
| Real-time (seconds) | Spoofing, layering, quote stuffing | Order-event features per client and instrument; spoofing / layering detectors; sequence models | Stream processors on the instrument-partitioned bus, scoring from the hot store |
| Intraday (minutes–hours) | Collusion, circular trading, account rings | Trade-graph cycle search; temporal graph models | Graph pipeline over the day's matched trades with entity-resolved accounts |
| End of day | Pump-and-dump lifecycle, insider / pre-announcement, volume–delivery divergence, derivatives EOD | Today's public-data detectors, L1 normality, L3 anomaly, the daily champion/challenger loop | Batch jobs over the data lake |

## 3. Models at this scale

All of these sit under the same L6 governance as the laptop: they learn only from external verdicts or
self-supervision on the regulator's own data, every self-change is a versioned and reversible KB event,
thresholds change only by approved proposals, and every score is explained.

- **Order-book event-sequence models.** Transformers over each client's order events (place, modify,
  cancel, execute, with book context). They are self-supervised on the regulator's own order logs, trained
  from scratch, with no external pretrained weights. They learn what normal order behaviour looks like, and
  spoofing and layering show up as sequences that model explains badly.
- **Temporal graph neural networks** over account–trade graphs (nodes are entity-resolved accounts, edges
  are timed trades). They catch rings and wash trades that only appear when edges are viewed over time.
  The laptop's cycle detector stays the explainable baseline.
- **Entity resolution** for linked accounts, built from PAN, KYC, address, phone and bank linkage. The
  matching rules come first, then a learned matcher trained on investigator-confirmed links. Every merge
  is reversible and audited.
- **In-house text models** for SMS, Telegram and social "tip" campaigns that amplify pumps. They are
  trained in-house on collected and annotated campaigns and linked to the instruments and timing of the
  pump lifecycle (L2).
- The L4 verdict learners, L5 fusion and Phase H emerging-pattern discovery work exactly as on the
  laptop, fed by many more verdicts.

## 4. Privacy

- **Tokenise PII at ingest.** PAN, client codes and phone numbers are replaced by keyed tokens before
  anything is stored, the same idea as `app/security/pii.py` (`hash_account_identifier` for storage and
  logs; `mask_pan` only for display). The re-identification key lives in a separate, access-controlled
  service.
- **Role-based access.** Analysts see tokens. De-tokenising a specific case needs an authorisation
  recorded against the case (reason, approver), the way the laptop's evidence access log works
  (`app/security/access_log.py`).
- **Every query is audited:** who, what, when and why, in an append-only audit store.
- **Retention limits** apply per data class (the laptop has `app/security/retention.py`).

## 5. Scaling path: laptop adapter → cluster component

| Port | Laptop adapter (today) | Cluster component | What must change |
|---|---|---|---|
| `EventBus` | `InProcessEventBus`: synchronous, one process | Partitioned log (for example Kafka), partitioned by instrument, with consumer groups per detector tier | Delivery becomes asynchronous and at least once, so handlers must be idempotent (keyed by order/event id) and back-pressure has to be handled; ordering is guaranteed per partition |
| `MarketStore` | `ParquetMarketStore`: DuckDB over date-partitioned Parquet | Hot columnar store (days) plus a data lake (Parquet/Iceberg, years) | Same `write` / `read` / `dates` contract; partition by date and instrument; reads go to the hot store or the lake by age |
| `GraphStore` | `SQLiteGraphStore` | Distributed graph or edge store with time-indexed edges | Entity-resolved node ids; incremental edge append; time-windowed neighbourhood queries |
| `FeatureStore` | `SQLiteFeatureStore` | Point-in-time-correct feature store (online and offline) | `get(entity, as_of)` must never return a value written after `as_of`; it is the same contract as the laptop's, enforced at scale |
| `ModelStore` | `SQLiteModelStore`: versioned JSON | Model registry with versioned artefacts and lineage | Same save/load/versions contract; large neural weights as artefacts (still no pickle); promotion goes through the champion/challenger gate |
| `JobRunner` | `ThreadPoolJobRunner` | Cluster scheduler / batch workers | Jobs must be restartable and idempotent; the daily-cycle claim (one run per date) becomes a distributed lock |
| `Clock` | System clock (or the injected test clock) | Same | None |

**Nothing in `app/nirikshak_ai/` should change.** It depends only on the ports. The things that do
change:
- the adapters;
- the stream processors that compute real-time order features;
- the entity-resolution pipeline;
- the neural models above, which would be new learners under the same `OnlineLearner` / KB governance.

## 6. Honest section

At this scale, outcomes depend mostly on **data access, label quality and governance**, not on how clever
the models are:

- **Data access:** without every member's order events and client linkage, order-level manipulation
  can't be seen at all. The laptop can only show that the code path works on synthetic data.
- **Label quality:** the learners only learn what verdicts teach them. Few, inconsistent or biased verdicts
  give a model that looks confident and isn't. Reviewer caps, SEBI-order weighting and calibration help,
  but they don't create information that isn't in the labels.
- **Governance:** self-adapting systems drift. The guardrails stay mandatory at any scale:
  - versioned knowledge;
  - bounded and approved threshold changes;
  - automatic safety rollback;
  - champion/challenger promotion;
  - an audit trail for every access.

No accuracy, latency or throughput figures for this architecture are given here, because none have been
measured. The only measured numbers are the laptop's synthetic T3 replay in `docs/SCALE_TEST.md`.

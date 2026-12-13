# RFC-007: Migrate Event Bus from Kafka to NATS JetStream
- Status: Approved — **SUPERSEDES RFC-001** (Effective: 2026-04-01)
- Author: K. Deshmukh & M. Nair

## Context & Decision
Operating a 6-broker ZooKeeper/Kafka cluster cost $4,800/mo and caused 3 operational outages in Q4 2025. Effective April 1, 2026, **RFC-007 supersedes RFC-001**: all new and migrated services MUST publish to **NATS JetStream** (3-node Raft cluster, 7-day stream retention, Protobuf payloads).
- Exception: `billing-ledger-audit` retains a read-only Kafka sink until 2026-12-31 for compliance archive replay, after which Kafka is decommissioned.

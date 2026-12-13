# Runbook: nano/spool compactor and manifest health

`nano/spool` merges small L0/L1 segments into larger L2 segments and removes
expired segments during garbage collection. On single-VM installs
(`docker-compose.nanostore.yml`), `nano-ocsf-poc` (`--role all`) runs
compaction in-process against the local NVMe volume. On multi-VM installs
(`docker-compose.nanostore-multivm.yml`), `nano-ocsf-compactor`
(`--role compactor`) takes a PostgreSQL advisory lock as leader, coordinates
metadata in the `nanostore_segments` catalog table, and compacts objects in
RustFS or cloud object storage (S3, GCS, Azure Blob or R2).

## Symptoms

- `support diagnose` reports `nanostore.compactor_unhealthy`,
  `nanostore.manifest_unhealthy`, `nanostore.compactor_log_error` or
  `containers.unhealthy` / `containers.restarting` for `nano-ocsf-compactor`
  or `rustfs`.
- Search latency climbs as segment counts grow without merging.
- Logs show `compaction failed`, `manifest checksum`, `manifest write failed`,
  `advisory lock`, `PutObject` or `GetObject` errors.
- On single-VM or multi-VM installs, disk usage climbs even after retention
  should have expired older data.

## Evidence

```bash
support query --recipe overview
support query --recipe services
support query --recipe nanostore-compactor
support query --recipe nanostore-health
support query --recipe postgres
```

Read compactor and manifest warnings or errors in chronological order:

```sql
SELECT ts, host, service, level, substring(message, 1, 300) AS msg
FROM logs
WHERE (service IN ('nano-compactor', 'rustfs')
       OR (service IN ('nano-ingest', 'search')
           AND (message ILIKE '%manifest%' OR message ILIKE '%compaction%'
                OR message ILIKE '%advisory lock%' OR message ILIKE '%object store%')))
  AND level IN ('ERROR', 'FATAL', 'WARN')
ORDER BY ts DESC LIMIT 50;
```

What the evidence means:

| Evidence | Meaning |
|---|---|
| `manifest_ok: false`, `manifest_corrupt: true` or `checksum_mismatch: true` | The segment manifest failed integrity validation or could not be written atomically. |
| `object_store_ok: false` or `PutObject` / `GetObject` errors | The compactor or ingest node cannot read or write the configured object store (`rustfs`, S3, GCS, Azure or R2). |
| `leader_lock_error` or `advisory lock` errors in `nano-compactor` logs | PostgreSQL is unreachable, out of connections, or another compactor holds the lock. |
| `missing_segments > 0` | Catalog or manifest references a segment file or object that is missing from disk or object storage. |
| `rustfs` container restarting or unhealthy | The self-hosted object store is down or full on a multi-VM install. |
| `nanostore-pg-segments` shows high L0 segment count with zero L2 growth | Compaction is falling behind or stalled (check compactor memory limit `COMPACTOR_MEM_LIMIT` and `NANO_OCSF_L2_COMPACT_THRESHOLD`). |

## Likely causes

1. Object store outage, credential expiration or bucket permission error on a
   multi-VM or cold-tiered install.
2. PostgreSQL connection saturation or lock contention blocking catalog updates
   and advisory leader election.
3. Disk full on the NVMe volume, compactor scratch volume
   (`multivm-compactor-scratch`) or RustFS volume.
4. Compactor OOM kill (exit 137) during a large L1-to-L2 merge.

## Safe fixes (ask first)

1. Check disk space (`disk` recipe) on the host, compactor scratch volume and
   object store before restarting anything.
2. If `rustfs` or the external object store is unreachable, restore network
   access, storage space or object store credentials, then verify `rustfs`
   returns `200` on `/health`.
3. If `nano-ocsf-compactor` was OOM-killed (exit 137), raise
   `COMPACTOR_MEM_LIMIT` in `.env` and recreate the container with operator
   approval.
4. Check PostgreSQL health (`postgres` recipe) for connection exhaustion or
   long-running locks blocking the `nanostore_segments` catalog.
5. Never delete manifest files, manually edit `nanostore_segments` rows, or
   prune objects from the bucket outside `nano/spool` GC: doing so can break
   active readers and cause permanent data loss.

## Escalate

Escalate immediately on any `manifest_corrupt`, `checksum_mismatch` or
`missing_segments > 0` finding, or when compaction errors persist while disk,
PostgreSQL and object store are healthy. Send:

- the bundle (with probes);
- `nanostore-compactor` and `services` recipe output;
- single-VM vs multi-VM topology, cold tier provider and the first error
  timestamp (UTC).

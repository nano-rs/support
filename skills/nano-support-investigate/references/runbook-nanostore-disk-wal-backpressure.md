# Runbook: nano/spool WAL cap and disk backpressure

`nano/spool` writes incoming events to an NVMe write-ahead log (WAL) before
flushing columnar `.seg` segments. To protect the host from running out of
space, `nano/spool` tracks both WAL size (`NANO_OCSF_MAX_WAL_BYTES`) and disk
usage watermarks (`NANO_OCSF_DISK_HIGH_WATER_PCT`,
`NANO_OCSF_DISK_LOW_WATER_PCT`, `NANO_OCSF_DISK_EMERGENCY_PAUSE_PCT`).

When pressure rises, ingest signals backpressure or pauses ingestion and
`/readyz` returns not ready so load balancers and senders back off cleanly.

## Symptoms

- `support diagnose` reports `nanostore.disk_backpressured`,
  `nanostore.disk_emergency_paused`, `nanostore.wal_cap_exceeded`,
  `nanostore.ingestion_paused` or `nanostore.search_pressure`.
- Ingest `/health` or `/readyz` shows `ready: false`,
  `disk_backpressured: true`, `disk_emergency_paused: true`,
  `wal_cap_exceeded: true` or `ingestion_paused: true`.
- Search `/health` or `/ready` shows `nano_ocsf.pressure` other than `normal`.
- Senders receive HTTP 429 or 503 responses on port 18080, or search lags
  behind live traffic.

## Evidence

```bash
support query --recipe overview
support query --recipe nanostore-health
support query --recipe nanostore-backpressure
support query --recipe disk
support query --recipe services
```

Inspect WAL size, disk percentage and pressure flags across all hosts and
ingest containers:

```sql
SELECT host, name, toString(value.container) AS container,
       toString(value.ready) AS ready,
       toString(value.disk_backpressured) AS backpressured,
       toString(value.disk_emergency_paused) AS emergency_paused,
       toString(value.wal_cap_exceeded) AS wal_cap,
       toString(value.ingestion_paused) AS paused,
       toString(value.pressure) AS pressure
FROM probes
WHERE name LIKE 'nanostore:%' OR name LIKE 'nanostore-%'
ORDER BY host, name;
```

What the fields mean:

| Field or message | Meaning |
|---|---|
| `disk_backpressured: true` | Disk usage crossed `NANO_OCSF_DISK_HIGH_WATER_PCT` (default 80%). Ingest throttles senders until disk drops below `NANO_OCSF_DISK_LOW_WATER_PCT` (default 70%). |
| `disk_emergency_paused: true` | Disk usage crossed `NANO_OCSF_DISK_EMERGENCY_PAUSE_PCT` (default 92%). Ingest pauses accepting new events to prevent filesystem corruption. |
| `wal_cap_exceeded: true` | Unflushed WAL bytes reached `NANO_OCSF_MAX_WAL_BYTES` (default 2 GiB). Flushing to segments or object store is slower than incoming writes, or blocked. |
| `ingestion_paused: true` | Ingestion is paused due to emergency disk watermark or an explicit operator pause. |
| `nano_ocsf.pressure != normal` (search `/health`) | `nanosiem-search` observes elevated storage or cache pressure on the `nano/spool` data volume. |

## Likely causes

1. Retention (`NANO_OCSF_RETENTION_DAYS`) exceeds local NVMe disk capacity,
   and cold tiering (`NANO_COLD_TIER_PROVIDER`) is set to `none`.
2. Compaction or garbage collection is stalled so old segments are not freed
   (check [runbook-nanostore-compactor-manifest.md](runbook-nanostore-compactor-manifest.md)).
3. On multi-VM installs, object store uploads (RustFS, S3, GCS, Azure or R2)
   are failing or slow, so ingest WAL files cannot flush and hit
   `NANO_OCSF_MAX_WAL_BYTES`.
4. Non-nano files (such as Docker build caches or other workloads) filled the
   same filesystem.

## Safe fixes (ask first)

1. Verify what fills the disk (`df -hT` and `disk` recipe) before changing any
   retention setting. If non-nano files fill the host, clear those first.
2. If `wal_cap_exceeded` is set on a multi-VM cluster, fix object store or
   PostgreSQL catalog connectivity first so ingest nodes can flush pending WAL
   segments. Do not delete WAL files: they hold un-flushed events.
3. To reclaim space safely on a full `nano/spool` volume, propose one of:
   - expand the NVMe volume or mount;
   - shorten `NANO_OCSF_RETENTION_DAYS` or enable cold Parquet tiering
     (`NANO_COLD_TIER_PROVIDER=s3|gcs|azure|r2|rustfs` with shorter
     `NANO_COLD_TIER_HOT_DAYS`);
   - raise `NANO_OCSF_MAX_WAL_BYTES` only when the disk has ample headroom and
     burst traffic briefly exceeds 2 GiB during normal flushes.
4. Confirm recovery (read-only): check that `disk_backpressured`,
   `disk_emergency_paused`, `wal_cap_exceeded` and `ingestion_paused` return to
   `false`, `/readyz` returns `ready: true`, and search `/health` reports
   `pressure: "normal"`.

Never delete WAL directories or active `.seg` files by hand without an explicit
destructive confirmation from the operator, because doing so permanently loses
events and can leave the manifest inconsistent.

## Escalate

Escalate when disk usage stays above the watermark after retention and
compaction run, or when `wal_cap_exceeded` persists while disk and object store
are healthy. Send:

- the bundle (with probes);
- `nanostore-health`, `nanostore-backpressure` and `disk` recipe output;
- host disk size, daily ingest volume and `NANO_OCSF_RETENTION_DAYS` /
  `NANO_COLD_TIER_PROVIDER` settings.

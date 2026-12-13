# Runbook: nano/etch parser forge and hot-reload issues

On `nano/spool` installs, `nano/etch` (backed internally by `ocsf-forge` and
the parser directory `NANO_PARSERS_DIR`, default `/etc/nanosiem/parsers`)
parses incoming events directly into OCSF 1.10.0 inside the ingest process.
Changes reload dynamically without restarting ingest, incrementing
`hot_reload_gen` and reporting `parsers_loaded` in ingest `/health`.

## Symptoms

- `support diagnose` reports `nanostore.no_parsers_loaded` (critical) or
  `nanostore.etch_parser_error` (warning).
- Ingest `/health` reports `parsers_loaded: 0`, or `hot_reload_gen` stops
  advancing after publishing a parser change.
- Logs from `nano-ingest` or `api` show `ocsf-forge`, `nano/etch`,
  `hot_reload failed`, `failed to load parser`, `parser compile` or
  `quarantined parser` errors.
- Events arrive and are stored, but fields are unmapped or missing from OCSF
  columns.

## Evidence

```bash
support query --recipe overview
support query --recipe nanostore-health
support query --recipe nanostore-etch-parsers
support query --recipe error-clusters
```

Inspect parser and forge errors in chronological order:

```sql
SELECT ts, host, service, level, target, substring(message, 1, 300) AS msg
FROM logs
WHERE (message ILIKE '%ocsf-forge%' OR message ILIKE '%ocsf_forge%'
       OR message ILIKE '%nano/etch%' OR message ILIKE '%parser%'
       OR message ILIKE '%hot_reload%' OR message ILIKE '%hot reload%')
  AND level IN ('ERROR', 'FATAL', 'WARN')
ORDER BY ts DESC LIMIT 50;
```

What the evidence means:

| Evidence | Meaning |
|---|---|
| `parsers_loaded: 0` | Ingest could not read `NANO_PARSERS_DIR` (wrong mount, missing directory, or permissions) or every parser failed validation. |
| `parser_reload_errors > 0` or `hot_reload failed` | A newly published or edited `nano/etch` parser failed compilation or schema validation. Ingest keeps the last good generation when possible. |
| `failed_parsers` / `quarantined_parsers` non-empty | Specific parser definitions failed and were quarantined so other log sources keep ingesting. |
| `NANO_PIPE_PREVIEW_ENABLED=false` | Isolated parser preview in the UI is turned off by configuration. |

## Likely causes

1. A syntax error, invalid OCSF target type or missing field mapping in a
   custom `nano/etch` parser.
2. `NANO_PARSERS_DIR` is overridden to an empty or unreadable host path in
   `.env` or Compose volumes.
3. On multi-VM installs, `nanosiem-api` cannot reach all ingest nodes in
   `NANO_OCSF_INGEST_URLS` (or `NANO_INTERNAL_CONTROL_TOKEN` / internal TLS
   mismatches), so parser reloads fail to propagate to every replica.

## Safe fixes (ask first)

1. For a broken custom parser named in `failed_parsers` or the logs: test and
   fix the parser in `nano/etch` (Parser Forge) in the UI, or revert the
   custom parser to the previous working revision.
2. For `parsers_loaded: 0`: verify `NANO_PARSERS_DIR` inside the ingest
   container and check volume mounts and file permissions (read-only check
   first).
3. On multi-VM installs, verify every ingest node (`nano-ocsf-ingest-1`,
   `nano-ocsf-ingest-2`, etc.) reports the same `parsers_loaded` and
   `hot_reload_gen` in `nanostore-health`. If one node lags, check
   `NANO_OCSF_INGEST_URLS` and internal TLS/token alignment.
4. Do not delete the built-in parser directory to force a reload.

## Escalate

Escalate when a built-in (unmodified) parser fails to compile after an upgrade,
or when `parsers_loaded` stays 0 with the default image and mounts. Send:

- the bundle (with probes);
- `nanostore-etch-parsers` and `nanostore-health` recipe output;
- the parser name, source type and one redacted sample event if mapping output
  is wrong.

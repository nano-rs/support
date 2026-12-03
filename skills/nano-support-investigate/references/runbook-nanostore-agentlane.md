# Runbook: Agent Lane status and CIDR allowlist errors

Agent Lane exposes an isolated, quota-bounded search lane for AI agents. On
single-VM `nano/spool` installs, `nanosiem-search --role all` serves both SOC
search and Agent Lane. On multi-VM installs, `nanosiem-agentlane`
(`--role agentlane`, port 3003) runs as a dedicated pool behind the edge proxy
(`/api/agentlane/*`).

`nanosiem-api` reconciles Agent Lane network policy using
`NANO_AGENTLANE_INTERNAL_CIDRS`. If that configuration is missing where an
allowlist is required, contains a malformed CIDR, or fails reconciliation,
Agent Lane refuses requests (fail-closed) or stays unreconciled.

## Symptoms

- `support diagnose` reports `agentlane.internal_cidrs_error`,
  `agentlane.allowlist_required`, `agentlane.not_reconciled` or
  `containers.unhealthy` for `nanosiem-agentlane`.
- Agent Lane status reports `allowlist_required: true`,
  `internal_cidrs_error` non-empty, or `reconciled: false`.
- AI agents receive HTTP 403, 429 or 503 errors on `/api/agentlane/*`.

## Evidence

```bash
support query --recipe overview
support query --recipe nanostore-agentlane
support query --recipe services
support query --recipe health
```

Check Agent Lane configuration facts and recent log warnings or errors:

```sql
SELECT host, key, value FROM facts
WHERE key LIKE 'env.NANO_AGENTLANE%'
ORDER BY host, key;
```

What the fields mean:

| Field | Meaning |
|---|---|
| `internal_cidrs_error` (non-empty) | `NANO_AGENTLANE_INTERNAL_CIDRS` contains a syntactically invalid IP or CIDR entry. Reconciliation fails closed until corrected. |
| `allowlist_required: true` | Policy requires an explicit CIDR allowlist before Agent Lane admits traffic from non-loopback peers. |
| `reconciled: false` | Desired Agent Lane policy or runtime state has not converged (often caused by `internal_cidrs_error`, unreachable `nanosiem-agentlane`, or PostgreSQL/Redis error). |

## Likely causes

1. A typo or invalid notation in `NANO_AGENTLANE_INTERNAL_CIDRS` (for example
   a hostname, missing prefix length, or trailing punctuation).
2. `NANO_AGENTLANE_INTERNAL_CIDRS` left empty in an environment where an
   explicit allowlist is required.
3. On multi-VM installs, `nanosiem-agentlane` is down, restarting, or cannot
   reach PostgreSQL, Redis or the ingest nodes (`NANO_OCSF_INGEST_URLS`).
4. Agents hitting per-lane concurrency or QPM limits
   (`NANO_AGENTLANE_MAX_CONCURRENT`, `NANO_AGENTLANE_MAX_QPM`,
   `NANO_AGENTLANE_MAX_ROWS`, `NANO_AGENTLANE_MAX_MEMORY_MB`).

## Safe fixes (ask first)

1. Fix `NANO_AGENTLANE_INTERNAL_CIDRS` in `.env` (or Helm values) using valid,
   comma-separated CIDR blocks covering only the trusted agent subnets (for
   example `192.0.2.0/24,198.51.100.0/24`), then restart `nanosiem-api` and
   `nanosiem-jobs` with the operator's approval.
2. Never put `0.0.0.0/0` or `::/0` into `NANO_AGENTLANE_INTERNAL_CIDRS` to
   bypass `allowlist_required`: that weakens network isolation for the agent
   lane.
3. On multi-VM installs, confirm `nanosiem-agentlane` is healthy on port 3003
   and has the same `NANO_INTERNAL_CONTROL_TOKEN` and `DATABASE_URL` as
   `nanosiem-api`.
4. If agents receive 429 rate-limit errors while Agent Lane is reconciled and
   healthy, tune `NANO_AGENTLANE_QUOTA_TIER` or the `NANO_AGENTLANE_MAX_*`
   limits within host memory capacity.

## Escalate

Escalate when `NANO_AGENTLANE_INTERNAL_CIDRS` contains only valid CIDRs,
`nanosiem-agentlane` passes `/health`, and `reconciled` remains `false`. Send:

- the bundle (with probes);
- `nanostore-agentlane` recipe output (all tokens remain redacted);
- whether this is a single-VM or multi-VM deployment and the time (UTC).

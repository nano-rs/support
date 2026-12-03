# Runbook: nano/spool Tier-0 detection circuit breaker

`nano/spool` runs real-time Tier-0 detection rules inline as events arrive.
To prevent a noisy rule or event storm from flooding alerts and PostgreSQL,
each rule has a per-minute circuit breaker (`tier0_breaker` in ingest
`/health`). When a rule exceeds `max_signals_per_rule_per_min` (default 600),
the breaker throttles that rule and increments `signals_suppressed_total`.
Other rules continue running normally.

## Symptoms

- `support diagnose` reports `nanostore.tier0_breaker_active` (warning) or
  `nanostore.tier0_signals_suppressed` (info).
- Ingest `/health` shows `tier0_breaker.active_throttled_rules > 0` or
  `tier0_breaker.signals_suppressed_total > 0`.
- Analysts notice fewer signals than expected from one rule during a traffic
  spike, while ingest itself stays healthy.

## Evidence

```bash
support query --recipe nanostore-health
support query --recipe nanostore-tier0-breaker
support query --recipe error-clusters
```

Check breaker counts across every ingest node:

```sql
SELECT host, name, toString(value.container) AS container,
       toInt64OrZero(toString(value.tier0_active_throttled_rules)) AS active_throttled,
       toInt64OrZero(toString(value.tier0_signals_suppressed_total)) AS suppressed_total,
       toInt64OrZero(toString(value.tier0_max_signals_per_rule_per_min)) AS max_per_min
FROM probes
WHERE (name LIKE 'nanostore:%' OR name LIKE 'nanostore-%')
  AND (toString(value.tier0_active_throttled_rules) != ''
       OR toString(value.tier0_signals_suppressed_total) != '')
ORDER BY active_throttled DESC, suppressed_total DESC;
```

What the values mean:

| Value | Meaning |
|---|---|
| `active_throttled_rules > 0` | One or more Tier-0 rules are currently throttled in the active minute window. |
| `active_throttled_rules == 0` and `signals_suppressed_total > 0` | A burst tripped the breaker earlier since process start; no rule is currently throttled. |
| `max_signals_per_rule_per_min` | The per-rule signal ceiling per minute enforced by the breaker. |

## Likely causes

1. An overly broad Tier-0 rule matching high-volume benign traffic (such as
   scanner noise, health checks or chatty endpoints).
2. A sudden log replay or duplicate delivery burst from a sender or connector.
3. A parser change (`nano/etch`) populated a field differently and caused an
   existing Tier-0 rule to match far more events.

## Safe fixes (ask first)

1. Identify the noisy rule from `nanostore-tier0-breaker` logs and recent
   signal volume in the nano console.
2. Tighten the rule condition or add an exclusion for benign traffic in the
   nano UI. This restores accurate alerting without risking alert storms.
3. If the burst came from a sender replay, fix the duplicate sender first.
4. Do not disable the Tier-0 circuit breaker to silence warnings: it protects
   alert storage and downstream SOAR workflows during real floods.

## Escalate

Escalate when `active_throttled_rules` stays above zero even after all rules
are quiet or disabled, or when the suppressed rule cannot be identified from
logs. Send:

- the bundle (with probes);
- `nanostore-tier0-breaker` output and the time window (UTC) of the burst;
- the rule name or ID if known.

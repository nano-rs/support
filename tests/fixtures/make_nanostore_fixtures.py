#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write synthetic nano/spool support bundle fixtures under tests/fixtures/.

    python3 tests/fixtures/make_nanostore_fixtures.py

Everything is made up: host names under example.com, documentation IP ranges
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), and no real secrets.

Fixtures created:
  1. nanostore-healthy               Single-VM v2.5.0-rc.1 healthy stack (zero findings).
  2. nanostore-degraded-backpressure Single-VM WAL cap + disk emergency pause + Tier-0 + nano/etch.
  3. nanostore-agentlane-misconfig   Single-VM Agent Lane CIDR/allowlist/reconcile failure.
  4. nanostore-multivm-compactor     Multi-VM ingest-1/2 + compactor + manifest + rustfs failure.
"""
from __future__ import annotations

import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "2.5.0-rc.1"


def ts(minute: int, second: int = 0, frac: str = "123456") -> str:
    return f"2026-12-01T14:{minute:02d}:{second:02d}.{frac}Z"


def docker(minute: int, second: int, body: str) -> str:
    return f"{ts(minute, second, '123456789')} {body}"


def rust(minute: int, second: int, level: str, target: str, msg: str,
         service: str = "nanosiem-api") -> str:
    span = f'service{{service.name="{service}" deployment_id= version="{VERSION}"}}'
    return docker(minute, second, f"{ts(minute, second)} {level:>5} {span}: {target}: {msg}")


def write_bundle(dirname: str, top: str, file_map: dict) -> None:
    out = os.path.join(HERE, dirname)
    if os.path.isdir(out):
        shutil.rmtree(out)
    for name, text in file_map.items():
        prefix = "" if name.startswith("probes/") else top + "/"
        path = os.path.join(out, prefix + name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(f"wrote {out}")


def _base_single_vm_files(host: str, disk_pct: int, ingest_status: str = "Up 2 days (healthy)",
                          ingest_health: str = "healthy", ingest_restarts: int = 0,
                          extra_env: str = "") -> dict:
    f: dict = {}
    h = f"hosts/{host}"
    f["MANIFEST.json"] = json.dumps({
        "tool": "nano support-bundle", "tool_version": "1", "created_utc": "2026-12-01T15:00:00Z",
        "mode": "Compose single node", "since_seconds": 86400, "max_log_mb": 20, "redactions": 18,
        "contains_event_data": False, "install_id": "inst_01jspoolexample000000000", "version": VERSION,
        "edition": "enterprise", "storage_backend": "nanostore", "inventory": None,
        "hosts": [{"name": host, "local": True, "ok": True, "notes": []}], "notes": [], "files": [],
    }, indent=2) + "\n"
    f["README.md"] = "# nano support bundle\n\n(synthetic nano/spool fixture)\n"
    f["cluster/clock-skew.txt"] = (f"collector\t{host}\t2026-12-01T15:00:00Z\nhost\tskew_s\trtt_s\tdetail\n"
                                   "(single host: see host.txt 'time sync' for NTP state)\n")
    f[f"{h}/host.json"] = json.dumps({
        "host": host, "hostname": host, "epoch": 1796137200.0, "mode": "single-node",
        "roles": "nanostore-all", "install_id": "inst_01jspoolexample000000000",
        "version": VERSION, "edition": "enterprise", "notes": [],
    }, indent=2) + "\n"
    f[f"{h}/host.txt"] = (
        f"## host\nhostname: {host}\nnano host name: {host}\ncollected_utc: 2026-12-01T15:00:00Z\n"
        "install_dir: /opt/nano\nmode: single-node\nstorage_backend: nanostore\n"
        "compose_file: deploy/compose/docker-compose.nanostore.yml\n\n"
        "## cpus\n8\n\n## memory\n               total        used        free\n"
        "Mem:           31828       14200       12400\n\n"
        "## time sync\n               Local time: Tue 2026-12-01 15:00:00 UTC\n"
        "System clock synchronized: yes\n"
    )
    f[f"{h}/release.txt"] = (
        f"NANO_VERSION={VERSION}\nNANO_EDITION=enterprise\nNANO_SCHEMA_PROFILE=ocsf\n"
        "NANO_STORAGE_ENGINE=nanostore\nNANO_DEPLOYMENT_ID=dep_01jspoolexample000000000\n"
        "NANO_LICENSE_MODE=online\n"
    )
    f[f"{h}/env.txt"] = (
        "COMPOSE_FILE=deploy/compose/docker-compose.nanostore.yml\n"
        "JWT_SECRET=[REDACTED]\nLICENSE_TOKEN=[REDACTED]\n"
        "NANO_AGENTLANE_INTERNAL_CIDRS=192.0.2.0/24,198.51.100.0/24\n"
        "NANO_COLD_TIER_PROVIDER=none\nNANO_DEPLOYMENT_ID=dep_01jspoolexample000000000\n"
        "NANO_EDITION=enterprise\nNANO_INGEST_TOKEN=[REDACTED]\n"
        "NANO_INTERNAL_CONTROL_TOKEN=[REDACTED]\nNANO_LICENSE_MODE=online\n"
        "NANO_LICENSE_WITNESS_DIR=/var/lib/nanosiem-license-witness\n"
        "NANO_OCSF_DATA_DIR=/var/lib/nanostore\nNANO_OCSF_DISK_EMERGENCY_PAUSE_PCT=92\n"
        "NANO_OCSF_DISK_HIGH_WATER_PCT=80\nNANO_OCSF_DISK_LOW_WATER_PCT=70\n"
        "NANO_OCSF_MAX_WAL_BYTES=2147483648\nNANO_OCSF_RETENTION_DAYS=90\n"
        "NANO_PARSERS_DIR=/etc/nanosiem/parsers\nNANO_PIPE_PREVIEW_ENABLED=true\n"
        f"NANO_STORAGE_ENGINE=nanostore\nNANO_VERSION={VERSION}\nPOSTGRES_PASSWORD=[REDACTED]\n"
        + extra_env
    )
    f[f"{h}/compose.txt"] = (
        "## compose ps\n"
        "NAME                              IMAGE                                         COMMAND                       SERVICE            CREATED      STATUS               PORTS\n"
        f"nanosiem-nanostore-nano-ocsf-poc  ghcr.io/nano-rs/nano-ocsf:{VERSION}          \"serve --role all\"            nano-ocsf-poc      2 days ago   {ingest_status:<20} 18080/tcp\n"
        f"nanosiem-nanostore-search-1       ghcr.io/nano-rs/nano-search:{VERSION}        \"nanosiem-search --role all\"  nanosiem-search    2 days ago   Up 2 days (healthy)  3002/tcp\n"
        f"nanosiem-nanostore-api-1          ghcr.io/nano-rs/nano-api:{VERSION}           \"nanosiem-api\"                nanosiem-api       2 days ago   Up 2 days (healthy)  3000/tcp\n"
        f"nanosiem-nanostore-jobs-1         ghcr.io/nano-rs/nano-jobs:{VERSION}          \"nanosiem-jobs\"               nanosiem-jobs      2 days ago   Up 2 days (healthy)  3001/tcp\n"
        f"nanosiem-nanostore-migrator-1     ghcr.io/nano-rs/nano-api:{VERSION}           \"/usr/local/bin/clickhouse_migrator\" nanosiem-migrator 2 days ago Exited (0) 2 days ago\n"
        f"nanosiem-nanostore-connector-1    ghcr.io/nano-rs/nano-connector-runner:{VERSION} \"connector-runner\"         connector-runner   2 days ago   Up 2 days (healthy)  \n"
        "nanosiem-nanostore-postgres-1     postgres:17                                   \"docker-entrypoint.sh\"        postgres           2 days ago   Up 2 days (healthy)  5432/tcp\n"
        "nanosiem-nanostore-redis-1        redis:7.4-alpine                              \"redis-server\"                redis              2 days ago   Up 2 days (healthy)  6379/tcp\n"
        "nanosiem-nanostore-lb-1           nginx:alpine                                  \"nginx -g daemon off;\"        lb                 2 days ago   Up 2 days            0.0.0.0:8080->80/tcp, 0.0.0.0:18080->18080/tcp\n"
    )
    f[f"{h}/containers.txt"] = (
        f"## nano-ocsf-poc\nservice=nano-ocsf-poc restarts={ingest_restarts} oom=false exit=0 "
        "started=2026-11-29T15:00:00Z finished=0001-01-01T00:00:00Z error=\n"
        f"health={ingest_health} failing_streak={3 if ingest_health == 'unhealthy' else 0}\n"
        "mem_limit=4294967296 nano_cpus=4000000000\n\n"
        "## nanosiem-search\nservice=nanosiem-search restarts=0 oom=false exit=0 "
        "started=2026-11-29T15:00:00Z finished=0001-01-01T00:00:00Z error=\n"
        "health=healthy failing_streak=0\nmem_limit=8589934592 nano_cpus=4000000000\n\n"
        "## nanosiem-api\nservice=nanosiem-api restarts=0 oom=false exit=0 "
        "started=2026-11-29T15:00:00Z finished=0001-01-01T00:00:00Z error=\n"
        "health=healthy failing_streak=0\nmem_limit=4294967296 nano_cpus=2000000000\n\n"
        "## nanosiem-jobs\nservice=nanosiem-jobs restarts=0 oom=false exit=0 "
        "started=2026-11-29T15:00:00Z finished=0001-01-01T00:00:00Z error=\n"
        "health=healthy failing_streak=0\nmem_limit=4294967296 nano_cpus=2000000000\n\n"
        "## nanosiem-migrator\nservice=nanosiem-migrator restarts=0 oom=false exit=0 "
        "started=2026-11-29T14:59:50Z finished=2026-11-29T14:59:58Z error=\n"
        "health=\nmem_limit=536870912 nano_cpus=1000000000\n\n"
        "## postgres\nservice=postgres restarts=0 oom=false exit=0 "
        "started=2026-11-29T14:59:40Z finished=0001-01-01T00:00:00Z error=\n"
        "health=healthy failing_streak=0\nmem_limit=1073741824 nano_cpus=2000000000\n"
    )
    used_g = int(500 * disk_pct / 100)
    avail_g = 500 - used_g
    f[f"{h}/disk.txt"] = (
        "## df -hT\nFilesystem     Type  Size  Used Avail Use% Mounted on\n"
        f"/dev/nvme0n1p1 ext4  500G  {used_g}G  {avail_g}G  {disk_pct}% /var/lib/nanostore\n\n"
        "## data directories (is each its own mount?)\n"
        "what\tpath\tis_mountpoint\tmount_target\tsource\tfstype\tused\tfree\n"
        f"NANO_OCSF_DATA_DIR\t/var/lib/nanostore\tyes\t/var/lib/nanostore\t/dev/nvme0n1p1\text4\t{used_g}.0G\t{avail_g}.0G\n"
    )
    f[f"{h}/postgres.txt"] = (
        "## install-identity\ninstall_id=inst_01jspoolexample000000000\ncreated_at=2026-11-01 10:00:00+00\n\n"
        "## migrations\napplied\thead\tfailed\n420\t420\t0\n(1 row)\n\n"
        "## activity\nstate\twait_event_type\tcount\nidle\tClient\t14\nactive\t\t2\n(2 rows)\n"
    )
    f[f"{h}/logs/nanosiem-migrator.log"] = (
        rust(1, 0, "INFO", "clickhouse_migrator",
             "NANO_OCSF_DATA_DIR is set: applying PostgreSQL migrations only (skipping ClickHouse DDL)",
             service="nanosiem-migrator") + "\n"
        + rust(1, 5, "INFO", "clickhouse_migrator", "PostgreSQL migrations up to date (420 applied)",
               service="nanosiem-migrator") + "\n"
    )
    f[f"{h}/logs/postgres.log"] = docker(
        1, 0, "2026-12-01 14:01:00.100 UTC [42] LOG:  database system is ready to accept connections"
    ) + "\n"
    return f


def make_healthy() -> None:
    host = "spool-1"
    h = f"hosts/{host}"
    f = _base_single_vm_files(host, disk_pct=42)
    health_obj = {
        "status": "ok", "ready": True, "ingestion_paused": False,
        "disk_backpressured": False, "disk_emergency_paused": False, "wal_cap_exceeded": False,
        "parsers_loaded": 69, "hot_reload_gen": 26,
        "tier0_breaker": {"active_throttled_rules": 0, "signals_suppressed_total": 0, "max_signals_per_rule_per_min": 600},
    }
    readyz_obj = {
        "status": "ready", "ready": True, "ingestion_paused": False,
        "disk_backpressured": False, "disk_emergency_paused": False, "wal_cap_exceeded": False,
        "parsers_loaded": 69,
    }
    stats_obj = {
        "wal_bytes": 4194304, "wal_max_bytes": 2147483648, "disk_used_pct": 42.1,
        "segments": 108, "total_rows": 684485, "manifest_ok": True,
        "compaction_errors": 0, "gc_errors": 0, "flush_errors": 0, "parser_reload_errors": 0,
        "parsers_loaded": 69, "vrl_error_events": 0, "vrl_breaker_trips": 0,
        "unknown_quarantined_events": 0, "oversize_rejected_events": 0, "pipeline_dropped_events": 0,
    }
    search_health = {"status": "ok", "nano_ocsf": {"segments": 108, "total_rows": 684485, "generation": 411028, "pressure": "normal"}}
    search_ready = {"ready": True, "nano_ocsf": {"segments": 108, "total_rows": 684485, "generation": 411028, "pressure": "normal"}}
    agentlane_obj = {"enabled": True, "reconciled": True, "allowlist_required": False, "internal_cidrs_error": None}
    parsers_obj = {"parsers_loaded": 69, "hot_reload_gen": 26, "failed_parsers": []}
    metrics_text = (
        "# TYPE nanostore_wal_bytes gauge\n"
        "nanostore_wal_bytes 4194304\n"
        "nanostore_disk_backpressured 0\n"
        "nanostore_disk_emergency_paused 0\n"
        "nanostore_wal_cap_exceeded 0\n"
        "nanostore_ingestion_paused 0\n"
        "nanostore_tier0_active_throttled_rules 0\n"
        "nanostore_parsers_loaded 69\n"
    )
    f[f"{h}/nanostore.txt"] = (
        f"## health\n{json.dumps(health_obj)}\n\n"
        f"## readyz\n{json.dumps(readyz_obj)}\n\n"
        f"## stats\n{json.dumps(stats_obj)}\n\n"
        f"## metrics\n{metrics_text}\n"
        f"## search-health\n{json.dumps(search_health)}\n\n"
        f"## search-ready\n{json.dumps(search_ready)}\n\n"
        f"## agentlane\n{json.dumps(agentlane_obj)}\n\n"
        f"## parsers\n{json.dumps(parsers_obj)}\n"
    )
    f[f"{h}/logs/nano-ocsf-poc.log"] = (
        rust(2, 0, "INFO", "nano_ocsf::serve", "nano/spool ready role=all parsers_loaded=69 hot_reload_gen=26",
             service="nano-ocsf-poc") + "\n"
    )
    f[f"{h}/logs/nanosiem-search.log"] = (
        rust(2, 1, "INFO", "nanosiem_search", "nano/spool search ready segments=108 pressure=normal",
             service="nanosiem-search") + "\n"
    )
    f[f"{h}/logs/nanosiem-api.log"] = (
        rust(2, 2, "INFO", "nanosiem_api", "Starting NanoSIEM API server storage_backend=nanostore",
             service="nanosiem-api") + "\n"
    )
    f[f"{h}/logs/nanosiem-jobs.log"] = (
        rust(2, 3, "INFO", "nanosiem_jobs", "Jobs leader active storage_backend=nanostore",
             service="nanosiem-jobs") + "\n"
    )
    probes = {
        "tool": "support", "tool_version": "0.1.0", "kind": "probes", "collected_utc": "2026-12-01T15:00:05Z",
        "host": host, "since_seconds": 86400, "redactions": 2, "contains_event_data": False,
        "storage_engine": "nanostore",
        "probes": {
            "storage-engine": {"ok": True, "rows": [{"engine": "nanostore", "label": "nano/spool",
                                                     "evidence": "env:NANO_STORAGE_ENGINE=nanostore, container:nano-ocsf-poc"}]},
            "containers": {"ok": True, "rows": [
                {"container": "nano-ocsf-poc", "service": "nano-ocsf-poc", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
                {"container": "nanosiem-search", "service": "nanosiem-search", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
                {"container": "nanosiem-api", "service": "nanosiem-api", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
                {"container": "nanosiem-jobs", "service": "nanosiem-jobs", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
                {"container": "nanosiem-migrator", "service": "nanosiem-migrator", "state": "exited",
                 "status": "Exited (0) 2 days ago", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": ""},
            ]},
            "health": {"ok": True, "rows": [
                {"service": "nano-api", "url": "http://127.0.0.1:3000/health", "ok": True, "detail": '{"status":"ok"}'},
                {"service": "nano-search", "url": "http://127.0.0.1:3002/health", "ok": True, "detail": json.dumps(search_health)},
                {"service": "nano-jobs", "url": "http://127.0.0.1:3001/health", "ok": True, "detail": "ok"},
                {"service": "nano-ocsf-poc", "url": "http://127.0.0.1:18080/health", "ok": True, "detail": json.dumps(health_obj)},
                {"service": "nano-ocsf-poc", "url": "http://127.0.0.1:18080/readyz", "ok": True, "detail": json.dumps(readyz_obj)},
            ]},
            "nanostore-health": {"ok": True, "rows": [{
                **health_obj, "container": "nano-ocsf-poc", "url": "http://127.0.0.1:18080/health",
                "tier0_active_throttled_rules": 0, "tier0_signals_suppressed_total": 0, "tier0_max_signals_per_rule_per_min": 600,
            }]},
            "nanostore-search-health": {"ok": True, "rows": [{
                **search_health, "container": "nanosiem-search", "url": "http://127.0.0.1:3002/health",
                "segments": 108, "total_rows": 684485, "generation": 411028, "pressure": "normal",
            }]},
            "pg-migrations-failed": {"ok": True, "rows": []},
            "pg-licensing-state": {"ok": True, "rows": [{"state": "active", "valid": True, "tier": "enterprise",
                                                         "locked_reason": None, "grace_ends_at": None,
                                                         "last_checked_at": "2026-12-01 14:55:00+00"}]},
            "disk-free": {"ok": True, "rows": [{"filesystem": "/dev/nvme0n1p1", "size": 536870912000,
                                                "used": 225485783040, "available": 311385128960,
                                                "use_pct": 42, "mounted_on": "/var/lib/nanostore"}]},
        },
    }
    f["probes/probes.json"] = json.dumps(probes, indent=1) + "\n"
    write_bundle("nanostore-healthy", f"nano-support-{host}-20261201T150000Z", f)


def make_degraded_backpressure() -> None:
    host = "spool-bp-1"
    h = f"hosts/{host}"
    f = _base_single_vm_files(host, disk_pct=94, ingest_status="Up 2 days (unhealthy)",
                              ingest_health="unhealthy", ingest_restarts=1)
    health_obj = {
        "status": "degraded", "ready": False, "ingestion_paused": True,
        "disk_backpressured": True, "disk_emergency_paused": True, "wal_cap_exceeded": True,
        "parsers_loaded": 68, "hot_reload_gen": 27,
        "tier0_breaker": {"active_throttled_rules": 3, "signals_suppressed_total": 1420, "max_signals_per_rule_per_min": 600},
    }
    readyz_obj = {
        "status": "not_ready", "ready": False, "ingestion_paused": True,
        "disk_backpressured": True, "disk_emergency_paused": True, "wal_cap_exceeded": True,
        "parsers_loaded": 68,
    }
    stats_obj = {
        "wal_bytes": 2147483648, "wal_max_bytes": 2147483648, "disk_used_pct": 94.6,
        "segments": 1420, "total_rows": 9120044, "manifest_ok": True,
        "flush_errors": 12, "parser_reload_errors": 2, "failed_parsers": ["custom_firewall_v2"],
    }
    search_health = {"status": "degraded", "nano_ocsf": {"segments": 1420, "total_rows": 9120044, "generation": 412990, "pressure": "critical"}}
    search_ready = {"ready": False, "nano_ocsf": {"segments": 1420, "total_rows": 9120044, "generation": 412990, "pressure": "critical"}}
    metrics_text = (
        "# TYPE nanostore_wal_bytes gauge\n"
        "nanostore_wal_bytes 2147483648\n"
        "nanostore_disk_backpressured 1\n"
        "nanostore_disk_emergency_paused 1\n"
        "nanostore_wal_cap_exceeded 1\n"
        "nanostore_ingestion_paused 1\n"
        "nanostore_tier0_active_throttled_rules 3\n"
        "nanostore_parser_reload_errors_total 2\n"
    )
    f[f"{h}/nanostore.txt"] = (
        f"## health\n{json.dumps(health_obj)}\n\n"
        f"## readyz\n{json.dumps(readyz_obj)}\n\n"
        f"## stats\n{json.dumps(stats_obj)}\n\n"
        f"## metrics\n{metrics_text}\n"
        f"## search-health\n{json.dumps(search_health)}\n\n"
        f"## search-ready\n{json.dumps(search_ready)}\n"
    )
    f[f"{h}/logs/nano-ocsf-poc.log"] = "\n".join([
        rust(10, 1, "WARN", "nano_ocsf::disk", "disk_backpressured=true disk usage crossed high watermark 80%",
             service="nano-ocsf-poc"),
        rust(15, 2, "ERROR", "nano_ocsf::wal", "wal_cap_exceeded: WAL size 2147483648 reached NANO_OCSF_MAX_WAL_BYTES",
             service="nano-ocsf-poc"),
        rust(16, 0, "ERROR", "nano_ocsf::disk", "disk_emergency_paused: emergency disk watermark 92% exceeded; pausing ingest",
             service="nano-ocsf-poc"),
        rust(17, 5, "WARN", "nano_ocsf::tier0", "tier0_breaker throttling rule=noisy_dns_burst active_throttled_rules=3 signals_suppressed_total=1420",
             service="nano-ocsf-poc"),
        rust(18, 9, "ERROR", "nano_ocsf::forge", "ocsf-forge hot_reload failed for nano/etch parser custom_firewall_v2: invalid field mapping",
             service="nano-ocsf-poc"),
    ]) + "\n"
    f[f"{h}/logs/nanosiem-search.log"] = (
        rust(16, 4, "WARN", "nanosiem_search::spool", "nano_ocsf pressure=critical segments=1420",
             service="nanosiem-search") + "\n"
    )
    f[f"{h}/logs/nanosiem-api.log"] = (
        rust(18, 10, "WARN", "nanosiem_api::forge", "nano/etch parser publish reported quarantined parser custom_firewall_v2",
             service="nanosiem-api") + "\n"
    )
    probes = {
        "tool": "support", "tool_version": "0.1.0", "kind": "probes", "collected_utc": "2026-12-01T15:00:05Z",
        "host": host, "since_seconds": 86400, "redactions": 2, "contains_event_data": False,
        "storage_engine": "nanostore",
        "probes": {
            "storage-engine": {"ok": True, "rows": [{"engine": "nanostore", "label": "nano/spool", "evidence": "container:nano-ocsf-poc"}]},
            "containers": {"ok": True, "rows": [
                {"container": "nano-ocsf-poc", "service": "nano-ocsf-poc", "state": "running",
                 "status": "Up 2 days (unhealthy)", "restarts": 1, "oom_killed": False, "exit_code": 0,
                 "health": "unhealthy", "failing_streak": 3},
                {"container": "nanosiem-search", "service": "nanosiem-search", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
            ]},
            "nanostore-health": {"ok": True, "rows": [{
                **health_obj, "container": "nano-ocsf-poc", "url": "http://127.0.0.1:18080/health",
                "tier0_active_throttled_rules": 3, "tier0_signals_suppressed_total": 1420, "tier0_max_signals_per_rule_per_min": 600,
            }]},
            "nanostore-search-health": {"ok": True, "rows": [{
                **search_health, "container": "nanosiem-search", "url": "http://127.0.0.1:3002/health",
                "segments": 1420, "total_rows": 9120044, "generation": 412990, "pressure": "critical",
            }]},
            "disk-free": {"ok": True, "rows": [{"filesystem": "/dev/nvme0n1p1", "size": 536870912000,
                                                "used": 504658657280, "available": 32212254720,
                                                "use_pct": 94, "mounted_on": "/var/lib/nanostore"}]},
        },
    }
    f["probes/probes.json"] = json.dumps(probes, indent=1) + "\n"
    write_bundle("nanostore-degraded-backpressure", f"nano-support-{host}-20261201T150000Z", f)


def make_agentlane_misconfig() -> None:
    host = "spool-al-1"
    h = f"hosts/{host}"
    f = _base_single_vm_files(host, disk_pct=38)
    # Replace the valid CIDR line with an invalid one
    f[f"{h}/env.txt"] = f[f"{h}/env.txt"].replace(
        "NANO_AGENTLANE_INTERNAL_CIDRS=192.0.2.0/24,198.51.100.0/24",
        "NANO_AGENTLANE_INTERNAL_CIDRS=not-a-cidr,192.0.2.0/24",
    )
    health_obj = {
        "status": "ok", "ready": True, "ingestion_paused": False,
        "disk_backpressured": False, "disk_emergency_paused": False, "wal_cap_exceeded": False,
        "parsers_loaded": 69, "hot_reload_gen": 26,
        "tier0_breaker": {"active_throttled_rules": 0, "signals_suppressed_total": 0, "max_signals_per_rule_per_min": 600},
    }
    search_health = {"status": "ok", "nano_ocsf": {"segments": 64, "total_rows": 210000, "generation": 10022, "pressure": "normal"}}
    agentlane_obj = {
        "enabled": True, "reconciled": False, "allowlist_required": True,
        "internal_cidrs_error": "invalid CIDR entry 'not-a-cidr' in NANO_AGENTLANE_INTERNAL_CIDRS",
    }
    f[f"{h}/nanostore.txt"] = (
        f"## health\n{json.dumps(health_obj)}\n\n"
        f"## search-health\n{json.dumps(search_health)}\n\n"
        f"## agentlane\n{json.dumps(agentlane_obj)}\n"
    )
    f[f"{h}/logs/nanosiem-api.log"] = "\n".join([
        rust(5, 1, "ERROR", "nanosiem_api::agentlane",
             "Agent Lane reconciliation failed: reconciled=false allowlist_required=true "
             "internal_cidrs_error=invalid CIDR entry 'not-a-cidr' in NANO_AGENTLANE_INTERNAL_CIDRS",
             service="nanosiem-api"),
        rust(6, 4, "WARN", "nanosiem_api::agentlane",
             "Rejected Agent Lane request from 203.0.113.44: allowlist_required and policy not reconciled",
             service="nanosiem-api"),
    ]) + "\n"
    f[f"{h}/logs/nano-ocsf-poc.log"] = (
        rust(2, 0, "INFO", "nano_ocsf::serve", "nano/spool ready parsers_loaded=69", service="nano-ocsf-poc") + "\n"
    )
    probes = {
        "tool": "support", "tool_version": "0.1.0", "kind": "probes", "collected_utc": "2026-12-01T15:00:05Z",
        "host": host, "since_seconds": 86400, "redactions": 1, "contains_event_data": False,
        "storage_engine": "nanostore",
        "probes": {
            "storage-engine": {"ok": True, "rows": [{"engine": "nanostore", "label": "nano/spool", "evidence": "env:NANO_STORAGE_ENGINE=nanostore"}]},
            "containers": {"ok": True, "rows": [
                {"container": "nano-ocsf-poc", "service": "nano-ocsf-poc", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
                {"container": "nanosiem-api", "service": "nanosiem-api", "state": "running",
                 "status": "Up 2 days (healthy)", "restarts": 0, "oom_killed": False, "exit_code": 0, "health": "healthy"},
            ]},
            "disk-free": {"ok": True, "rows": [{"filesystem": "/dev/nvme0n1p1", "size": 536870912000,
                                                "used": 204010946560, "available": 332859965440,
                                                "use_pct": 38, "mounted_on": "/var/lib/nanostore"}]},
        },
    }
    f["probes/probes.json"] = json.dumps(probes, indent=1) + "\n"
    write_bundle("nanostore-agentlane-misconfig", f"nano-support-{host}-20261201T150000Z", f)


def make_multivm_compactor() -> None:
    h_in = "hosts/spool-ingest-1"
    h_data = "hosts/spool-data-1"
    f: dict = {}
    f["MANIFEST.json"] = json.dumps({
        "tool": "nano support-bundle", "tool_version": "1", "created_utc": "2026-12-01T15:00:00Z",
        "mode": "Compose role split", "since_seconds": 86400, "max_log_mb": 20, "redactions": 22,
        "contains_event_data": False, "install_id": "inst_01jmultivmexample000000", "version": VERSION,
        "edition": "enterprise", "inventory": "/etc/nano/inventory.yaml",
        "hosts": [
            {"name": "spool-ingest-1", "local": True, "ok": True, "notes": []},
            {"name": "spool-data-1", "address": "192.0.2.21", "ok": True, "notes": []},
        ],
        "notes": [], "files": [],
    }, indent=2) + "\n"
    f["README.md"] = "# nano support bundle\n\n(synthetic multi-VM nano/spool fixture)\n"
    f["cluster/clock-skew.txt"] = ("collector\tspool-ingest-1\t2026-12-01T15:00:00Z\n"
                                   "host\tskew_s\trtt_s\tdetail\nspool-data-1\t0.004\t0.009\t\n")

    # Host 1: ingest + search + agentlane + api
    f[f"{h_in}/host.json"] = json.dumps({"host": "spool-ingest-1", "hostname": "spool-ingest-1", "mode": "role-split",
                                         "roles": "ingest,search,agentlane,app", "version": VERSION, "edition": "enterprise"}, indent=2) + "\n"
    f[f"{h_in}/host.txt"] = ("## host\nhostname: spool-ingest-1\nmode: role-split\n"
                             "compose_file: deploy/compose/docker-compose.nanostore-multivm.yml\n")
    f[f"{h_in}/env.txt"] = (
        f"NANO_VERSION={VERSION}\nNANO_EDITION=enterprise\nNANO_STORAGE_ENGINE=spool\n"
        "COMPOSE_FILE=deploy/compose/docker-compose.nanostore-multivm.yml\n"
        "NANO_COLD_TIER_PROVIDER=rustfs\nNANO_COLD_TIER_ENDPOINT=http://rustfs:9000\n"
        "NANO_COLD_TIER_BUCKET=nanostore\nNANO_OCSF_MAX_WAL_BYTES=2147483648\n"
        "NANO_AGENTLANE_INTERNAL_CIDRS=192.0.2.0/24\n"
    )
    f[f"{h_in}/containers.txt"] = (
        "## nano-ocsf-ingest-1\nservice=nano-ocsf-ingest-1 restarts=0 oom=false exit=0 started=2026-11-30T00:00:00Z finished=0001-01-01T00:00:00Z error=\nhealth=healthy failing_streak=0\n\n"
        "## nano-ocsf-ingest-2\nservice=nano-ocsf-ingest-2 restarts=0 oom=false exit=0 started=2026-11-30T00:00:00Z finished=0001-01-01T00:00:00Z error=\nhealth=healthy failing_streak=0\n\n"
        "## nanosiem-search\nservice=nanosiem-search restarts=0 oom=false exit=0 started=2026-11-30T00:00:00Z finished=0001-01-01T00:00:00Z error=\nhealth=healthy failing_streak=0\n\n"
        "## nanosiem-agentlane\nservice=nanosiem-agentlane restarts=0 oom=false exit=0 started=2026-11-30T00:00:00Z finished=0001-01-01T00:00:00Z error=\nhealth=healthy failing_streak=0\n"
    )
    f[f"{h_in}/nanostore.txt"] = (
        "## ingest-1 health\n"
        + json.dumps({"container": "nano-ocsf-ingest-1", "status": "ok", "ready": True,
                      "ingestion_paused": False, "disk_backpressured": False, "disk_emergency_paused": False,
                      "wal_cap_exceeded": False, "parsers_loaded": 69, "hot_reload_gen": 26,
                      "tier0_breaker": {"active_throttled_rules": 0, "signals_suppressed_total": 0, "max_signals_per_rule_per_min": 600}})
        + "\n\n## ingest-2 stats\n"
        + json.dumps({"container": "nano-ocsf-ingest-2", "wal_bytes": 1954545664, "wal_max_bytes": 2147483648,
                      "disk_used_pct": 54.0, "flush_errors": 3})
        + "\n\n## search-health\n"
        + json.dumps({"status": "ok", "nano_ocsf": {"segments": 980, "total_rows": 5400000, "generation": 510200, "pressure": "normal"}})
        + "\n"
    )
    f[f"{h_in}/logs/nano-ocsf-ingest-2.log"] = (
        rust(22, 1, "WARN", "nano_ocsf::flush",
             "object store PutObject failed to rustfs:9000; WAL growing toward cap",
             service="nano-ocsf-ingest-2") + "\n"
    )

    # Host 2: compactor + rustfs + postgres + redis
    f[f"{h_data}/host.json"] = json.dumps({"host": "spool-data-1", "hostname": "spool-data-1", "mode": "role-split",
                                           "roles": "compactor,objectstore,postgres", "version": VERSION, "edition": "enterprise"}, indent=2) + "\n"
    f[f"{h_data}/containers.txt"] = (
        "## nano-ocsf-compactor\nservice=nano-ocsf-compactor restarts=4 oom=false exit=1 started=2026-12-01T14:50:00Z finished=2026-12-01T14:49:55Z error=\nhealth=unhealthy failing_streak=4\n\n"
        "## rustfs\nservice=rustfs restarts=3 oom=false exit=1 started=2026-12-01T14:52:00Z finished=2026-12-01T14:51:50Z error=\nhealth=unhealthy failing_streak=5\n\n"
        "## postgres\nservice=postgres restarts=0 oom=false exit=0 started=2026-11-30T00:00:00Z finished=0001-01-01T00:00:00Z error=\nhealth=healthy failing_streak=0\n"
    )
    f[f"{h_data}/nanostore.txt"] = (
        "## compactor\n"
        + json.dumps({"role": "compactor", "node_id": "compactor-1", "healthy": False,
                      "manifest_ok": False, "manifest_error": "manifest checksum mismatch on generation 510201",
                      "compaction_errors": 4, "gc_errors": 2, "missing_segments": 1,
                      "object_store_ok": False, "leader_lock_error": "advisory lock timeout"})
        + "\n"
    )
    f[f"{h_data}/logs/nano-ocsf-compactor.log"] = "\n".join([
        rust(20, 1, "ERROR", "nano_ocsf::compactor",
             "compaction failed: PutObject connection refused to rustfs:9000", service="nano-ocsf-compactor"),
        rust(21, 5, "ERROR", "nano_ocsf::manifest",
             "manifest checksum verification failed for generation 510201", service="nano-ocsf-compactor"),
    ]) + "\n"
    f[f"{h_data}/logs/rustfs.log"] = (
        docker(19, 50, "2026-12-01T14:19:50Z ERROR rustfs: storage backend /data I/O error") + "\n"
    )
    probes = {
        "tool": "support", "tool_version": "0.1.0", "kind": "probes", "collected_utc": "2026-12-01T15:00:05Z",
        "host": "spool-data-1", "since_seconds": 86400, "redactions": 2, "contains_event_data": False,
        "storage_engine": "nanostore",
        "probes": {
            "storage-engine": {"ok": True, "rows": [{"engine": "nanostore", "label": "nano/spool", "evidence": "container:nano-ocsf-compactor"}]},
            "nanostore-pg-segments": {"ok": True, "rows": [
                {"compaction_level": 0, "segment_count": 820, "total_rows": 4100000, "bytes": 4294967296},
                {"compaction_level": 1, "segment_count": 140, "total_rows": 1100000, "bytes": 1073741824},
                {"compaction_level": 2, "segment_count": 20, "total_rows": 200000, "bytes": 268435456},
            ]},
            "disk-free": {"ok": True, "rows": [{"filesystem": "/dev/nvme1n1p1", "size": 1073741824000,
                                                "used": 579820584960, "available": 493921239040,
                                                "use_pct": 54, "mounted_on": "/var/lib/nanostore-compactor"}]},
        },
    }
    f["probes/probes.json"] = json.dumps(probes, indent=1) + "\n"
    write_bundle("nanostore-multivm-compactor", "nano-support-spool-cluster-20261201T150000Z", f)


def main() -> None:
    make_healthy()
    make_degraded_backpressure()
    make_agentlane_misconfig()
    make_multivm_compactor()


if __name__ == "__main__":
    main()

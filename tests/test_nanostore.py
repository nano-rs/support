#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""nano/spool engine detection, bundle parsing, zero false positives, live probing and diagnostics."""
from __future__ import annotations

import argparse
import http.server
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest

from helpers import (
    FIXTURE,
    FIXTURE_SPOOL_AGENTLANE,
    FIXTURE_SPOOL_DEGRADED,
    FIXTURE_SPOOL_HEALTHY,
    FIXTURE_SPOOL_MULTIVM,
    ROOT,
    nano_tool,
    nano_tool_path,
    support,
)

CLI = os.path.join(ROOT, "bin", "support")


def _bundle_from_files(files: dict, label: str = "synthetic") -> support.Bundle:
    b = support.Bundle(label)
    b.ingest(files)
    return b


class EngineDetectionTests(unittest.TestCase):
    def test_detect_via_nanostore_txt(self):
        b = _bundle_from_files({"hosts/h1/nanostore.txt": '## health\n{"status":"ok","ready":true}\n'})
        self.assertEqual(b.engine_info["engine"], "nanostore")
        self.assertEqual(b.engine_info["label"], "nano/spool")
        facts = {f["key"]: f["value"] for f in b.facts}
        self.assertEqual(facts["storage.engine"], "nanostore")
        self.assertEqual(facts["storage.engine_label"], "nano/spool")

    def test_detect_via_env_storage_engine_nanostore_and_spool(self):
        for val in ("nanostore", "spool", "NANOSTORE", "SPOOL"):
            with self.subTest(val=val):
                b = _bundle_from_files({"hosts/h1/env.txt": f"NANO_STORAGE_ENGINE={val}\nNANO_VERSION=2.5.0-rc.1\n"})
                self.assertEqual(b.engine_info["engine"], "nanostore")

    def test_detect_via_compose_nanostore_filename(self):
        b = _bundle_from_files({
            "hosts/h1/env.txt": "COMPOSE_FILE=deploy/compose/docker-compose.nanostore-multivm.yml\n",
        })
        self.assertEqual(b.engine_info["engine"], "nanostore")

    def test_detect_via_containers_and_k8s_pods(self):
        b = _bundle_from_files({
            "hosts/h1/containers.txt": (
                "## nano-ingest-1\nservice=nano-ingest restarts=0 oom=false exit=0 started=a finished=b error=\nhealth=healthy\n\n"
                "## nano-compactor\nservice=nano-compactor restarts=0 oom=false exit=0 started=a finished=b error=\nhealth=healthy\n"
            ),
        })
        self.assertEqual(b.engine_info["engine"], "nanostore")

        k8s = _bundle_from_files({
            "cluster.txt": (
                "## pods\n"
                "NAME                 READY   STATUS    RESTARTS   AGE\n"
                "nano-ingest-0        1/1     Running   0          2d\n"
                "nano-compactor-0     1/1     Running   0          2d\n"
                "nano-api-abcde       1/1     Running   0          2d\n"
            ),
        })
        self.assertEqual(k8s.engine_info["engine"], "nanostore")

    def test_detect_via_storage_backend_in_helm_or_host(self):
        b = _bundle_from_files({
            "helm.txt": '## values (secrets removed)\n{\n  "storage_backend": "nanostore"\n}\n',
        })
        self.assertEqual(b.engine_info["engine"], "nanostore")

        b2 = _bundle_from_files({"hosts/h1/host.txt": "## host\nhostname: h1\nstorage_backend: nanostore\n"})
        self.assertEqual(b2.engine_info["engine"], "nanostore")

    def test_migrator_binary_name_does_not_trigger_clickhouse(self):
        """nanosiem-migrator runs /usr/local/bin/clickhouse_migrator in PG-only mode on nano/spool."""
        b = _bundle_from_files({
            "hosts/h1/compose.txt": (
                "## compose ps\n"
                "NAME                IMAGE                          COMMAND                              SERVICE            STATUS\n"
                "nano-ocsf-poc       ghcr.io/nano-rs/nano-ocsf:2.5  \"serve --role all\"                   nano-ocsf-poc      Up 2 days (healthy)\n"
                "nanosiem-migrator   ghcr.io/nano-rs/nano-api:2.5   \"/usr/local/bin/clickhouse_migrator\" nanosiem-migrator  Exited (0) 2 days ago\n"
            ),
        })
        self.assertEqual(b.engine_info["engine"], "nanostore")

    def test_clickhouse_fixture_stays_clickhouse(self):
        b = support.Bundle.from_path(FIXTURE)
        self.assertEqual(b.engine_info["engine"], "clickhouse")
        self.assertEqual(b.engine_info["label"], "ClickHouse")

    def test_dual_engine_detected_when_both_present(self):
        b = _bundle_from_files({
            "hosts/h1/nanostore.txt": '## health\n{"status":"ok","ready":true}\n',
            "hosts/h1/clickhouse.txt": "## version\nversion\n26.10\n",
        })
        self.assertEqual(b.engine_info["engine"], "dual")


class ZeroFalsePositiveTests(unittest.TestCase):
    def test_nanostore_suppresses_clickhouse_keeper_vector_absent_diagnostics(self):
        """Even if legacy probes recorded ClickHouse/Vector/Keeper missing on a nano/spool bundle,
        analyze_bundle MUST emit zero ClickHouse, Keeper, or Vector findings."""
        b = _bundle_from_files({
            "hosts/h1/env.txt": "NANO_STORAGE_ENGINE=nanostore\nNANO_VERSION=2.5.0-rc.1\n",
            "hosts/h1/nanostore.txt": (
                '## health\n{"status":"ok","ready":true,"ingestion_paused":false,"disk_backpressured":false,'
                '"disk_emergency_paused":false,"wal_cap_exceeded":false,"parsers_loaded":69,"hot_reload_gen":1,'
                '"tier0_breaker":{"active_throttled_rules":0,"signals_suppressed_total":0,"max_signals_per_rule_per_min":600}}\n\n'
                '## search-health\n{"status":"ok","nano_ocsf":{"segments":10,"total_rows":100,"generation":1,"pressure":"normal"}}\n'
            ),
            "probes/probes.json": json.dumps({
                "host": "h1", "collected_utc": "2026-12-01T15:00:00Z", "probes": {
                    "clickhouse": {"ok": False, "error": "clickhouse is not running on this host"},
                    "vector-topology": {"ok": False, "error": "no running vector or vector-netns container"},
                    "vector-config-files": {"ok": False, "error": "/opt/nano/config/vector not found"},
                    "health": {"ok": True, "rows": [
                        {"service": "nano-api", "url": "http://127.0.0.1:3000/health", "ok": True, "detail": '{"status":"ok"}'},
                        {"service": "vector-netns", "url": "http://127.0.0.1:8686/health", "ok": False,
                         "detail": "container not running"},
                    ]},
                },
            }),
        })
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        self.assertEqual(report["status"], "healthy")
        self.assertEqual(report["findings"], [])

    def test_clickhouse_fixture_has_no_nanostore_false_positives(self):
        report = support.analyze_bundle(support.Bundle.from_path(FIXTURE))
        self.assertEqual(report["engine"], "clickhouse")
        self.assertEqual(report["status"], "critical")
        ids = {f["id"] for f in report["findings"]}
        self.assertIn("vector.crash_loop", ids)
        self.assertIn("clickhouse.code_241", ids)
        self.assertIn("clickhouse.code_252", ids)
        self.assertIn("license.grace_period", ids)
        self.assertFalse(any(fid.startswith(("nanostore.", "agentlane.")) for fid in ids), ids)


class FixtureDiagnosisTests(unittest.TestCase):
    def test_healthy_single_vm(self):
        b = support.Bundle.from_path(FIXTURE_SPOOL_HEALTHY)
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        self.assertEqual(report["engine_label"], "nano/spool")
        self.assertEqual(report["version"], "2.5.0-rc.1")
        self.assertEqual(report["status"], "healthy")
        self.assertEqual(report["findings"], [])
        self.assertEqual(b.notes, [])

    def test_degraded_backpressure_tier0_and_etch(self):
        b = support.Bundle.from_path(FIXTURE_SPOOL_DEGRADED)
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        self.assertEqual(report["status"], "critical")
        ids = {f["id"] for f in report["findings"]}
        for expected in (
            "nanostore.disk_emergency_paused",
            "nanostore.wal_cap_exceeded",
            "nanostore.disk_backpressured",
            "nanostore.ingestion_paused",
            "nanostore.ingest_not_ready",
            "nanostore.search_pressure",
            "nanostore.tier0_breaker_active",
            "nanostore.etch_parser_error",
            "disk.critical./var/lib/nanostore",
        ):
            self.assertIn(expected, ids, ids)
        self.assertFalse(any(f["component"] in ("clickhouse", "vector", "keeper") for f in report["findings"]))
        # Structured JSON details should win over raw metric lines
        t0 = next(f for f in report["findings"] if f["id"] == "nanostore.tier0_breaker_active")
        self.assertIn("signals_suppressed_total=1420", t0["detail"])

    def test_agentlane_misconfig(self):
        b = support.Bundle.from_path(FIXTURE_SPOOL_AGENTLANE)
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        self.assertEqual(report["status"], "critical")
        ids = {f["id"] for f in report["findings"]}
        self.assertIn("agentlane.internal_cidrs_error", ids)
        self.assertIn("agentlane.allowlist_required", ids)
        self.assertIn("agentlane.not_reconciled", ids)
        self.assertFalse(any(f["component"] in ("clickhouse", "vector", "keeper") for f in report["findings"]))

    def test_multivm_compactor(self):
        b = support.Bundle.from_path(FIXTURE_SPOOL_MULTIVM)
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        self.assertEqual(report["status"], "critical")
        ids = {f["id"] for f in report["findings"]}
        self.assertIn("nanostore.manifest_unhealthy", ids)
        self.assertIn("nanostore.compactor_unhealthy", ids)
        self.assertIn("nanostore.l0_segment_backlog", ids)
        self.assertIn("nanostore.wal_high_usage", ids)
        self.assertIn("containers.unhealthy.nano-ocsf-compactor", ids)
        self.assertIn("containers.unhealthy.rustfs", ids)
        self.assertFalse(any(f["component"] in ("clickhouse", "vector", "keeper") for f in report["findings"]))
        pg_segs = [p["value"] for p in b.probes if p["name"] == "nanostore-pg-segments"]
        self.assertTrue(pg_segs and "compaction_level" in pg_segs[0] and "bytes" in pg_segs[0])

    def test_standalone_nanostore_json_files(self):
        """A bundle with nanostore/*.json files parses identically to nanostore.txt sections."""
        b = _bundle_from_files({
            "nanostore/health.json": json.dumps({
                "status": "ok", "ready": True, "ingestion_paused": False,
                "disk_backpressured": False, "disk_emergency_paused": False, "wal_cap_exceeded": False,
                "parsers_loaded": 0, "hot_reload_gen": 1,
                "tier0_breaker": {"active_throttled_rules": 0, "signals_suppressed_total": 5, "max_signals_per_rule_per_min": 600},
            }),
            "nanostore/search-health.json": json.dumps({
                "status": "ok", "nano_ocsf": {"segments": 10, "total_rows": 500, "generation": 2, "pressure": "normal"},
            }),
        })
        report = support.analyze_bundle(b)
        self.assertEqual(report["engine"], "nanostore")
        ids = {f["id"] for f in report["findings"]}
        self.assertIn("nanostore.no_parsers_loaded", ids)
        self.assertIn("nanostore.tier0_signals_suppressed", ids)


class DiagnoseCliTests(unittest.TestCase):
    def test_diagnose_json_and_fail_on(self):
        p = subprocess.run([sys.executable, "-I", CLI, "diagnose", "--json", FIXTURE_SPOOL_HEALTHY],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        doc = json.loads(p.stdout)
        self.assertEqual(doc["engine"], "nanostore")
        self.assertEqual(doc["status"], "healthy")

        p2 = subprocess.run([sys.executable, "-I", CLI, "diagnose", "--fail-on", "critical", FIXTURE_SPOOL_DEGRADED],
                            capture_output=True, text=True, timeout=60)
        self.assertEqual(p2.returncode, 1)
        self.assertIn("Storage engine: nano/spool (nanostore)", p2.stdout)
        self.assertIn("nanostore.wal_cap_exceeded", p2.stdout)


SPOOL_DOCKER_STUB = textwrap.dedent(r'''
    #!/usr/bin/env python3
    import json, sys
    a = sys.argv[1:]
    containers = [
        {"Name": "nano-ocsf-poc", "Service": "nano-ocsf-poc", "State": "running", "Health": "healthy", "Status": "Up 1h", "Image": "ghcr.io/nano-rs/nano-ocsf:2.5.0-rc.1"},
        {"Name": "nanosiem-search", "Service": "nanosiem-search", "State": "running", "Health": "healthy", "Status": "Up 1h", "Image": "ghcr.io/nano-rs/nano-search:2.5.0-rc.1"},
        {"Name": "nanosiem-api", "Service": "nanosiem-api", "State": "running", "Health": "healthy", "Status": "Up 1h", "Image": "ghcr.io/nano-rs/nano-api:2.5.0-rc.1"},
        {"Name": "nanosiem-jobs", "Service": "nanosiem-jobs", "State": "running", "Health": "healthy", "Status": "Up 1h", "Image": "ghcr.io/nano-rs/nano-jobs:2.5.0-rc.1"},
        {"Name": "postgres", "Service": "postgres", "State": "running", "Health": "healthy", "Status": "Up 1h", "Image": "postgres:17"},
    ]
    if a[:1] == ["compose"] or a[:1] == ["ps"]:
        if "json" in a:
            print("\n".join(json.dumps(c) for c in containers))
        elif a[:1] == ["ps"]:
            for c in containers:
                print(f"{c['Name']}\t{c['Service']}\t{c['State']}\t{c['Status']}")
        else:
            print("NAME             SERVICE          STATUS")
            for c in containers:
                print(f"{c['Name']:<16} {c['Service']:<16} {c['Status']}")
        sys.exit(0)
    if a[:1] == ["inspect"]:
        if "--format" in a:
            print("ok")
            sys.exit(0)
        out = [{"Name": "/" + c["Name"], "RestartCount": 0,
                "State": {"OOMKilled": False, "ExitCode": 0, "Restarting": False,
                          "Health": {"Status": "healthy", "FailingStreak": 0}},
                "HostConfig": {"Memory": 0, "RestartPolicy": {"Name": "unless-stopped"}}}
               for c in containers if c["Name"] in a]
        print(json.dumps(out))
        sys.exit(0)
    if a[:1] == ["exec"]:
        joined = " ".join(a)
        if "psql" in joined:
            if "to_regclass" in joined:
                print("present\nt\n(1 row)")
            elif "nanostore_segments" in joined:
                if "compaction_level" not in joined or "sum(bytes)" not in joined:
                    print("ERROR: column does not exist", file=sys.stderr)
                    sys.exit(1)
                print("compaction_level\tsegment_count\ttotal_rows\tbytes\n0\t12\t50000\t1048576\n(1 row)")
            else:
                print("version\tdescription\tsuccess\n420\tx\tt\n(1 row)")
            sys.exit(0)
        if "18080" in joined and "/metrics" in joined:
            print("# TYPE nanostore_wal_bytes gauge\nnanostore_wal_bytes 2048\n")
            sys.exit(0)
        if "18080" in joined and "/stats" in joined:
            print('{"wal_bytes":2048,"wal_max_bytes":2147483648,"disk_used_pct":31.5}')
            sys.exit(0)
        if "18080" in joined and "/readyz" in joined:
            print('{"status":"ready","ready":true,"ingestion_paused":false,"disk_backpressured":false,"disk_emergency_paused":false,"wal_cap_exceeded":false,"parsers_loaded":69}')
            sys.exit(0)
        if "18080" in joined and "/health" in joined:
            print('{"status":"ok","ready":true,"ingestion_paused":false,"disk_backpressured":false,"disk_emergency_paused":false,"wal_cap_exceeded":false,"parsers_loaded":69,"hot_reload_gen":26,"tier0_breaker":{"active_throttled_rules":0,"signals_suppressed_total":0,"max_signals_per_rule_per_min":600}}')
            sys.exit(0)
        if "3002" in joined:
            print('{"status":"ok","ready":true,"nano_ocsf":{"segments":12,"total_rows":50000,"generation":42,"pressure":"normal"}}')
            sys.exit(0)
        if "3000" in joined or "3001" in joined:
            print('{"status":"ok"}')
            sys.exit(0)
        sys.exit(0)
    sys.exit(0)
''')


class SpoolLiveProberTests(unittest.TestCase):
    def test_compose_prober_probes_nanostore_and_skips_clickhouse_vector(self):
        with tempfile.TemporaryDirectory(prefix="spool-probe-") as tmp:
            install = os.path.join(tmp, "nano")
            os.makedirs(os.path.join(install, "scripts"))
            with open(nano_tool_path(), "rb") as src, \
                    open(os.path.join(install, "scripts", "nano-support-bundle"), "wb") as dst:
                dst.write(src.read())
            with open(os.path.join(install, ".env"), "w") as fh:
                fh.write("NANO_VERSION=2.5.0-rc.1\nNANO_STORAGE_ENGINE=nanostore\n"
                         "NANO_INTERNAL_CONTROL_TOKEN=ctrlSecretValue-12345678\n")
            bindir = os.path.join(tmp, "bin")
            os.makedirs(bindir)
            stub = os.path.join(bindir, "docker")
            with open(stub, "w") as fh:
                fh.write(SPOOL_DOCKER_STUB.lstrip())
            os.chmod(stub, 0o755)
            env = {**os.environ, "PATH": bindir + os.pathsep + os.environ.get("PATH", ""), "HOME": tmp}
            p = subprocess.run([sys.executable, "-I", CLI, "_probe", "--install-dir", install, "--since", "1h"],
                               env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            doc = json.loads(p.stdout)
            self.assertEqual(doc["storage_engine"], "nanostore")
            probes = doc["probes"]
            self.assertIn("nanostore-health", probes)
            self.assertIn("nanostore-readyz", probes)
            self.assertIn("nanostore-stats", probes)
            self.assertIn("nanostore-metrics", probes)
            self.assertIn("nanostore-search-health", probes)
            self.assertIn("nanostore-pg-segments", probes)
            # ClickHouse and Vector probes must NOT be emitted on pure nano/spool installs
            for forbidden in ("clickhouse", "vector-topology", "vector-metrics", "vector-config-files"):
                self.assertNotIn(forbidden, probes)
            health_urls = [r.get("url", "") for r in probes["health"]["rows"]]
            self.assertFalse(any("8686" in u for u in health_urls), health_urls)
            self.assertTrue(any("18080/health" in u for u in health_urls), health_urls)
            self.assertEqual(probes["nanostore-health"]["rows"][0]["parsers_loaded"], 69)
            self.assertEqual(probes["nanostore-search-health"]["rows"][0]["pressure"], "normal")

    def test_kube_prober_skips_clickhouse_and_vector_on_nanostore_pods(self):
        sb = nano_tool()
        kp = support.KubeProber(sb, argparse.Namespace(context=None, namespace="nano", since=3600), sb.Redactor())
        pods_json = json.dumps({"items": [
            {"metadata": {"name": "nano-ingest-0"}, "status": {"phase": "Running", "containerStatuses": []},
             "spec": {"containers": [{"name": "nano-ingest", "image": "ghcr.io/nano-rs/nano-ocsf:2.5.0-rc.1"}]}},
            {"metadata": {"name": "nano-compactor-0"}, "status": {"phase": "Running", "containerStatuses": []},
             "spec": {"containers": [{"name": "nano-compactor", "image": "ghcr.io/nano-rs/nano-ocsf:2.5.0-rc.1"}]}},
            {"metadata": {"name": "nano-search-0"}, "status": {"phase": "Running", "containerStatuses": []},
             "spec": {"containers": [{"name": "search", "image": "ghcr.io/nano-rs/nano-search:2.5.0-rc.1"}]}},
        ]})
        seen = []

        def fake_run(cmd, timeout=0, input_text=None):
            seen.append(cmd)
            joined = " ".join(cmd)
            if "get pods" in joined:
                return 0, pods_json, ""
            if "18080" in joined and "/health" in joined:
                return 0, '{"status":"ok","ready":true,"parsers_loaded":69}', ""
            if "18080" in joined and "/readyz" in joined:
                return 0, '{"status":"ready","ready":true}', ""
            if "18080" in joined and "/stats" in joined:
                return 0, '{"wal_bytes":1024}', ""
            if "18080" in joined and "/metrics" in joined:
                return 0, "nanostore_wal_bytes 1024\n", ""
            if "3002" in joined:
                return 0, '{"status":"ok","nano_ocsf":{"segments":5,"total_rows":100,"generation":1,"pressure":"normal"}}', ""
            return 0, "", ""

        orig = support.run
        support.run = fake_run
        try:
            kp.discover()
            kp.nanostore()
            kp.clickhouse()
            kp.vector()
        finally:
            support.run = orig
        self.assertEqual(kp.engine_info["engine"], "nanostore")
        self.assertIn("nanostore-health", kp.out)
        self.assertIn("nanostore-search-health", kp.out)
        self.assertFalse(any(k.startswith(("ch-", "vector-")) for k in kp.out), list(kp.out))

    def test_kube_prober_probes_single_vm_nanostore_sidecars_with_explicit_container(self):
        """P1-B2: single-VM Helm pod nanostore-single-0 runs ingest, search and agentlane as sidecars."""
        sb = nano_tool()
        kp = support.KubeProber(sb, argparse.Namespace(context=None, namespace="nano", since=3600), sb.Redactor())
        pods_json = json.dumps({"items": [
            {"metadata": {"name": "nanostore-single-0"}, "status": {"phase": "Running", "containerStatuses": []},
             "spec": {"containers": [
                 {"name": "api", "image": "ghcr.io/nano-rs/nano-api:2.5.0-rc.1"},
                 {"name": "nanostore", "image": "ghcr.io/nano-rs/nano-ocsf:2.5.0-rc.1"},
                 {"name": "search", "image": "ghcr.io/nano-rs/nano-search:2.5.0-rc.1"},
                 {"name": "agentlane", "image": "ghcr.io/nano-rs/nano-search:2.5.0-rc.1"},
             ]}},
        ]})
        exec_calls = []

        def fake_run(cmd, timeout=0, input_text=None):
            joined = " ".join(cmd)
            if "get pods" in joined:
                return 0, pods_json, ""
            if "exec" in cmd:
                c_idx = cmd.index("-c")
                pod_name = cmd[c_idx - 1]
                container = cmd[c_idx + 1]
                exec_calls.append((pod_name, container, cmd[-3], cmd[-2], cmd[-1]))
                port, path = cmd[-3], cmd[-2]
                if port == "18080" and path == "/readyz":
                    # HTTP 503 degraded JSON body must be preserved intact.
                    return 0, (
                        '{"status":"degraded","ready":false,"disk_backpressured":true,'
                        '"disk_emergency_paused":true,"wal_cap_exceeded":false,'
                        '"pause_reason":"disk usage above emergency watermark"}\n__HTTP_STATUS__:503\n'
                    ), ""
                if port == "18080" and path == "/health":
                    return 0, '{"status":"ok","ready":true,"parsers_loaded":69}\n__HTTP_STATUS__:200\n', ""
                if port == "18080" and path == "/stats":
                    return 0, '{"wal_bytes":1024,"vrl_error_events":0}\n__HTTP_STATUS__:200\n', ""
                if port == "18080" and path == "/metrics":
                    return 0, "nanostore_wal_bytes 1024\n__HTTP_STATUS__:200\n", ""
                if port == "3002":
                    return 0, '{"status":"ok","ready":true,"nano_ocsf":{"segments":10,"total_rows":500,"generation":2,"pressure":"normal"}}\n__HTTP_STATUS__:200\n', ""
                if port == "3003":
                    return 0, '{"status":"ok","ready":true,"reconciled":false,"allowlist_required":true}\n__HTTP_STATUS__:200\n', ""
            return 0, "", ""

        orig = support.run
        support.run = fake_run
        try:
            kp.discover()
            kp.nanostore()
        finally:
            support.run = orig

        self.assertEqual(kp.engine_info["engine"], "nanostore")
        probed_containers = {(pod, ctr, port) for pod, ctr, port, _path, _auth in exec_calls}
        self.assertIn(("nanostore-single-0", "nanostore", "18080"), probed_containers)
        self.assertIn(("nanostore-single-0", "search", "3002"), probed_containers)
        self.assertIn(("nanostore-single-0", "agentlane", "3003"), probed_containers)
        # api container must never be probed as ingest/search/agentlane
        self.assertFalse(any(ctr == "api" for _p, ctr, _port, _path, _a in exec_calls))
        # HTTP 503 degraded /readyz JSON fields are preserved
        ready_row = kp.out["nanostore-readyz"]["rows"][0]
        self.assertTrue(ready_row["disk_emergency_paused"])
        self.assertEqual(ready_row["pause_reason"], "disk usage above emergency watermark")
        self.assertEqual(ready_row["http_status"], 503)
        # Both search and agentlane sidecars appear in nanostore-search-health
        search_containers = {r["container"] for r in kp.out["nanostore-search-health"]["rows"]}
        self.assertIn("nanostore-single-0/search", search_containers)
        self.assertIn("nanostore-single-0/agentlane", search_containers)


class AuditRegressionTests(unittest.TestCase):
    """Regression coverage for HTTP 503 JSON preservation, PG segment schema, and wire contracts."""

    def test_nanostore_curl_sh_preserves_503_json_and_passes_token_via_stdin(self):
        """P0-B1: NANOSTORE_CURL_SH omits -f, preserves 503 JSON, and sends tokens via -K - stdin."""
        self.assertNotIn("-fsS", support.NANOSTORE_CURL_SH)
        self.assertNotIn(" -f ", support.NANOSTORE_CURL_SH)
        self.assertNotIn("-H ", support.NANOSTORE_CURL_SH)
        self.assertIn("-K -", support.NANOSTORE_CURL_SH)
        self.assertIn("curl -sS -m 10 -k", support.NANOSTORE_CURL_SH)

        received_headers = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                received_headers[self.path] = dict(self.headers)
                if self.path == "/readyz":
                    payload = json.dumps({
                        "status": "degraded", "ready": False,
                        "disk_backpressured": True, "disk_emergency_paused": True,
                        "wal_cap_exceeded": True, "pause_reason": "emergency disk 95%",
                        "tier0_breaker": {"active_throttled_rules": 2, "signals_suppressed_total": 40,
                                          "max_signals_per_rule_per_min": 600},
                    }).encode()
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path == "/metrics":
                    payload = b"nanostore_wal_bytes 42\n"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path == "/stats":
                    payload = b'{"wal_bytes":42,"vrl_error_events":3}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args):
                return

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            env = {**os.environ, "NANO_INTERNAL_CONTROL_TOKEN": "ctrlTestTokenValue99"}
            p503 = subprocess.run(
                ["sh", "-c", support.NANOSTORE_CURL_SH, "sh", str(port), "/readyz", "none"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(p503.returncode, 0, p503.stderr)
            body, code = support._strip_http_status(p503.stdout)
            self.assertEqual(code, 503)
            obj = support._parse_json_obj(p503.stdout)
            self.assertIsNotNone(obj)
            self.assertTrue(obj["disk_emergency_paused"])
            self.assertTrue(obj["disk_backpressured"])
            self.assertTrue(obj["wal_cap_exceeded"])
            self.assertEqual(obj["pause_reason"], "emergency disk 95%")
            self.assertEqual(obj["tier0_breaker"]["active_throttled_rules"], 2)

            pbearer = subprocess.run(
                ["sh", "-c", support.NANOSTORE_CURL_SH, "sh", str(port), "/metrics", "bearer"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(pbearer.returncode, 0, pbearer.stderr)
            self.assertEqual(received_headers["/metrics"].get("Authorization"), "Bearer ctrlTestTokenValue99")

            pinternal = subprocess.run(
                ["sh", "-c", support.NANOSTORE_CURL_SH, "sh", str(port), "/stats", "internal"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(pinternal.returncode, 0, pinternal.stderr)
            self.assertEqual(received_headers["/stats"].get("X-Nano-Internal-Token"), "ctrlTestTokenValue99")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ingest_json_section_strips_http_status_prefix_and_trailer(self):
        """P0-B1: _ingest_json_section parses HTTP 503 prefixed and __HTTP_STATUS__ suffixed JSON."""
        degraded = json.dumps({
            "status": "degraded", "ready": False,
            "disk_backpressured": True, "disk_emergency_paused": True,
            "wal_cap_exceeded": True, "pause_reason": "disk usage 95%",
            "tier0_breaker": {"active_throttled_rules": 1, "signals_suppressed_total": 12,
                              "max_signals_per_rule_per_min": 600},
        })
        b_pref = _bundle_from_files({
            "hosts/h1/nanostore.txt": f"## ingest-readyz (nano-ocsf-poc)\nHTTP 503: {degraded}\n",
        })
        rep_pref = support.analyze_bundle(b_pref)
        ids_pref = {f["id"] for f in rep_pref["findings"]}
        for expected in (
            "nanostore.disk_backpressured", "nanostore.disk_emergency_paused",
            "nanostore.wal_cap_exceeded", "nanostore.tier0_breaker_active",
            "nanostore.ingest_not_ready",
        ):
            self.assertIn(expected, ids_pref, ids_pref)
        em_finding = next(f for f in rep_pref["findings"] if f["id"] == "nanostore.disk_emergency_paused")
        self.assertIn("disk usage 95%", em_finding["detail"])

        b_trail = _bundle_from_files({
            "hosts/h1/nanostore.txt": f"## ingest-health (nano-ocsf-poc)\n{degraded}\n__HTTP_STATUS__:503\n",
        })
        rep_trail = support.analyze_bundle(b_trail)
        ids_trail = {f["id"] for f in rep_trail["findings"]}
        self.assertIn("nanostore.disk_emergency_paused", ids_trail)
        self.assertIn("nanostore.ingest_not_ready", ids_trail)
        probe_row = next(p for p in b_trail.probes if p["name"] == "nanostore:ingest-health (nano-ocsf-poc)")
        self.assertEqual(probe_row["ok"], 0)
        self.assertEqual(probe_row["value"]["http_status"], 503)

    def test_pg_segments_query_and_analyzer_both_column_schemas(self):
        """P0-B2: NANOSTORE_PG_PROBE_QUERIES uses compaction_level and bytes; analyzer accepts both."""
        sql = dict(support.NANOSTORE_PG_PROBE_QUERIES)["nanostore-pg-segments"]
        self.assertIn("compaction_level", sql)
        self.assertIn("sum(bytes)", sql)
        self.assertNotIn("size_bytes", sql)
        self.assertNotIn("GROUP BY level", sql)

        # New schema: compaction_level + bytes
        b_new = _bundle_from_files({
            "hosts/h1/nanostore.txt": '## health\n{"status":"ok","ready":true,"parsers_loaded":69}\n',
            "probes/probes.json": json.dumps({
                "host": "h1", "storage_engine": "nanostore", "probes": {
                    "nanostore-pg-segments": {"ok": True, "rows": [
                        {"compaction_level": 0, "segment_count": 650, "total_rows": 3000000, "bytes": 2147483648},
                    ]},
                },
            }),
        })
        rep_new = support.analyze_bundle(b_new)
        f_new = next((f for f in rep_new["findings"] if f["id"] == "nanostore.l0_segment_backlog"), None)
        self.assertIsNotNone(f_new, rep_new["findings"])
        self.assertIn("bytes=2147483648", f_new["detail"])

        # Legacy schema: level + size_bytes
        b_old = _bundle_from_files({
            "hosts/h1/nanostore.txt": '## health\n{"status":"ok","ready":true,"parsers_loaded":69}\n',
            "probes/probes.json": json.dumps({
                "host": "h1", "storage_engine": "nanostore", "probes": {
                    "nanostore-pg-segments": {"ok": True, "rows": [
                        {"level": 0, "segment_count": 700, "total_rows": 3100000, "size_bytes": 1073741824},
                    ]},
                },
            }),
        })
        rep_old = support.analyze_bundle(b_old)
        f_old = next((f for f in rep_old["findings"] if f["id"] == "nanostore.l0_segment_backlog"), None)
        self.assertIsNotNone(f_old, rep_old["findings"])
        self.assertIn("bytes=1073741824", f_old["detail"])

    def test_multiline_compactor_and_agentlane_embedded_json_and_subsections(self):
        """P1-B1(1): parse embedded health={...}, ready=ok({...}) and pure-JSON compactor/agentlane subsections."""
        b_multi = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                "## compactor\n"
                "container=nano-ocsf-compactor\n"
                'health=ok({"manifest_ok":false,"compaction_errors":5,"object_store_ok":false})\n'
                'ready=HTTP 503: {"ready":false}\n\n'
                "## agent-lane\n"
                "container=nanosiem-agentlane\n"
                'health={"status":"ok","reconciled":false,"allowlist_required":true,"internal_cidrs_error":"bad cidr"}\n'
                'ready=ok({"ready":true})\n'
            ),
        })
        rep_multi = support.analyze_bundle(b_multi)
        ids_multi = {f["id"] for f in rep_multi["findings"]}
        for expected in (
            "nanostore.manifest_unhealthy", "nanostore.compactor_unhealthy",
            "agentlane.internal_cidrs_error", "agentlane.allowlist_required",
            "agentlane.not_reconciled",
        ):
            self.assertIn(expected, ids_multi, ids_multi)
        self.assertNotIn("nanostore.ingest_not_ready", ids_multi)

        b_sub = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                '## compactor-health (nano-ocsf-compactor)\n'
                '{"manifest_ok":false,"compaction_errors":2,"object_store_ok":false}\n\n'
                '## agentlane-health (nanosiem-agentlane)\n'
                '{"status":"ok","reconciled":false,"allowlist_required":true,"internal_cidrs_error":"invalid range"}\n\n'
                '## agentlane-ready (nanosiem-agentlane)\n'
                'HTTP 503: {"ready":false,"reconciled":false,"allowlist_required":true}\n'
            ),
        })
        rep_sub = support.analyze_bundle(b_sub)
        ids_sub = {f["id"] for f in rep_sub["findings"]}
        for expected in (
            "nanostore.manifest_unhealthy", "nanostore.compactor_unhealthy",
            "agentlane.internal_cidrs_error", "agentlane.allowlist_required",
            "agentlane.not_reconciled", "nanostore.search_not_ready",
        ):
            self.assertIn(expected, ids_sub, ids_sub)
        self.assertNotIn("nanostore.ingest_not_ready", ids_sub)

    def test_stub_clickhouse_vector_and_annotated_storage_engine_without_manifest(self):
        """P1-B1(2): stub clickhouse.txt/vector.txt and 'nanostore (nano/spool)' without MANIFEST.json."""
        b = _bundle_from_files({
            "hosts/h1/host.txt": "## host\nhostname: h1\nstorage_engine: nanostore (nano/spool)\n",
            "hosts/h1/clickhouse.txt": "skipped (nano/spool engine)\n",
            "hosts/h1/vector.txt": "## vector\nskipped (nano/spool engine)\n",
            "hosts/h1/nanostore.txt": '## ingest-health (nano-ocsf-poc)\n{"status":"ok","ready":true,"parsers_loaded":69}\n',
        })
        self.assertEqual(b.engine_info["engine"], "nanostore")
        self.assertEqual(b.engine_info["label"], "nano/spool")
        self.assertFalse(any("clickhouse" in e or "vector" in e for e in b.engine_info["evidence"]),
                         b.engine_info["evidence"])
        rep = support.analyze_bundle(b)
        self.assertEqual(rep["engine"], "nanostore")
        self.assertEqual(rep["status"], "healthy")
        self.assertEqual(rep["findings"], [])

        # Also works with ONLY host.txt + stub clickhouse/vector (no nanostore.txt or MANIFEST.json)
        b_only_host = _bundle_from_files({
            "hosts/h1/host.txt": "## host\nhostname: h1\nstorage_engine: nanostore (nano/spool)\n",
            "hosts/h1/clickhouse.txt": "skipped (nano/spool engine)\n",
            "hosts/h1/vector.txt": "skipped (nano/spool engine)\n",
        })
        self.assertEqual(b_only_host.engine_info["engine"], "nanostore")

    def test_not_reachable_and_unavailable_section_suffixes_emit_not_ready(self):
        """P1-B1(3): (FAILED), (not reachable), and (unavailable) mark ok=0 and emit ingest/search not_ready."""
        b = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                "## ingest-readyz (nano-ocsf-poc) (not reachable)\nconnection refused\n\n"
                "## search-ready (nanosiem-search) (unavailable)\ncontainer not running\n"
            ),
        })
        by_name = {p["name"]: p for p in b.probes}
        self.assertEqual(by_name["nanostore:ingest-readyz (nano-ocsf-poc)"]["ok"], 0)
        self.assertEqual(by_name["nanostore:search-ready (nanosiem-search)"]["ok"], 0)
        rep = support.analyze_bundle(b)
        ids = {f["id"] for f in rep["findings"]}
        self.assertIn("nanostore.ingest_not_ready", ids)
        self.assertIn("nanostore.search_not_ready", ids)

    def test_api_jobs_and_compactor_health_never_trigger_ingest_not_ready(self):
        """P1-B1(4): api-health, jobs-health, and compactor must NOT emit nanostore.ingest_not_ready."""
        b = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                '## ingest-health (nano-ocsf-poc)\n{"status":"ok","ready":true,"parsers_loaded":69}\n\n'
                '## api-health (nanosiem-api)\n{"status":"degraded","ready":false}\n\n'
                '## jobs-health (nanosiem-jobs) (not reachable)\nconnection refused\n\n'
                '## compactor-health (nano-ocsf-compactor)\n{"status":"degraded","ready":false,"healthy":false}\n'
            ),
        })
        rep = support.analyze_bundle(b)
        ids = {f["id"] for f in rep["findings"]}
        self.assertNotIn("nanostore.ingest_not_ready", ids, ids)
        self.assertIn("nanostore.compactor_unhealthy", ids, ids)

    def test_real_stats_counters_trigger_diagnostics_and_zeros_do_not(self):
        """P1-B1(6): real nano-ocsf-poc /stats counters emit findings when > 0 and stay silent at 0."""
        b_bad = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                "## ingest-stats (nano-ocsf-poc)\n"
                + json.dumps({
                    "vrl_error_events": 14,
                    "vrl_breaker_trips": 2,
                    "unknown_quarantined_events": 99,
                    "oversize_rejected_events": 7,
                    "pipeline_dropped_events": 31,
                    "parsers_loaded": 0,
                })
                + "\n"
            ),
        })
        rep_bad = support.analyze_bundle(b_bad)
        ids_bad = {f["id"] for f in rep_bad["findings"]}
        for expected in (
            "nanostore.vrl_errors",
            "nanostore.vrl_breaker_trips",
            "nanostore.unknown_quarantined",
            "nanostore.oversize_rejected",
            "nanostore.pipeline_dropped",
            "nanostore.no_parsers_loaded",
        ):
            self.assertIn(expected, ids_bad, ids_bad)

        b_ok = _bundle_from_files({
            "hosts/h1/nanostore.txt": (
                "## ingest-stats (nano-ocsf-poc)\n"
                + json.dumps({
                    "vrl_error_events": 0,
                    "vrl_breaker_trips": 0,
                    "unknown_quarantined_events": 0,
                    "oversize_rejected_events": 0,
                    "pipeline_dropped_events": 0,
                    "parsers_loaded": 69,
                })
                + "\n"
            ),
        })
        rep_ok = support.analyze_bundle(b_ok)
        self.assertEqual(rep_ok["status"], "healthy")
        self.assertEqual(rep_ok["findings"], [])

    def test_nanostore_health_recipe_includes_ingest_readyz_and_search_ready(self):
        """P1-B1(5): queries.sql nanostore-health matches ingest-readyz (...) and search-ready (...)."""
        qpath = os.path.join(ROOT, "skills", "nano-support-investigate", "references", "queries.sql")
        with open(qpath, encoding="utf-8") as fh:
            recipes = support.parse_recipes(fh.read())
        sql = recipes["nanostore-health"]["sql"]
        self.assertIn("nanostore:ingest%readyz%", sql)
        self.assertIn("nanostore:search%ready%", sql)

    def test_healthy_nanostore_witness_startup_info_is_not_critical(self):
        """Startup INFO mentioning NANO_LICENSE_WITNESS_DIR must not fire license.clock_or_witness."""
        b_ok = _bundle_from_files({
            "hosts/h1/nanostore.txt": "## ingest-stats\n{}\n",
            "hosts/h1/logs/nanosiem-api.log": (
                "2026-12-13T15:14:20Z INFO nanosiem_enterprise::license: "
                'StatefulLicenseAuthority using nanostore dual-anchor monotonic clock witness '
                '(zero ClickHouse) witness_dir=/var/lib/nanosiem-license-witness '
                'witness_dir_source="NANO_LICENSE_WITNESS_DIR" clickhouse_handoff_configured=false\n'
            ),
        })
        rep_ok = support.analyze_bundle(b_ok)
        self.assertEqual(rep_ok["status"], "healthy", rep_ok["findings"])
        self.assertEqual(rep_ok["findings"], [])

        b_err = _bundle_from_files({
            "hosts/h1/nanostore.txt": "## ingest-stats\n{}\n",
            "hosts/h1/logs/nanosiem-api.log": (
                "2026-12-13T15:14:20Z ERROR nanosiem_enterprise::license: "
                "The nano license clock or state moved backwards (license_witness mismatch)\n"
            ),
        })
        rep_err = support.analyze_bundle(b_err)
        self.assertEqual(rep_err["status"], "critical")
        self.assertIn("license.clock_or_witness", {f["id"] for f in rep_err["findings"]})


if __name__ == "__main__":
    unittest.main()

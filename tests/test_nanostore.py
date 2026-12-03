#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""nano/spool engine detection, bundle parsing, zero false positives, live probing and diagnostics."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap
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
        self.assertIn("nanostore.wal_high_usage", ids)
        self.assertIn("containers.unhealthy.nano-ocsf-compactor", ids)
        self.assertIn("containers.unhealthy.rustfs", ids)
        self.assertFalse(any(f["component"] in ("clickhouse", "vector", "keeper") for f in report["findings"]))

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
                print("level\tsegment_count\ttotal_rows\ttotal_bytes\n0\t12\t50000\t1048576\n(1 row)")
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


if __name__ == "__main__":
    unittest.main()

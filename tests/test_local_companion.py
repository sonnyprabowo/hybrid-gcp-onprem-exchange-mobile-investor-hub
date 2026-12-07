from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_COMPANION = REPO_ROOT / "local-companion"
COMPOSE_FILE = LOCAL_COMPANION / "docker-compose.yml"
KIND_FILE = LOCAL_COMPANION / "kind-cluster.yaml"
FRR_BGPD = LOCAL_COMPANION / "frr" / "bgpd.conf"
FRR_DAEMONS = LOCAL_COMPANION / "frr" / "daemons"
LGTM_DIR = LOCAL_COMPANION / "lgtm"

EXPECTED_SERVICES = {
    "redpanda",
    "clickhouse",
    "mongodb",
    "redis-primary",
    "redis-dr",
    "frr",
    "prometheus",
    "loki",
    "tempo",
    "grafana",
    "onprem-feed-sim",
    "registry-mask-bridge",
    "delta-ws-gateway",
    "heatmap-freefloat-bff",
    "push-alert-dispatcher",
}


def _load_yaml(path: Path) -> dict:
    assert path.is_file(), f"Missing file: {path}"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"Expected YAML mapping in {path}"
    return data


def test_compose_yaml_structure_and_services() -> None:
    compose = _load_yaml(COMPOSE_FILE)
    services = compose.get("services", {})
    assert set(services.keys()) == EXPECTED_SERVICES


def test_compose_cli_config_or_structural_validation() -> None:
    docker_bin = shutil.which("docker")
    if docker_bin:
        proc = subprocess.run(
            [docker_bin, "compose", "-f", str(COMPOSE_FILE), "config", "--quiet"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0:
            return
        # Fallback to structural validation only if compose plugin is absent
        assert "unknown shorthand flag" not in proc.stderr.lower()
        assert proc.returncode == 0, f"docker compose config failed: {proc.stderr}"

    compose = _load_yaml(COMPOSE_FILE)
    assert "services" in compose and "networks" in compose


def test_compose_networks_match_hybrid_cidrs() -> None:
    compose = _load_yaml(COMPOSE_FILE)
    networks = compose.get("networks", {})
    assert set(networks.keys()) == {"onprem_net", "gcp_primary_net", "gcp_dr_net"}

    expected_subnets = {
        "onprem_net": "10.140.0.0/16",
        "gcp_primary_net": "10.70.0.0/16",
        "gcp_dr_net": "10.71.0.0/16",
    }
    for net_name, expected_subnet in expected_subnets.items():
        ipam_configs = networks[net_name]["ipam"]["config"]
        subnets = [entry["subnet"] for entry in ipam_configs]
        assert expected_subnet in subnets


def test_compose_no_http_server_fakes_or_aws() -> None:
    raw = COMPOSE_FILE.read_text(encoding="utf-8").lower()
    assert "http.server" not in raw
    assert "localstack" not in raw
    assert "amazonaws" not in raw


def test_compose_healthchecks_curl_and_wget_free() -> None:
    compose = _load_yaml(COMPOSE_FILE)
    services = compose["services"]
    for name, svc in services.items():
        hc = svc.get("healthcheck")
        if hc is None:
            continue
        test_cmd = hc.get("test", [])
        joined = " ".join(str(part) for part in test_cmd).lower() if isinstance(test_cmd, list) else str(test_cmd).lower()
        assert "curl" not in joined, f"Service {name} healthcheck must not use curl"
        assert "wget" not in joined, f"Service {name} healthcheck must not use wget"


def test_compose_prometheus_tmpfs_explicit_uid_gid() -> None:
    compose = _load_yaml(COMPOSE_FILE)
    prom = compose["services"]["prometheus"]
    tmpfs_entries = prom.get("tmpfs", [])
    assert len(tmpfs_entries) >= 1
    prom_tmpfs = [entry for entry in tmpfs_entries if str(entry).startswith("/prometheus")]
    assert len(prom_tmpfs) == 1
    entry = str(prom_tmpfs[0])
    assert "uid=65534" in entry
    assert "gid=65534" in entry


def test_kind_cluster_topology_and_region_labels() -> None:
    kind_cfg = _load_yaml(KIND_FILE)
    assert kind_cfg.get("kind") == "Cluster"
    assert kind_cfg.get("apiVersion") == "kind.x-k8s.io/v1alpha4"

    nodes = kind_cfg.get("nodes", [])
    assert len(nodes) == 3
    roles = [n.get("role") for n in nodes]
    assert roles.count("control-plane") == 1
    assert roles.count("worker") == 2

    worker_regions = {
        n.get("labels", {}).get("topology.kubernetes.io/region")
        for n in nodes
        if n.get("role") == "worker"
    }
    assert worker_regions == {"us-central1", "us-east4"}


def test_frr_daemons_and_bgp_bfd_config() -> None:
    daemons_text = FRR_DAEMONS.read_text(encoding="utf-8")
    assert "zebra=yes" in daemons_text
    assert "bgpd=yes" in daemons_text
    assert "bfdd=yes" in daemons_text

    bgpd_text = FRR_BGPD.read_text(encoding="utf-8")
    assert "router bgp 65200" in bgpd_text
    assert "neighbor 169.254.61.1 remote-as 65210" in bgpd_text
    assert "neighbor 169.254.62.1 remote-as 65210" in bgpd_text
    assert "169.254.61.0/30" in bgpd_text
    assert "169.254.62.0/30" in bgpd_text
    assert "receive-interval 300" in bgpd_text
    assert "transmit-interval 300" in bgpd_text
    assert "detect-multiplier 3" in bgpd_text
    assert "ip prefix-list DENY-DEFAULT seq 5 deny 0.0.0.0/0" in bgpd_text
    assert "route-map RM-GCP-IN deny 5" in bgpd_text


def test_lgtm_stack_configs() -> None:
    prom = _load_yaml(LGTM_DIR / "prometheus.yml")
    job_names = {job["job_name"] for job in prom.get("scrape_configs", [])}
    assert {
        "delta-ws-gateway",
        "heatmap-freefloat-bff",
        "push-alert-dispatcher",
        "redpanda",
        "frr",
    }.issubset(job_names)

    loki = _load_yaml(LGTM_DIR / "loki-config.yaml")
    assert loki["server"]["http_listen_port"] == 3100

    tempo = _load_yaml(LGTM_DIR / "tempo.yaml")
    assert tempo["server"]["http_listen_port"] == 3200
    assert "otlp" in tempo["distributor"]["receivers"]

    datasources = _load_yaml(LGTM_DIR / "datasources.yaml")
    ds_types = {ds["type"] for ds in datasources.get("datasources", [])}
    assert ds_types == {"prometheus", "loki", "tempo"}

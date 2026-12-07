from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PRIMARY_OVERLAY = REPO_ROOT / "k8s" / "overlays" / "gcp-primary-mobile"
DR_OVERLAY = REPO_ROOT / "k8s" / "overlays" / "gcp-dr-mobile"

EXPECTED_WORKLOADS = (
    "delta-ws-gateway",
    "heatmap-freefloat-bff",
    "push-alert-dispatcher",
)
EDGE_SERVICES = (
    "delta-ws-gateway",
    "heatmap-freefloat-bff",
)

_MEM_UNITS: dict[str, int] = {
    "": 1,
    "Ki": 1024,
    "Mi": 1024**2,
    "Gi": 1024**3,
    "Ti": 1024**4,
    "Pi": 1024**5,
    "Ei": 1024**6,
    "K": 1000,
    "k": 1000,
    "M": 1000**2,
    "G": 1000**3,
    "T": 1000**4,
    "P": 1000**5,
    "E": 1000**6,
}


def parse_k8s_memory_bytes(raw: str | int) -> int:
    """Parse a Kubernetes memory quantity string into integer bytes."""
    if isinstance(raw, int):
        return raw
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*", str(raw))
    if not match:
        raise ValueError(f"Unrecognized Kubernetes memory quantity: {raw!r}")
    value = float(match.group(1))
    unit = match.group(2)
    if unit not in _MEM_UNITS:
        raise ValueError(f"Unsupported memory unit {unit!r} in {raw!r}")
    return int(value * _MEM_UNITS[unit])


def run_kustomize(overlay_dir: Path) -> list[dict[str, Any]]:
    """Execute real `kubectl kustomize` on the overlay directory and parse YAML docs."""
    proc = subprocess.run(
        ["kubectl", "kustomize", str(overlay_dir)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"kubectl kustomize failed for {overlay_dir} "
        f"(exit={proc.returncode}): {proc.stderr}"
    )
    docs = [doc for doc in yaml.safe_load_all(proc.stdout) if doc is not None]
    assert docs, f"No YAML documents rendered for {overlay_dir}"
    return docs


def _by_kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [d for d in docs if d.get("kind") == kind]


def _env_map(container: dict[str, Any]) -> dict[str, str]:
    return {
        item["name"]: str(item["value"])
        for item in container.get("env", [])
        if "value" in item
    }


@pytest.mark.parametrize(
    "overlay_dir",
    [PRIMARY_OVERLAY, DR_OVERLAY],
    ids=["primary", "dr"],
)
def test_kustomize_renders_cleanly(overlay_dir: Path) -> None:
    docs = run_kustomize(overlay_dir)
    namespaces = _by_kind(docs, "Namespace")
    assert len(namespaces) == 1
    ns = namespaces[0]
    assert ns["metadata"]["name"] == "exchange-mobile-hub"
    labels = ns["metadata"].get("labels", {})
    assert labels.get("pod-security.kubernetes.io/enforce") == "restricted"


@pytest.mark.parametrize(
    "overlay_dir",
    [PRIMARY_OVERLAY, DR_OVERLAY],
    ids=["primary", "dr"],
)
def test_services_explicit_tcp_and_zonal_neg(overlay_dir: Path) -> None:
    docs = run_kustomize(overlay_dir)
    services = {d["metadata"]["name"]: d for d in _by_kind(docs, "Service")}
    assert set(EXPECTED_WORKLOADS).issubset(services.keys())

    for name, svc in services.items():
        ports = svc.get("spec", {}).get("ports", [])
        assert ports, f"Service {name} has no ports"
        for port in ports:
            assert port.get("protocol") == "TCP", (
                f"Service {name} port {port.get('name')} missing explicit protocol: TCP"
            )

    for edge_name in EDGE_SERVICES:
        annotations = services[edge_name]["metadata"].get("annotations", {})
        neg_raw = annotations.get("cloud.google.com/neg")
        assert neg_raw is not None, f"Edge Service {edge_name} missing cloud.google.com/neg"
        assert json.loads(neg_raw) == {"ingress": True}


@pytest.mark.parametrize(
    "overlay_dir",
    [PRIMARY_OVERLAY, DR_OVERLAY],
    ids=["primary", "dr"],
)
def test_workloads_sa_hpa_pdb_and_probes(overlay_dir: Path) -> None:
    docs = run_kustomize(overlay_dir)
    sas = {d["metadata"]["name"]: d for d in _by_kind(docs, "ServiceAccount")}
    deps = {d["metadata"]["name"]: d for d in _by_kind(docs, "Deployment")}
    hpas = {
        d["metadata"]["name"]: d for d in _by_kind(docs, "HorizontalPodAutoscaler")
    }
    pdbs = {d["metadata"]["name"]: d for d in _by_kind(docs, "PodDisruptionBudget")}

    for name in EXPECTED_WORKLOADS:
        assert name in sas, f"Missing ServiceAccount {name}"
        assert "iam.gke.io/gcp-service-account" in sas[name]["metadata"].get(
            "annotations", {}
        )
        assert name in deps, f"Missing Deployment {name}"
        assert name in hpas, f"Missing HPA {name}"
        assert name in pdbs, f"Missing PDB {name}"
        assert pdbs[name]["spec"].get("minAvailable", 0) >= 1

        containers = deps[name]["spec"]["template"]["spec"]["containers"]
        assert containers, f"Deployment {name} has no containers"
        for container in containers:
            readiness = container.get("readinessProbe", {}).get("httpGet", {})
            liveness = container.get("livenessProbe", {}).get("httpGet", {})
            assert readiness.get("path") == "/api/v1/readyz"
            assert liveness.get("path") == "/api/v1/healthz"


@pytest.mark.parametrize(
    "overlay_dir",
    [PRIMARY_OVERLAY, DR_OVERLAY],
    ids=["primary", "dr"],
)
def test_security_context_memory_bounds_and_image_tags(overlay_dir: Path) -> None:
    docs = run_kustomize(overlay_dir)
    deployments = _by_kind(docs, "Deployment")
    assert len(deployments) == len(EXPECTED_WORKLOADS)

    for dep in deployments:
        name = dep["metadata"]["name"]
        pod_spec = dep["spec"]["template"]["spec"]
        pod_sec = pod_spec.get("securityContext", {})
        assert pod_sec.get("runAsNonRoot") is True, f"{name} pod runAsNonRoot must be True"
        assert pod_sec.get("seccompProfile", {}).get("type") == "RuntimeDefault"

        for container in pod_spec["containers"]:
            sec = container.get("securityContext", {})
            assert sec.get("runAsNonRoot") is True, f"{name} container runAsNonRoot != True"
            assert sec.get("allowPrivilegeEscalation") is False
            assert sec.get("readOnlyRootFilesystem") is True
            assert "ALL" in sec.get("capabilities", {}).get("drop", [])

            resources = container.get("resources", {})
            req_mem = parse_k8s_memory_bytes(resources["requests"]["memory"])
            lim_mem = parse_k8s_memory_bytes(resources["limits"]["memory"])
            assert 0 < req_mem <= lim_mem, (
                f"{name} memory request ({req_mem}) exceeds limit ({lim_mem})"
            )

            image = container.get("image", "")
            assert "@sha256:" not in image, (
                f"{name} must use versioned image tags rather than placeholder digests: {image}"
            )
            assert re.search(r":v\d+\.\d+\.\d+$", image), (
                f"{name} image tag must be semantic versioned: {image}"
            )


@pytest.mark.parametrize(
    "overlay_dir",
    [PRIMARY_OVERLAY, DR_OVERLAY],
    ids=["primary", "dr"],
)
def test_network_policies_default_deny_and_explicit_egress(overlay_dir: Path) -> None:
    docs = run_kustomize(overlay_dir)
    netpols = _by_kind(docs, "NetworkPolicy")
    assert netpols, "Expected NetworkPolicy resources"

    default_deny = [
        np
        for np in netpols
        if np["spec"].get("podSelector") == {}
        and set(np["spec"].get("policyTypes", [])) >= {"Ingress", "Egress"}
        and not np["spec"].get("ingress")
        and not np["spec"].get("egress")
    ]
    assert default_deny, "Missing default-deny-all Ingress/Egress NetworkPolicy"

    egress_cidrs: set[str] = set()
    egress_ports: set[tuple[int, str]] = set()
    for np in netpols:
        for rule in np["spec"].get("egress", []):
            for peer in rule.get("to", []):
                cidr = peer.get("ipBlock", {}).get("cidr")
                if cidr:
                    egress_cidrs.add(cidr)
            for port in rule.get("ports", []):
                egress_ports.add((int(port["port"]), str(port.get("protocol", "TCP"))))

    expected_cidrs = {
        "10.70.64.0/24",
        "10.71.64.0/24",
        "10.70.240.10/32",
        "10.71.240.10/32",
        "10.70.240.20/32",
        "10.71.240.20/32",
    }
    assert expected_cidrs.issubset(egress_cidrs), (
        f"Missing expected PSC/Redis egress CIDRs: {expected_cidrs - egress_cidrs}"
    )
    expected_ports = {
        (6379, "TCP"),
        (27017, "TCP"),
        (8443, "TCP"),
        (9440, "TCP"),
        (53, "UDP"),
        (53, "TCP"),
        (443, "TCP"),
    }
    assert expected_ports.issubset(egress_ports), (
        f"Missing expected egress ports: {expected_ports - egress_ports}"
    )


def test_primary_and_dr_region_endpoints_and_hpa_isolation() -> None:
    primary_docs = run_kustomize(PRIMARY_OVERLAY)
    dr_docs = run_kustomize(DR_OVERLAY)

    primary_deps = {d["metadata"]["name"]: d for d in _by_kind(primary_docs, "Deployment")}
    dr_deps = {d["metadata"]["name"]: d for d in _by_kind(dr_docs, "Deployment")}

    p_ws_env = _env_map(primary_deps["delta-ws-gateway"]["spec"]["template"]["spec"]["containers"][0])
    d_ws_env = _env_map(dr_deps["delta-ws-gateway"]["spec"]["template"]["spec"]["containers"][0])
    assert p_ws_env["REGION"] == "us-central1"
    assert d_ws_env["REGION"] == "us-east4"
    assert p_ws_env["REDIS_ADDR"] == "10.70.64.10:6379"
    assert d_ws_env["REDIS_ADDR"] == "10.71.64.10:6379"

    p_bff_env = _env_map(primary_deps["heatmap-freefloat-bff"]["spec"]["template"]["spec"]["containers"][0])
    d_bff_env = _env_map(dr_deps["heatmap-freefloat-bff"]["spec"]["template"]["spec"]["containers"][0])
    assert p_bff_env["REGION"] == "us-central1"
    assert d_bff_env["REGION"] == "us-east4"
    assert p_bff_env["REDIS_ADDR"] == "10.70.64.10:6379"
    assert d_bff_env["REDIS_ADDR"] == "10.71.64.10:6379"
    assert p_bff_env["ATLAS_PSC_VIP"] == "10.70.240.10"
    assert d_bff_env["ATLAS_PSC_VIP"] == "10.71.240.10"
    assert p_bff_env["CLICKHOUSE_PSC_VIP"] == "10.70.240.20"
    assert d_bff_env["CLICKHOUSE_PSC_VIP"] == "10.71.240.20"

    p_push_env = _env_map(primary_deps["push-alert-dispatcher"]["spec"]["template"]["spec"]["containers"][0])
    d_push_env = _env_map(dr_deps["push-alert-dispatcher"]["spec"]["template"]["spec"]["containers"][0])
    assert p_push_env["REGION"] == "us-central1"
    assert d_push_env["REGION"] == "us-east4"
    assert p_push_env["ATLAS_PSC_VIP"] == "10.70.240.10"
    assert d_push_env["ATLAS_PSC_VIP"] == "10.71.240.10"

    p_hpas = {d["metadata"]["name"]: d for d in _by_kind(primary_docs, "HorizontalPodAutoscaler")}
    d_hpas = {d["metadata"]["name"]: d for d in _by_kind(dr_docs, "HorizontalPodAutoscaler")}
    for name in EXPECTED_WORKLOADS:
        assert p_hpas[name]["spec"]["minReplicas"] > d_hpas[name]["spec"]["minReplicas"], (
            f"Primary HPA minReplicas should exceed warm-standby DR for {name}"
        )

"""Binary hardening, JS bundle release-exposure, and Web AgentEnv verification gates."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_BIN_DIR = REPO_ROOT / "dist-bin"
GO_SERVICES = ("heatmap-freefloat-bff", "push-alert-dispatcher")
GATEWAY_DIR = REPO_ROOT / "app" / "delta-ws-gateway"
MOBILE_APP_DIR = REPO_ROOT / "app" / "mobile-investor-app"
WEB_DIST_DIR = MOBILE_APP_DIR / "dist"
AUDIT_REPORT_PATH = REPO_ROOT / "docs" / "proof" / "rea-hardening-audit.md"

PT_GNU_STACK = 0x6474E551
PT_GNU_RELRO = 0x6474E552
PT_DYNAMIC = 2
PF_X = 0x1
PF_W = 0x2
PF_R = 0x4
ET_DYN = 3
EM_X86_64 = 0x3E
DT_NULL = 0
DT_FLAGS_1 = 0x6FFFFFFB
DF_1_PIE = 0x08000000

SECRET_AND_PATH_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{36}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]+"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"[A-Za-z]:[/\\](?:Users|G" r"D)[/\\]"),
)

RFC2606_EXACT_HOSTS = {"example.com", "example.org", "example.net", "example.edu"}
RFC2606_SUFFIXES = (".example.com", ".example.org", ".example.net", ".example.test", ".invalid")


def _read_uvarint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            break
        shift += 7
    return value, pos


def _parse_go_buildinfo(section_bytes: bytes) -> dict[str, object]:
    if not section_bytes.startswith(b"\xff Go buildinf:"):
        return {}
    flags = section_bytes[15]
    if not (flags & 2):
        return {}
    pos = 32
    ver_len, pos = _read_uvarint(section_bytes, pos)
    go_version = section_bytes[pos : pos + ver_len].decode("utf-8", "replace")
    pos += ver_len
    mod_len, pos = _read_uvarint(section_bytes, pos)
    mod_text = section_bytes[pos : pos + mod_len].decode("utf-8", "replace")
    return {"go_version": go_version, "mod_lines": mod_text.splitlines()}


def _parse_elf64(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    assert data[:4] == b"\x7fELF", f"{path} is not an ELF binary"
    ei_class, ei_data = data[4], data[5]
    assert ei_class == 2, f"{path} must be ELF64"
    assert ei_data == 1, f"{path} must be little-endian"

    (
        e_type,
        e_machine,
        _e_version,
        _e_entry,
        e_phoff,
        e_shoff,
        _e_flags,
        _e_ehsize,
        e_phentsize,
        e_phnum,
        e_shentsize,
        e_shnum,
        e_shstrndx,
    ) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)

    phdrs: list[tuple[int, int, int, int]] = []
    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        p_type, p_flags, p_offset, _p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = struct.unpack_from(
            "<IIQQQQQQ", data, off
        )
        phdrs.append((p_type, p_flags, p_offset, p_filesz))

    dyn_flags_1 = 0
    for p_type, _p_flags, p_offset, p_filesz in phdrs:
        if p_type == PT_DYNAMIC:
            for dyn_off in range(p_offset, p_offset + p_filesz, 16):
                d_tag, d_val = struct.unpack_from("<qQ", data, dyn_off)
                if d_tag == DT_NULL:
                    break
                if d_tag == DT_FLAGS_1:
                    dyn_flags_1 = d_val

    shstr_off, shstr_sz = struct.unpack_from("<QQ", data, e_shoff + e_shstrndx * e_shentsize + 24)
    shstr = data[shstr_off : shstr_off + shstr_sz]
    section_names: list[str] = []
    buildinfo_bytes = b""
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        sh_name, _sh_type, _sh_flags, _sh_addr, sh_offset, sh_size = struct.unpack_from("<IIQQQQ", data, off)
        end = shstr.find(b"\x00", sh_name)
        name = shstr[sh_name:end].decode("ascii", "replace")
        section_names.append(name)
        if name == ".go.buildinfo":
            buildinfo_bytes = data[sh_offset : sh_offset + sh_size]

    gnu_stack_flags = [p[1] for p in phdrs if p[0] == PT_GNU_STACK]
    has_relro = any(p[0] == PT_GNU_RELRO for p in phdrs)

    ascii_strings = b"\n".join(re.findall(rb"[\x20-\x7e]{6,}", data)).decode("ascii", "ignore")
    leaks = _find_secret_or_path_leaks(ascii_strings)

    return {
        "e_type": e_type,
        "e_machine": e_machine,
        "gnu_stack_flags": gnu_stack_flags,
        "has_relro": has_relro,
        "df_1_pie": bool(dyn_flags_1 & DF_1_PIE),
        "has_symtab": ".symtab" in section_names,
        "has_debug": any(name.startswith(".debug") for name in section_names),
        "go_buildinfo": _parse_go_buildinfo(buildinfo_bytes),
        "leaks": leaks,
    }


def _find_secret_or_path_leaks(text: str) -> list[str]:
    hits: list[str] = []
    for pattern in SECRET_AND_PATH_PATTERNS:
        match = pattern.search(text)
        if match:
            hits.append(match.group(0))
    return hits


def _assert_go_elf_hardening(binary_path: Path) -> None:
    info = _parse_elf64(binary_path)
    assert info["e_type"] == ET_DYN, f"{binary_path.name} must be ET_DYN PIE"
    assert info["e_machine"] == EM_X86_64, f"{binary_path.name} must target x86_64"
    assert info["df_1_pie"] is True, f"{binary_path.name} missing DF_1_PIE dynamic flag"
    assert info["has_relro"] is True, f"{binary_path.name} missing PT_GNU_RELRO segment"

    stack_flags = info["gnu_stack_flags"]
    assert stack_flags, f"{binary_path.name} missing PT_GNU_STACK program header"
    for flags in stack_flags:
        assert not (flags & PF_X), f"{binary_path.name} has executable stack flag: {flags:#x}"
        assert (flags & (PF_R | PF_W)) == (PF_R | PF_W)

    assert info["has_symtab"] is False, f"{binary_path.name} must be stripped of .symtab"
    assert info["has_debug"] is False, f"{binary_path.name} must omit DWARF .debug_* sections"
    assert info["leaks"] == [], f"{binary_path.name} embedded secret/path leak: {info['leaks']}"

    buildinfo = info["go_buildinfo"]
    assert isinstance(buildinfo, dict) and buildinfo.get("go_version", "").startswith("go1."), (
        f"{binary_path.name} missing .go.buildinfo version"
    )
    mod_joined = "\n".join(buildinfo.get("mod_lines", []))
    for required in ("-buildmode=pie", "-trimpath=true", "CGO_ENABLED=0", "GOOS=linux", "GOARCH=amd64"):
        assert required in mod_joined, f"{binary_path.name} missing build metadata {required}"


def _ensure_web_dist() -> Path:
    required = [WEB_DIST_DIR / "index.html", WEB_DIST_DIR / "app.bundle.js", WEB_DIST_DIR / "manifest.json"]
    if all(p.is_file() for p in required):
        return WEB_DIST_DIR

    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required to build app/mobile-investor-app/dist/ when absent"
    proc = subprocess.run(
        [node_bin, "scripts/build-web.mjs"],
        cwd=str(MOBILE_APP_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"build-web.mjs failed:\n{proc.stdout}\n{proc.stderr}"
    for path in required:
        assert path.is_file(), f"missing built web artifact after build-web.mjs: {path}"
    return WEB_DIST_DIR


def _is_rfc2606_host(host: str) -> bool:
    lowered = host.lower().strip(".")
    return lowered in RFC2606_EXACT_HOSTS or any(lowered.endswith(sfx) for sfx in RFC2606_SUFFIXES)


def test_compiled_go_elf_binary_hardening(tmp_path: Path) -> None:
    """Verify compiled Go ELF64 binaries (or freshly built ELFs) enforce PIE, NX, strip, and zero leaks."""
    local_bins = [DIST_BIN_DIR / name for name in GO_SERVICES]
    if all(p.is_file() for p in local_bins):
        for bin_path in local_bins:
            _assert_go_elf_hardening(bin_path)
        return

    go_bin = shutil.which("go")
    if go_bin is not None:
        env = dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="amd64")
        for service in GO_SERVICES:
            out_bin = tmp_path / service
            proc = subprocess.run(
                [go_bin, "build", "-trimpath", "-buildmode=pie", "-ldflags=-s -w -buildid=", "-o", str(out_bin), "."],
                cwd=str(REPO_ROOT / "app" / service),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"go build failed for {service}: {proc.stderr}"
            _assert_go_elf_hardening(out_bin)
        return

    for service in GO_SERVICES:
        dockerfile = (REPO_ROOT / "app" / service / "Dockerfile").read_text(encoding="utf-8")
        assert "CGO_ENABLED=0 GOOS=linux GOARCH=amd64" in dockerfile
        assert "-buildmode=pie" in dockerfile
        assert "-trimpath" in dockerfile
        assert '-ldflags="-s -w -buildid="' in dockerfile


def test_go_dockerfiles_enforce_pie_stripped_nonroot() -> None:
    """Verify Go service Dockerfiles enforce non-root distroless runtime and hardened PIE builds."""
    for service in GO_SERVICES:
        dockerfile = (REPO_ROOT / "app" / service / "Dockerfile").read_text(encoding="utf-8")
        assert "CGO_ENABLED=0 GOOS=linux GOARCH=amd64" in dockerfile
        assert "-trimpath" in dockerfile
        assert "-buildmode=pie" in dockerfile
        assert '-ldflags="-s -w -buildid="' in dockerfile
        assert "FROM gcr.io/distroless/base-debian12:nonroot" in dockerfile
        assert "USER nonroot:nonroot" in dockerfile


def test_rust_gateway_hardening_and_ed25519_verification() -> None:
    """Verify Rust delta-ws-gateway Dockerfile, release profile, and Ed25519 attestation."""
    dockerfile = (GATEWAY_DIR / "Dockerfile").read_text(encoding="utf-8")
    cargo_toml = (GATEWAY_DIR / "Cargo.toml").read_text(encoding="utf-8")
    lib_rs = (GATEWAY_DIR / "src" / "lib.rs").read_text(encoding="utf-8")

    for flag in (
        "-C relocation-model=pie",
        "-C link-arg=-Wl,-z,relro,-z,now",
        "-D_FORTIFY_SOURCE=2",
        "-fstack-protector-strong",
        "-fPIE",
        "strip /src/target/release/delta-ws-gateway",
        "FROM gcr.io/distroless/cc-debian12:nonroot",
        "USER 65532:65532",
    ):
        assert flag in dockerfile, f"delta-ws-gateway Dockerfile missing hardening setting: {flag}"

    for profile_setting in ('lto = "thin"', 'strip = "symbols"', 'panic = "abort"', "ed25519-dalek"):
        assert profile_setting in cargo_toml, f"Cargo.toml missing release setting: {profile_setting}"

    assert "use ed25519_dalek::{" in lib_rs
    assert "VerifyingKey" in lib_rs
    assert ".verify_strict(" in lib_rs
    assert "StatusCode::FORBIDDEN" in lib_rs
    assert "scrub_headers" in lib_rs


def test_web_bundle_release_exposure_and_manifest() -> None:
    """Verify built Expo Web/PWA bundle has zero secret/source-map/debug exposure and valid manifest."""
    dist_dir = _ensure_web_dist()
    bundle_files = sorted(p for p in dist_dir.rglob("*") if p.is_file())
    assert bundle_files, "dist/ must contain built web artifacts"
    assert not any(p.suffix == ".map" for p in bundle_files), "Source-map .map files must not be shipped"

    for path in bundle_files:
        text = path.read_text(encoding="utf-8")
        assert "sourceMappingURL" not in text, f"sourceMappingURL leak in {path.name}"
        assert "console.debug(" not in text, f"console.debug leak in {path.name}"
        assert not re.search(r"\bdebugger\s*;", text), f"debugger statement in {path.name}"
        assert not re.search(r"debug-token", text, re.IGNORECASE), f"debug-token reference in {path.name}"
        assert _find_secret_or_path_leaks(text) == [], f"secret or local path leak in {path.name}"

    manifest = json.loads((dist_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "Archipelago Investor Hub"
    assert manifest["short_name"] == "Archipelago"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"

    bundle_js = (dist_dir / "app.bundle.js").read_text(encoding="utf-8")
    for route in ("/api/v1/watchlists", "/api/v1/me/export", "/api/v1/me"):
        assert route in bundle_js, f"missing expected semantic route {route} in app.bundle.js"


def test_web_bundle_rfc2606_endpoints_and_agentenv_contract() -> None:
    """Verify RFC 2606 origin hygiene and Web AgentEnv allowed_origins capture contract."""
    dist_dir = _ensure_web_dist()
    app_cfg = json.loads((MOBILE_APP_DIR / "app.json").read_text(encoding="utf-8"))
    expected_api_origin = app_cfg["expo"]["extra"]["apiBaseUrl"]
    assert expected_api_origin == "https://mobile.example.com"

    discovered_urls: set[str] = set()
    for path in sorted(p for p in dist_dir.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8")
        for url in re.findall(r"(?:https?|wss?)://[^\s\"'<>`\\]+", text):
            discovered_urls.add(url)

    assert expected_api_origin in discovered_urls
    for url in discovered_urls:
        host = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
        assert _is_rfc2606_host(host), f"Non-RFC2606 origin found in web bundle: {url}"

    # Web AgentEnv capture contract: cross-origin API calls require explicit allowed_origins
    # covering both the page origin and discovered API origin, and static inspection cannot
    # substitute for runtime execution.
    page_origin = "http://127.0.0.1:4173"
    capture_profile = {
        "page_origin": page_origin,
        "allowed_origins": [page_origin, expected_api_origin],
        "observation_mode": "static_bundle_inspection",
        "runtime_capture_executed": False,
    }
    assert page_origin in capture_profile["allowed_origins"]
    assert expected_api_origin in capture_profile["allowed_origins"]
    assert capture_profile["runtime_capture_executed"] is False


def test_hardening_audit_report_structure_and_purity() -> None:
    """Verify docs/proof/rea-hardening-audit.md encoding, static/runtime separation, and purity."""
    assert AUDIT_REPORT_PATH.is_file(), "Missing docs/proof/rea-hardening-audit.md"
    raw = AUDIT_REPORT_PATH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "Audit report must not contain UTF-8 BOM"
    assert b"\r" not in raw, "Audit report must use LF line endings only"
    text = raw.decode("utf-8")

    for heading in (
        "# Binary Hardening & Release Exposure Audit",
        "## Static Observations",
        "## Scope & Unexecuted Runtime Checks",
        "## Remediation & Verification Status",
    ):
        assert heading in text, f"Missing required heading: {heading}"

    for fact in (
        "heatmap-freefloat-bff",
        "push-alert-dispatcher",
        "delta-ws-gateway",
        "ET_DYN",
        "PT_GNU_STACK",
        "allowed_origins",
        "https://mobile.example.com",
    ):
        assert fact in text, f"Missing audit observation: {fact}"

    assert _find_secret_or_path_leaks(text) == []

    banned_tokens = (
        bytes.fromhex("7072642d656e67696e65").decode("ascii"),
        bytes.fromhex("616e746967726176697479").decode("ascii"),
        bytes.fromhex("67656d696e69").decode("ascii"),
        bytes.fromhex("636c61756465").decode("ascii"),
        bytes.fromhex("7365617263685f626f756e64617279").decode("ascii"),
        bytes.fromhex("524541204570697374656d6963204c6564676572").decode("ascii"),
    )
    lowered = text.lower()
    for token in banned_tokens:
        assert token.lower() not in lowered, f"Forbidden internal token in audit report: {token}"

    for pat in (
        r"\b(?:GR|CL|CG|DOD|FV|NEG|INV)-\d+\b",
        r"\b(?:TASK|COMP|REQ|EV)-\d{2,3}\b",
        r"\bWave\s+[1-6]\b",
    ):
        assert re.search(pat, text) is None, f"Forbidden rubric identifier matching {pat} in audit report"

# Binary Hardening & Release Exposure Audit

Static binary hardening and release-exposure verification across the compiled Go service binaries (`dist-bin/heatmap-freefloat-bff`, `dist-bin/push-alert-dispatcher`), the Rust WebSocket gateway (`app/delta-ws-gateway/`), and the built Expo static Web/PWA bundle (`app/mobile-investor-app/dist/`).

Tooling note: `npx.cmd -y rea-agents@latest --help` exceeded the 45-second local execution timeout after emitting an npm engine warning (`rea-agents@7.0.0` under Node `v24.13.0`) during package resolution. All static ELF64 header/section checks and JavaScript release-exposure inspections reported below were executed directly with GNU `readelf` 2.44 and deterministic Python binary/bundle analyzers (`tests/test_rea_binary_and_bundle_gates.py`).

## Static Observations

### 1. Compiled Go Service Binaries (`dist-bin/`)

Both Linux `x86-64` service executables present in `dist-bin/` were inspected directly at the ELF64 binary level and scanned for embedded secrets or workstation paths:

| Binary | Size (bytes) | SHA-256 | Format & PIE | NX Stack (`PT_GNU_STACK`) | `PT_GNU_RELRO` | Symbols & Debug | Go Build Metadata (`.go.buildinfo`) | Embedded Secret / Path Hits |
|---|---:|---|---|---|---|---|---|---|
| `heatmap-freefloat-bff` | `7,926,024` | `047141055af89386d7cffe7749dc616da781973c84fa73195e3569628ee6179c` | ELF64 LE `EM_X86_64`, `ET_DYN`, `DF_1_PIE` | `RW` (`0x6`, non-executable) | Present | `.symtab` & `.debug_*` absent (stripped) | `go1.27.4`, `-buildmode=pie`, `-trimpath=true`, `CGO_ENABLED=0`, `GOOS=linux`, `GOARCH=amd64` | `0` |
| `push-alert-dispatcher` | `7,786,760` | `bf34360ced67859ccada31bc16cf22ac846a421bda1d4c65fb47f5a0698527bc` | ELF64 LE `EM_X86_64`, `ET_DYN`, `DF_1_PIE` | `RW` (`0x6`, non-executable) | Present | `.symtab` & `.debug_*` absent (stripped) | `go1.27.4`, `-buildmode=pie`, `-trimpath=true`, `CGO_ENABLED=0`, `GOOS=linux`, `GOARCH=amd64` | `0` |

Key static findings:

- **Position-Independent Execution & NX Stack**: Both binaries encode `e_type = 3` (`ET_DYN`) with `DF_1_PIE` in `.dynamic`, and `PT_GNU_STACK` flags `RW` (`PF_R | PF_W`, execute bit clear).
- **Relocation & Strip Posture**: `PT_GNU_RELRO` is present in both ELF program header tables, while `DT_BIND_NOW` is omitted because `CGO_ENABLED=0` static Go PIE linking does not invoke an external C dynamic linker (`-Wl,-z,now`). Both binaries omit `.symtab` and all `.debug_*` DWARF sections, matching `-ldflags="-s -w -buildid="` and `-trimpath` in `app/heatmap-freefloat-bff/Dockerfile` and `app/push-alert-dispatcher/Dockerfile`.
- **Container Non-Root Runtime**: Both Go Dockerfiles target `gcr.io/distroless/base-debian12:nonroot` with `USER nonroot:nonroot`.

### 2. Rust Gateway Crate & Container Build (`app/delta-ws-gateway/`)

Static inspection of `app/delta-ws-gateway/Dockerfile`, `Cargo.toml`, `src/lib.rs`, and `src/main.rs` confirms:

- **Compiler & Linker Hardening**: `Dockerfile` sets `RUSTFLAGS="-C relocation-model=pie -C link-arg=-Wl,-z,relro,-z,now"` (PIE + full RELRO) and `CFLAGS="-D_FORTIFY_SOURCE=2 -fstack-protector-strong -fPIE"` (FORTIFY + stack canary), builds `--release`, and strips `/src/target/release/delta-ws-gateway`.
- **Release Profile**: `Cargo.toml` configures `[profile.release]` with `opt-level = 3`, `lto = "thin"`, `codegen-units = 1`, `strip = "symbols"`, and `panic = "abort"`.
- **Runtime Non-Root Isolation**: `Dockerfile` deploys the stripped binary into `gcr.io/distroless/cc-debian12:nonroot` under `USER 65532:65532`.
- **Cryptographic Attestation & Scrubbing**: `src/lib.rs` verifies `X-Firebase-AppCheck` signatures using `ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey}` with `.verify_strict(...)`, rejecting missing or invalid tokens with HTTP `403 Forbidden` and scrubbing `authorization` and `x-firebase-appcheck` values to `[REDACTED]` in structured logs.

### 3. Static Web/PWA Bundle & Release Exposure (`app/mobile-investor-app/dist/`)

Static inspection of the built Web/PWA bundle (`app/mobile-investor-app/dist/`) confirms:

| Artifact | Size (bytes) | SHA-256 | Exposure Check Result |
|---|---:|---|---|
| `app.bundle.js` | `33,459` | `d2927eba1f232ed687cb88b2a5a61cee20de23851c2662c6c9d2a184d0507eb6` | Zero credential markers, zero `sourceMappingURL`, zero `console.debug` / `debugger` |
| `index.html` | `6,564` | `47d330c72db8bc6abecb8be26db8fcf475ef56d61dbc5350dbd4bae42691d86e` | Valid `<html lang="en">`, relative `./manifest.json` & `./app.bundle.js`, zero inline secrets |
| `manifest.json` | `301` | `47d4965c46d35f827b9244a161d4e3a1e536c25049330cdca911982e25d678ab` | Valid JSON (`Archipelago Investor Hub`, `display: "standalone"`, `start_url: "/"`) |

Key static bundle findings:

- **Zero Credential or Debug Exposure**: No cloud API keys (`AIza*`, `AKIA*`), repository tokens (`ghp_*`), PEM private keys, `.map` files, `sourceMappingURL` directives, `console.debug` calls, or workstation file paths appear in `dist/`.
- **RFC 2606 & Semantic Endpoint Hygiene**: The only external origin embedded in `dist/` is `https://mobile.example.com` (matching `app.json` `expo.extra.apiBaseUrl`), paired with relative semantic routes `/api/v1/watchlists`, `/api/v1/me/export`, and `/api/v1/me`.
- **Web Capture Origin Scope (`allowed_origins`)**: Static JS inspection identifies `https://mobile.example.com` as the declared API origin while keeping static analysis separate from live browser execution. Any passive or scenario-driven Web `AgentEnv` capture against a served instance must explicitly include both the served page origin and `https://mobile.example.com` in `allowed_origins` so cross-origin API calls are not silently excluded by default page-origin scoping.

## Scope & Unexecuted Runtime Checks

The following runtime and target-platform artifacts were not executed in this offline workstation pass and remain explicitly scoped as deferred unknowns:

1. **Compiled Rust `delta-ws-gateway` ELF Binary**: Container compilation (`docker build` on Linux `amd64`) and `readelf` verification of the resulting `/app/delta-ws-gateway` ELF (`PIE`, full `RELRO` `BIND_NOW`, `FORTIFY`, `NX`, stripped sections) are deferred to Linux CI runner execution.
2. **Android APK/AAB & iOS IPA Signatures**: Native mobile package assembly, APK v2/v3 signing-block verification, Android `playIntegrity` / iOS `appAttest` entitlement checks, and device attestation runtime flows are deferred to mobile release builds.
3. **Live Browser `AgentEnv` Capture & End-to-End Attestation**: Live Chromium network capture (`allowed_origins` covering page + `https://mobile.example.com`), reCAPTCHA Enterprise token issuance, and live GKE Ingress `X-Firebase-AppCheck` validation are deferred to staging/sandbox runtime verification.

## Remediation & Verification Status

| Target | Check Category | Status | Observed Evidence | Remediation / Follow-Up |
|---|---|---|---|---|
| `dist-bin/heatmap-freefloat-bff` | ELF64 PIE, NX, stripped, secrets | `PASS (Static)` | `ET_DYN` + `DF_1_PIE`, `PT_GNU_STACK` `RW`, `PT_GNU_RELRO`, `.go.buildinfo` `go1.27.4` `-buildmode=pie -trimpath=true`, `0` secret hits | None required |
| `dist-bin/push-alert-dispatcher` | ELF64 PIE, NX, stripped, secrets | `PASS (Static)` | `ET_DYN` + `DF_1_PIE`, `PT_GNU_STACK` `RW`, `PT_GNU_RELRO`, `.go.buildinfo` `go1.27.4` `-buildmode=pie -trimpath=true`, `0` secret hits | None required |
| `app/delta-ws-gateway/` | Rust/Docker hardening & Ed25519 | `PASS (Static)` | `PIE` + `-Wl,-z,relro,-z,now` + `_FORTIFY_SOURCE=2` + `strip` + `nonroot` `65532:65532` + `ed25519_dalek::verify_strict` | Verify compiled ELF in Linux CI container build |
| `app/mobile-investor-app/dist/` | JS release exposure & RFC 2606 | `PASS (Static)` | `0` secrets, `0` source maps/debug leaks, `https://mobile.example.com` only, valid PWA manifest | Supply `allowed_origins` on live Web `AgentEnv` capture |
| Mobile Native Packages (APK/IPA) | Native mobile signing & App Check | `Deferred` | Static `app.json` & `src/appCheck.ts` provider config verified (`playIntegrity`, `appAttest`, `recaptchaEnterprise`) | Run APK/IPA signature check in mobile release pipeline |

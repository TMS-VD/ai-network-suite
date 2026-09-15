# AI Network Suite

> **Natural language → enterprise-grade network topology (`.pkt`) + complete Cisco IOS
> configuration for every device.** Open the generated topology directly in Cisco Packet
> Tracer, paste the matching configurations, and demo a realistic network.

[![CI](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-342-brightgreen.svg)](tests/)

**Version**: 0.2.1 · see [CHANGELOG](CHANGELOG.md) — 0.2.0 was the enterprise-grade
engineering upgrade and contains **structural changes** (read its `BREAKING` section);
0.2.1 fixes everything found by two rounds of adversarial pre-delivery review.

> 中文文档见 [`README.md`](README.md)。本文件与中文版信息等价。

---

## Table of contents

- [What it is](#what-it-is)
- [Key features](#key-features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Requirements & compatibility](#requirements--compatibility)
- [Quick start](#quick-start)
- [Usage](#usage)
- [Configuration file location](#configuration-file-location)
- [Building a standalone exe](#building-a-standalone-exe)
- [Quality mechanisms](#quality-mechanisms)
- [Tests & quality gates](#tests--quality-gates)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## What it is

The most tedious part of a networking lab is rarely *designing* the topology — it is
building it in Cisco Packet Tracer and typing the configuration into every device.

This project automates both halves:

1. Describe the network in natural language (Chinese or English);
2. The program asks an LLM for a **structured topology spec**, then uses **deterministic
   code** to turn it into a `.pkt` file that Packet Tracer can open — devices, links,
   injected `running-config`, and an automatically computed layout;
3. Or the reverse: read an existing `.pkt` and generate a complete, paste-ready IOS
   configuration for every device.

**Design stance**: the LLM provides *intent*; code guarantees *correctness*. Anything
that can be decided deterministically (layout, loop prevention, port validity, default
route fallback) is done in code rather than trusted to the model.

---

## Key features

| Capability | Description |
| --- | --- |
| **① Generate topology** | Natural language → LLM → `.pkt` with configs. Three-tier architecture, firewall, internet egress, dual-uplink redundancy (EtherChannel), Server (DHCP/DNS) |
| **② Generate configs** | Read an existing `.pkt`/`.xml` → complete IOS config per device (SVI / DHCP relay / NAT / return routes / EtherChannel) |
| **Hierarchical auto-layout** | Devices placed by network role (internet → firewall → core → aggregation → access → host); parents centred above their children; layout strategy is configurable |
| **Deterministic sanitisation** | Even if the model wires things badly, code corrects it (removes access-switch interconnects, re-homes illegal hosts, injects default routes) |
| **Desktop GUI** | ttkbootstrap dark theme; two mutually independent panels; scenario templates; multiple API providers; progress feedback |
| **Distributable** | PyInstaller single-file exe — no Python needed on the target machine; the user supplies their own API key |

### Measured layout improvement

Before 0.2.0 the entire layout logic was two lines that placed devices into a 3-column
grid by array index, ignoring network structure. It is now a layered layout engine.

![Old grid vs hierarchical layout](docs/images/layout-comparison.png)

*Rendered from the real coordinates produced by `layout.py` — a reproducible
illustration, not a Packet Tracer screenshot.*

Standard three-tier scenario (10 devices / 11 links, dual uplink):

| Metric | Old grid | Hierarchical |
| --- | --- | --- |
| Straight-line link crossings | **5** | **0** |
| Parent-centring deviation<sup>①</sup> | 466.7 px | **≤0.05 px** |
| Same-tier Y spread<sup>②</sup> | 440 px | **0 px** |
| Device overlaps | 0 | 0 |

> ① Maximum difference between a parent's X and the centroid of its children's X.
> The grid never had this property; 466.7 px is the old coordinates evaluated against the
> same metric. Under the hierarchical layout the residual is **rounding only** — positions
> are computed exactly and then rounded to one decimal, giving ~0.03 px, i.e. visually
> "exactly centred".
> ② Y range within one tier; 0 means each tier is exactly one row.
>
> **What is not claimed**: the layout does not guarantee that every child sits directly
> below its parent — a parent with many children spreads them outwards. "How many devices
> you would still drag by hand" is a subjective impression and is deliberately **not** used
> as a metric here.

Links are also **colour-coded by meaning**: WAN (red), firewall (orange), server access
(purple), core-to-access uplink (blue), access-to-host (green).

---

## Screenshots

![Desktop GUI](docs/images/gui-main.png)

*Captured from the current code (`docs/images/gui-main.png`, 2026-09); reproducible via
`python scripts/screenshot_gui.py` (builds the window through the product entry point and
captures only that window with Win32 `PrintWindow`).*

---

## Architecture

```mermaid
flowchart TB
    subgraph input["Input"]
        NL["Natural-language request"]
        PKT["Existing .pkt / .xml"]
    end
    subgraph llm["LLM layer"]
        CLIENT["llm client<br/>retry / backoff / truncation<br/>robust JSON parsing"]
    end
    subgraph domain["Domain & quality"]
        ROLES["roles<br/>device role detection"]
        QUALITY["topology_quality<br/>checks + deterministic repair"]
    end
    subgraph layoutl["Layout"]
        LAYOUT["layout<br/>tiering / crossing reduction / alignment"]
    end
    subgraph pktl[".pkt layer"]
        CRYPTO["pkt_crypto<br/>encryption bridge"]
        BUILDER["topology_builder<br/>template bank + skeleton cloning"]
        READER["topology_reader<br/>parse into a topology summary"]
    end
    subgraph res["Resources"]
        SKEL["skeleton_82.pkt"]
        TPL["device template bank"]
        VENDOR["vendored Unpacket"]
    end
    NL --> CLIENT --> QUALITY --> LAYOUT --> BUILDER
    ROLES --> QUALITY
    ROLES --> LAYOUT
    SKEL --> BUILDER
    TPL --> BUILDER
    CRYPTO --> BUILDER
    CRYPTO --> READER
    VENDOR --> CRYPTO
    PKT --> READER --> CLIENT
    BUILDER --> OUT["configured .pkt"]
```

Both pipelines share `roles` (single source of role detection) and `pipeline`
(single implementation of the business sequence); the CLI and GUI are thin wrappers.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (Chinese) for the detailed version,
including seven "why is it designed this way" decisions and the format constraints.

---

## Requirements & compatibility

| Item | Requirement |
| --- | --- |
| OS | Windows 10 / 11 (core library is pure Python; the GUI and build script target Windows) |
| Python | **3.10 / 3.11 / 3.12** (CI verifies all three) |
| Cisco Packet Tracer | **8.2.0.0162 internal format** — generated `.pkt` files are verified in this format |
| Network | Access to your configured LLM endpoint (except offline mode) |
| LLM API | DeepSeek official endpoint, or any OpenAI-compatible endpoint |

### Compatibility boundary (important)

> **`.pkt` encryption is tightly bound to the format version.** This project only
> supports re-encrypting the **8.2.0.0162** internal format. Sample files shipped with
> other CPT builds use a different internal format and **cannot** be repacked. This is a
> hard constraint of the format, not something a setting can work around.

---

## Quick start

### Option A — run from source

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite

python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip setuptools wheel
.\.venv\Scripts\python -m pip install -e ".[dev]"

Copy-Item .env.example .env
notepad .env          # fill in DEEPSEEK_API_KEY

.\.venv\Scripts\python gui_app.py            # GUI
.\.venv\Scripts\python main.py --help        # CLI
```

### Option B — use the prebuilt exe

Download `NetConfigSuite.exe` from
[Releases](https://github.com/TMS-VD/ai-network-suite/releases) and double-click.
Or build it yourself (see below).

### Verify without an API key

```powershell
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机，划分VLAN 10"
.\dist\NetConfigSuite.exe --selftest
```

---

## Usage

### GUI

```powershell
.\.venv\Scripts\python gui_app.py
```

### CLI

```powershell
# ① Natural language -> configured .pkt
.\.venv\Scripts\python main.py --gen-topology "<your request>" -o out/topo.pkt

# ② Existing topology -> per-device configuration
.\.venv\Scripts\python main.py --topology out/topo.pkt --input "generate full configs"

# Offline fast mode (no API call)
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机"
```

Layout options (only for ①):

```powershell
--layout {hierarchical,grid}   # default hierarchical
--h-spacing 200                # minimum horizontal spacing within a tier (px)
--v-spacing 160                # vertical spacing between tiers (px)
```

When installed as a package, console scripts are also available:

```powershell
ai-network-suite --help     # CLI
ai-network-suite-gui        # GUI
```

> **Note**: the natural-language prompts and generated device names are Chinese-first
> (`ISP1`, `FW1`, `CoreSW`, `SW1`, `PC1`…). Role detection understands both Chinese and
> English keywords (`防火墙`/`firewall`, `汇聚`/`agg`).

---

## Configuration file location

Resolved by `paths.py`; override with the `AI_NETWORK_SUITE_CONFIG_DIR` environment variable.

| Run mode | Default `config.json` location |
| --- | --- |
| Frozen exe | next to the executable (portable) |
| From source | repository root |
| Env var set | that directory |

Priority: `config.json` > environment variables > `.env` > built-in defaults.

| Variable | Purpose | Default |
| --- | --- | --- |
| `AI_NETWORK_SUITE_LOG_LEVEL` | log level | `INFO` |
| `AI_NETWORK_SUITE_LOG_FILE` | log file path | frozen: next to the exe; source: stderr |
| `AI_NETWORK_SUITE_CONFIG_DIR` | directory holding `config.json` | see table above |

---

## Building a standalone exe

Prerequisite: Windows 10/11 + Python 3.10+ on `PATH`.

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite
.\build_exe.ps1
```

Output: `dist\NetConfigSuite.exe` (single file, no Python required on the target).

The script: creates `.venv` if missing → installs dependencies → builds via
`NetConfigSuite.spec` (the **single source** of packaging parameters) → runs a
**two-stage self-check** (`--selftest` for the core pipeline, `--gui-smoke` for window
and theme resources). Any `FAIL` in the report makes the exe exit non-zero; a missing or
non-passing report makes the script abort the build.

---

## Quality mechanisms

- **Hard rules in the prompt**: three-tier architecture, hosts must not connect to the ISP,
  no daisy-chaining, Server must provide DHCP/DNS, EtherChannel, return routes
- **Deterministic repair layer** (`sanitize_topology`): corrects bad wiring regardless of
  what the model produced
- **Deterministic config fallback**: ISP default route, CPT GUI configuration hints for
  Server/PC
- **Topology quality checks**: missing core layer, chaining, single points of failure,
  hosts directly attached to the ISP, missing server
- **Port whitelist validation**: illegal ports are corrected with a warning
- **Layered layout**: coordinates are computed entirely by code
- **Hardened XML parsing**: external topology files go through `defusedxml`
  (entity-expansion / XXE rejected)
- **Log redaction**: `sk-*` / `Bearer` / `api_key` values are masked at every log sink
- **Transport resilience**: exponential backoff on 429/5xx/timeouts; explicit error when
  output is truncated by `max_tokens`

---

## Tests & quality gates

```powershell
.\.venv\Scripts\python -m pytest --cov          # tests + coverage
.\.venv\Scripts\ruff check .                    # lint
.\.venv\Scripts\ruff format --check .          # formatting
.\.venv\Scripts\mypy src/ai_network_suite       # type checking
```

**Current status**: 342 tests pass · coverage 86% (gate: 80%) · ruff clean · ruff format clean ·
mypy clean
(23 source files).

CI runs the same four checks on **ubuntu-latest and windows-latest × Python 3.10/3.11/3.12**.
GUI tests skip automatically in headless environments.

---

## Troubleshooting

### The generated `.pkt` will not open in CPT

1. Confirm the artifact itself is healthy: `.\dist\NetConfigSuite.exe --selftest`
   (a non-zero exit means the packaged build is at fault — please include the full output
   in your issue).
2. Confirm your CPT version is **8.2.x**; newer CPT builds may not read 8.2.0 files.
3. An *Incompatible* message usually means an unverified format value was used — please
   include your request text and the exact steps.

### The layout is not what I expected

- Make sure you are not using `--layout grid` (the legacy 3-column grid).
- Roles are inferred from **device names and models**: `CoreSW`/`3560-24PS` → core,
  `AggSW1`/`汇聚交换机` → aggregation, `FW1`/`防火墙` → firewall, `ISP1` → egress.
  The more conventional the naming, the better the tiering.
- Use `--h-spacing` / `--v-spacing` to tune density.

### "DEEPSEEK_API_KEY not configured" although I filled it in

- Check whether `.env` still contains the placeholder. The template deliberately ships an
  **empty** value: a non-empty placeholder would make the program believe a key is
  configured and skip the friendly guard, leaving you with an opaque auth failure.
- Check that you saved the config in the GUI and the actual `config.json` location.

### Where are the logs?

- From source: terminal output (set `AI_NETWORK_SUITE_LOG_LEVEL=DEBUG` for detail)
- Frozen exe: `ai-network-suite.log` next to the executable

Log lines are redacted, but please still review before pasting into a public issue.

---

## Roadmap

### Done (0.2.0)

- [x] `src/` layout installable package + `pyproject.toml`
- [x] Hierarchical layout engine (crossings 5 → 0, parents centred)
- [x] Single source of truth for packaging (`.spec` tracked) + real build gate
- [x] CI (2 OS × 3 Python) + ruff + mypy + coverage gate (`fail_under = 80`)
- [x] XML hardening / log redaction / path sanitisation / LLM retry
- [x] Open-source governance files (Apache-2.0, NOTICE, third-party notices, …)

### Planned

- [ ] **Crossover cable support**: router-to-router links should use `eCrossOver`.
      Deliberately not enabled — the real 8.2 skeleton only ever contains
      `eStraightThrough`, and writing an unverified enum value could make the file
      unopenable. To be enabled after verification in Packet Tracer.
- [x] Coverage thresholds enforced in config (`fail_under = 80`; currently 86% overall,
      `cli_generator` 100%, layout engine 98%)
- [ ] More device templates (ASA, wireless controllers, …)
- [ ] Additional layout strategies (orthogonal routing, layer compaction)

---

## Contributing

Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) (Chinese) first — it lists the local
gates and the **non-negotiable `.pkt` format constraints**.

- Bug reports → open an issue (use the bug template)
- Security issues → **do not open a public issue**; see [`SECURITY.md`](SECURITY.md)
- Code of conduct → [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)

---

## License

**Apache License 2.0** — see [`LICENSE`](LICENSE). Copyright 2026 TMS-VD.

Third-party components (vendored sources, bundled dependencies, CPT-derived assets) are
documented in **[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)**, notably
[Unpacket](https://github.com/Punkcake21/Unpacket) (MIT) and the Twofish implementation
by Bjorn Edstrom / Dr Brian Gladman.

> Cisco Packet Tracer and all related trademarks are the property of Cisco Systems, Inc.
> This project is not affiliated with, authorized, sponsored, or endorsed by Cisco
> Systems, Inc. Assets are used for educational, research, and interoperability purposes.

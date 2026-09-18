# AI Network Suite

> **Natural language → enterprise-grade network topology (`.pkt`) + complete Cisco IOS
> configuration for every device.** Open the generated topology directly in Cisco Packet
> Tracer, paste the matching configurations, and demo a realistic network.

[![CI](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-620-brightgreen.svg)](tests/)
[![Ruff](https://img.shields.io/badge/lint-ruff-261230.svg)](https://github.com/astral-sh/ruff)
[![mypy](https://img.shields.io/badge/types-mypy-blue.svg)](https://mypy-lang.org/)

**Version**: 0.3.0 · see [CHANGELOG](CHANGELOG.md) — 0.2.0 was the enterprise-grade
engineering upgrade and contains **structural changes** (read its `BREAKING` section);
0.2.1 / 0.2.2 fix what adversarial pre-delivery review found (gates, secret redaction,
decompression bombs, port/self-loop integrity, packaging hangs, UI layout and documentation
claims). 0.3.0 is a **feature release**: device library 6 → **52 models**, cable media
extended to **six kinds** (verified by opening the file in real Packet Tracer), built-in
prompt presets for both features, and the sixteen review rounds rewritten in
`CHANGELOG.md` as **problem → cause → fix**.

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
- [Project structure](#project-structure)
- [Building a standalone exe](#building-a-standalone-exe)
- [Quality mechanisms](#quality-mechanisms)
- [Tests & quality gates](#tests--quality-gates)
- [Extending device templates](#extending-device-templates)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Acknowledgements](#acknowledgements)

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
| **Desktop GUI** | ttkbootstrap dark theme; two mutually independent panels; topology scenario templates and config request presets; multiple API providers; progress feedback |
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

> ① **Parent-centring deviation** = for every device that has children, the largest
> difference between its x and the centroid of all its children's x. This is a property the
> hierarchical layout *adds*; the old grid never had it. The 466.7 px figure is the old
> coordinates evaluated against the same metric. Under the hierarchical layout the residual
> is **rounding only** — positions are computed exactly and then rounded to one decimal,
> measuring ~0.03 px (far below a device icon, i.e. visually "exactly centred").
> ② **Same-tier Y spread** = the range of y within one tier. 0 means a tier is exactly one
> row; under the old grid, devices of the same tier were spread over 440 px vertically
> (ISP/firewall/core flattened together, hosts scattered).
>
> **What is not claimed**: the layout does not guarantee that every child sits directly
> below its parent — a parent with many children spreads them outwards, so the outermost
> child can be hundreds of pixels away horizontally. That is normal tree layout. Likewise,
> "how many devices you would still drag by hand" is a subjective impression and is
> deliberately **not** used as a metric here; what *is* verifiable is that the mechanical
> causes listed above (crossings, flattened tiers, scattered siblings) have been eliminated.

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
> other CPT builds (for example the 8.2.1-internal-format samples that ship with some CPT
> releases) use a different internal format and **cannot** be repacked. Device templates
> must also come from the **same CPT generation** as the skeleton, otherwise the generated
> file may not open. This is a hard constraint of the format, not something a setting can
> work around.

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

### First run: verify without an API key

You can verify that the program itself works without any API key, using offline fast mode:

```powershell
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机，划分VLAN 10"
(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode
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

# ② Without --input: the built-in default config request is used
.\.venv\Scripts\python main.py --topology out/topo.pkt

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

### Notes on reading a topology → generating configs

- Supports `.pkt` (8.2.0.0162) and plain-text `.xml`.
- Non-network devices (e.g. power distribution devices) are marked and excluded from
  configuration generation automatically.
- The output is a **complete per-device running-config** — paste it straight into the
  device CLI in Packet Tracer.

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

## Project structure

```
ai-network-suite/
├── src/ai_network_suite/          # the package (single implementation)
│   ├── __init__.py                # version
│   ├── __main__.py                # python -m ai_network_suite
│   ├── paths.py                   # resource/data directory resolution (single entry point)
│   ├── app_config.py              # config.json read/write (atomic)
│   ├── logging_setup.py           # logging + secret redaction
│   ├── xml_safe.py                # hardened XML parsing (defusedxml)
│   ├── spec_contract.py           # topology-spec structure contract (locatable errors)
│   ├── roles.py                   # device role detection (single source of truth)
│   ├── layout.py                  # layered layout engine
│   ├── topology_builder.py        # spec -> .pkt
│   ├── topology_reader.py         # .pkt -> topology summary
│   ├── topology_quality.py        # sanity checks + deterministic repair
│   ├── pkt_crypto.py              # .pkt encrypt/decrypt bridge
│   ├── _vendor.py                 # vendored Unpacket import bridge
│   ├── nlp_parser.py              # LLM I/O (retry / truncation detection / robust JSON)
│   ├── pipeline.py                # business pipelines (shared by CLI and GUI)
│   ├── cli_generator.py           # offline IOS configuration generation
│   ├── api_providers.py           # API provider registry
│   ├── capabilities.py            # single source of truth: device classes + port naming
│   ├── models.py                  # Pydantic models
│   ├── topology_scenarios.py      # scenario prompt templates (feature ①)
│   ├── config_scenarios.py        # config request presets + built-in default prompt (feature ②)
│   ├── gui_app.py                 # desktop GUI + self-test modes
│   ├── main.py                    # command-line entry point
│   ├── collect_templates.py       # device-template collection tool
│   └── resources/                 # runtime assets (shipped with the package)
│       ├── skeleton_82.pkt        # CPT 8.2 skeleton
│       ├── templates/             # device template bank
│       └── fixtures/              # compat fixture: synthetic topology in a real encrypted .pkt
├── tests/                         # 620 tests
├── scripts/                       # reproducible screenshot + read-only-dir verification
├── tools/unpacket/                # vendored Unpacket (MIT, unmodified)
├── docs/                          # detailed documentation
├── samples/                       # example specs
├── gui_app.py / main.py           # thin root launchers (keep the old usage working)
├── pyproject.toml                 # metadata + tool config (single source of dependencies)
├── NetConfigSuite.spec            # PyInstaller config (single source of packaging params)
├── build_exe.ps1                  # one-command build + two-level self-test
└── .github/                       # CI and issue/PR templates
```

See [`docs/FILES.md`](docs/FILES.md) for a per-file description of responsibilities.

> **About the root `gui_app.py` / `main.py`**: they are thin launchers containing no
> business logic. They exist so that the older `python gui_app.py` usage keeps working;
> they are equivalent to `python -m ai_network_suite`.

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
.\.venv\Scripts\python scripts/check_doc_numbers.py  # documented coverage must equal the measured one
.\.venv\Scripts\python scripts/mutation_check.py      # mutation re-check: every named defence must be killed by a test
.\.venv\Scripts\python -m unittest discover tests   # equivalent unittest entry point
.\.venv\Scripts\ruff check .                    # lint
.\.venv\Scripts\ruff format --check .          # formatting
.\.venv\Scripts\mypy src/ai_network_suite       # type checking
```

**Current status**: 620 tests pass · overall coverage 89% (gate: 80%) · ruff clean · ruff format clean ·
mypy clean
(23 source files).

CI runs the same four checks (plus the "documented coverage vs measured" step) on
**ubuntu-latest and windows-latest × Python 3.10/3.11/3.12**.
GUI tests skip automatically in headless environments.

---

## Extending device templates

The template bank (`src/ai_network_suite/resources/templates/`) decides which device models
can be generated. It currently holds **52 templates across 10 device classes** (switches,
routers, firewalls, wireless controllers, access points, wireless routers, hubs, repeaters,
hosts, servers, plus coaxial/phone-line devices).

**Check the class before the model**: whether a CPT device is usable depends on it having a
**port that can carry a link** (until round 15 the skeleton only shipped a copper
straight-through cable template; straight/cross/serial/coaxial/phone/fibre are all supported
now). Wireless and Bluetooth ports are not link endpoints — 149 of the 192 devices in the
device library have such ports; they get no port name and do not belong in the bank. That is
why `SMARTPHONE-PT` / `TabletPC-PT` were rejected (0 usable ports).

To add a model:

1. In Packet Tracer, build a minimal topology containing only the target device —
   using a CPT version **of the same generation** as the skeleton — and save it as `.pkt`.
2. Run the collection tool:

```powershell
.\.venv\Scripts\python -m ai_network_suite.collect_templates 你的文件.pkt
# equivalent: python -m ai_network_suite.collect_templates 你的文件.pkt --out <dir>
```

3. The generated `resources/templates/<model>.xml` is picked up by the template bank
   automatically.
4. **Register the model** (otherwise the prompt will not offer it and `canonical_model`
   cannot normalise it):
   * add a row to `roles.MODEL_CATALOG`: `"model": ("class", "tier", ports, ("aliases",))`
   * if it belongs to a **new class**, add one row each to `capabilities.DEVICE_CLASSES`
     and `capabilities.DEVICE_CLASS` — port syntax, fallback whitelist, default port,
     port ceiling and layout tier all follow automatically
   * **only register full-word aliases**: two- or three-letter abbreviations (`ap`, `asa`)
     share a prefix with another canonical name, and the containment fallback can then
     resolve to a different device (that is exactly how `AccessPoint-PT` got resolved to
     `AccessPoint-PT-A` in round 14)

> If a model is missing at generation time, the program skips that device, tells you about
> it, and keeps going — it does not abort the whole run.

> **Port names are inferred, not measured.** A `.pkt` file does **not** store port names
> (only `<PORT><TYPE>` electrical types); CPT derives the names when it opens the file.
> Switch `FastEthernet0/1`, router `FastEthernet0/0` and host `FastEthernet0` are verified
> against port names really written into `.pkt` link records; firewall `Ethernet0/0`,
> AP `FastEthernet0` and the rest follow real-hardware IOS naming conventions
> (see `capabilities.PORT_NAME_EVIDENCE`). **If a port name turns out wrong in CPT,
> that is the one line to change.**

---

## Troubleshooting

### The generated `.pkt` will not open in CPT

1. Confirm the artifact itself is healthy:
   `(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode`
   then read `dist\selftest.txt` (a non-zero exit means the packaged build is at fault —
   please include the full output in your issue). Note that a plain
   `& .\dist\NetConfigSuite.exe --selftest` returns immediately with no output, because the
   exe is a GUI-subsystem build (`console=False`) that PowerShell does not wait for.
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

### Generation seems slow / the spinner never stops

- Generating configs for a large topology (many VLANs and devices) can take longer than
  3 minutes. The GUI shows a slow-operation hint and **does not freeze**.
- Errors are shown in the output pane — nothing fails silently.
- On an unstable network, 429/5xx responses are retried automatically (1s/2s/4s backoff).
  If it ultimately fails, the message includes diagnostics for your configuration.

### I want to verify the program without an API key

```powershell
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机，划分VLAN 10"
(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode
```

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
- [x] Reproducible interface screenshot (`scripts/screenshot_gui.py`) + English README

### Planned

- [x] **Selectable connection method** (rounds 15–16): each link may carry a `cable` field —
      `straight` / `cross` / `serial` (with DCE/DTE) / `coaxial` / `phone` / `fiber`.
      Structures are not guessed; each has a **sample in the target format**: the 238
      Cisco-shipped topologies under the installation's `saves/` folder (800 links;
      144 `eCrossOver`, …) plus `设备库/connections.pkt`, which the user built by hand in
      CPT and saved back (one serial, coaxial, phone-line and fibre link each, 8.2 format).
      * **The criterion is "does *this format* have a sample"**, not "does CPT support the
        medium": serial has 58 samples but all in the 6.1 format, and a 8.2 file assembled
        from them was rejected as "not compatible with this version" (measured twice). So
        `octal` / `iot` / `usb` stay deliberately unsupported and are rejected **with a
        reason**, not with "unknown value".
      * **Non-copper media carry no `CABLE/TYPE`** — only copper Ethernet has two physical
        cables; serial/coaxial/phone/fibre each have exactly one, so the element simply does
        not exist in the official data.
      * **Port names come from measurement**: a `.pkt` stores electrical types, never port
        names — CPT derives them from the slot layout, so they cannot be reverse-engineered.
        Names the user confirmed (e.g. `1841`'s three-segment `Serial0/0/0`, `Switch-PT`'s
        `FastEthernet4/1`) live in `capabilities.MODEL_PORT_NAMES`; unmeasured models are
        **never guessed** — the "port must exist" guard rejects a link instead of writing a
        plausible but non-existent name.
      * **Omitting `cable` behaves exactly as before** (copper straight-through) — no regression.
- [x] **Built-in prompt presets for both features** (round 17): feature ① scenario templates
      4 → **8 real scenarios** (single-arm routing / campus core-aggregation-access /
      perimeter + DMZ / dual egress), and feature ② gains `config_scenarios.py`
      (**6 config presets** + a built-in default prompt) with a new "config template"
      dropdown in the GUI — picking one fills the box, and it stays editable.
      **Empty input now differs on purpose between the two features**: ① still refuses
      (the user's words: "generating from nothing is meaningless"), while ② falls back to
      the default prompt so the model reads the topology and decides the best configuration
      itself, with that prompt **written back into the input box** (visible and editable).
      The CLI follows the same rule: `--topology` without `--input` uses the **same** default.
- [x] Coverage thresholds enforced in config (`fail_under = 80`; currently overall coverage 89%,
      `cli_generator` 100%, layout engine 99%); the per-module >=90% targets are locked
      by a focused-subset coverage assertion in `test_repo_hygiene.py`
- [x] Device templates: 52 templates across 10 device classes (switches, routers,
      firewalls, wireless controllers, APs, wireless routers, hubs, repeaters, hosts,
      servers, coaxial/phone-line devices). Still missing: cell tower, TV, Home-VoIP —
      the connection methods (`coaxial`/`phone`) are already supported; those models have
      no usable link ports
- [ ] Wireless **links** (`eAccessPointWireless*`): the wireless ports are recognised but
      no link is written for them — that needs a wireless link template, not just a name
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

**Apache License 2.0** — see [`LICENSE`](LICENSE).

```
Copyright 2026 TMS-VD

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
```

See [`NOTICE`](NOTICE) for the project notice.

### Third-party components

The project redistributes several third-party components (vendored sources, dependencies
bundled into the exe, CPT-derived assets). Their origin, version, licence and copyright
holder are declared in **[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)**; the main ones:

| Component | Licence | Copyright |
| --- | --- | --- |
| [Unpacket](https://github.com/Punkcake21/Unpacket) (`tools/unpacket/`) | MIT | © 2026 Punkcake21 |
| Pure-Python Twofish (`tools/unpacket/Decipher/twofish.py`) | per the licence header in the source file | Bjorn Edstrom (2007), derived from Dr Brian Gladman (1999) |
| Cisco Packet Tracer device/topology-derived assets (`resources/`) | — | Cisco Systems, Inc. (trademark) |

### Trademarks & non-affiliation

> Cisco Packet Tracer and all related trademarks are the property of Cisco Systems, Inc.
> This project is not affiliated with, authorized, sponsored, or endorsed by Cisco
> Systems, Inc. Assets are used for educational, research, and interoperability purposes.

---

## Acknowledgements

- [Unpacket](https://github.com/Punkcake21/Unpacket) — pure-Python `.pkt` decryption and
  repacking; its reverse engineering is what makes it possible to work with Packet Tracer
  files at all.
- Bjorn Edstrom and Dr Brian Gladman — the Python/C reference implementations of Twofish.
- [ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap) — GUI theming.

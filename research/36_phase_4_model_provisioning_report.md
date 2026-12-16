# 36 — Phase 4 Model Provisioning Report (Stage 4.2)

> **Stage:** 4.2 — Stronger Coding Model Provisioning & Inference Configuration  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Date:** 2026-12-15  
> **Target Requirement:** Local coding model in the **7B–14B** parameter range OR commercial coding model with stable API access.  
> **Stage 4.2 Gate Verdict:** **`BLOCKED`** *(No 7B–14B local model feasible within host 8 GB unified RAM ceiling and no commercial API credentials provisioned)*

---

## 1. Verified Host Hardware & Runtime Environment

Inspected directly on 2026-12-15:

| Component | Measured Value | Notes |
|---|---|---|
| **CPU / SoC** | `Apple M2` (`arm64`) | Apple Silicon unified memory architecture |
| **Total Physical RAM** | **`8.0 GiB`** (`8,589,934,592` bytes) | Shared between macOS, CPU, and Metal GPU |
| **Idle Memory Pressure (`vm_stat`)** | `1.25 GiB` wired + `1.26 GiB` active + `1.16 GiB` inactive (`~0.12 GiB` free pages) | Apple M2 8 GB Metal GPU working-set ceiling is `~5.33 GiB` (`2/3` of `8 GiB`) |
| **Available Disk Space** | `39 GiB` free of `228 GiB` (`80%` capacity) | `/System/Volumes/Data` |
| **Local LLM Runtime** | `Ollama 0.40.22` (`/opt/homebrew/bin/ollama`) | Running at `http://127.0.0.1:11434` |
| **Docker Daemon** | Installed (`/usr/local/bin/docker`), **`DOCKER_NOT_RUNNING`** | Required for SWE-bench container validation |
| **Python Runtimes** | `CPython 3.12.11` (project `.venv`), `3.13.3`, `3.10.19`, `3.9.6` | Managed via `uv` |

---

## 2. Local Ollama Model Inventory (Verified `ollama list`)

| Installed Model | Digest Prefix | Disk Size | Parameter Scale | Meets 7B–14B Target? |
|---|---|---:|---:|---|
| `qwen3:1.7b` | `8f68893c685c` | `1.4 GB` | `1.7B` | **No** (too small; previously shown in Report 24 to fail multi-file edits) |
| `qwen3:0.6b` | `7df6b6e09427` | `522 MB` | `0.6B` | **No** |
| `phi3:mini` / `phi3:latest` | `4f2222927938` | `2.2 GB` | `3.8B` | **No** (below 7B–14B target) |
| `nomic-embed-text:latest` | `0a109f422b47` | `274 MB` | `137M` (embedding) | **No** (not a coding LLM) |

---

## 3. Commercial API Credential Check (Verified Environment & Workspace)

| Environment Variable | Status |
|---|---|
| `ANTHROPIC_API_KEY` | **`UNSET`** |
| `OPENAI_API_KEY` | **`UNSET`** |
| `GEMINI_API_KEY` | **`UNSET`** |
| `GOOGLE_API_KEY` | **`UNSET`** |
| `OPENROUTER_API_KEY` | **`UNSET`** |
| `HF_TOKEN` | **`UNSET`** |
| `.env` file in workspace | **Absent** (only `.env.example` template exists) |

---

## 4. Technical Blocker Analysis for 7B–14B Local Provisioning on 8 GB Apple M2

1. **14B Coding Models (e.g., `qwen2.5-coder:14b-instruct-q4_K_M`, `~9.0 GB` weights):**
   - **Physically impossible** to load in `8.0 GiB` total unified memory without severe SSD swap thrashing or Metal OOM termination.
2. **7B Coding Models (e.g., `qwen2.5-coder:7b-instruct-q4_K_M`, `~4.68 GB` weights):**
   - At the required `num_ctx = 8192` context window (`B = 4000` context + system prompt + task + unified diff output), total runtime footprint is `~4.68 GB` (weights) + `~1.0–1.5 GB` (KV cache) + `~0.5 GB` (Metal compute buffers) = **`~6.2–6.7 GB`**, exceeding the `~5.33 GB` Metal working-set ceiling on an `8 GB` M2 Mac while macOS already wires `1.25+ GB`.
   - Running `640` live multi-file coding episodes (`4 arms × 2 budgets × 80 tasks`) under heavy memory pressure/swapping risks silent OOM kills, nondeterministic timeouts, and multi-day wall-clock instability.
3. **Why Smaller Local Models (`qwen3:1.7b` / `phi3:mini`) Were Rejected:**
   - Phase 4 explicitly prohibits substituting sub-7B models for the required 7B–14B / commercial target because Report 24 already proved that `qwen3:1.7b` suffers severe multi-file patch-formatting and instruction-following floors that confound retrieval-quality evaluation.

---

## 5. Frozen Inference Configuration (Ready Immediately Upon Model Provisioning)

Once a qualifying host (`>= 16 GB` unified RAM / VRAM for local `qwen2.5-coder:7b` or `qwen2.5-coder:14b`) or commercial API key (e.g., Claude Sonnet / GPT-4.1 / Gemini 2.5 Pro) is provisioned, **all compared arms MUST share this exact frozen inference specification**:

- **Target Model Candidates (choose one primary model prior to unblinding held-out runs):**
  - *Local Option A (recommended on `>= 16 GB` host):* `ollama / qwen2.5-coder:7b-instruct-q4_K_M` (`Q4_K_M`, `num_ctx = 8192`)
  - *Local Option B (recommended on `>= 24 GB` host):* `ollama / qwen2.5-coder:14b-instruct-q4_K_M` (`Q4_K_M`, `num_ctx = 8192`)
  - *Commercial Option C (API credentials supplied by user):* pinned immutable snapshot ID (e.g., `claude-sonnet-4-20250514` or `gpt-4.1-2025-04-14`, recording exact response `model` string and provider-billed token usage).
- **Decoding Parameters (Identical Across All Arms):**
  - `temperature = 0.0`
  - `top_p = 1.0`
  - `seed = 42`
  - `max_tokens = 2048`
  - `num_ctx = 8192` (for local Ollama)
  - `timeout_seconds = 180` per coding episode (hard wall-clock cap; timeouts logged explicitly as `run_status="timeout"`, never dropped).
- **Frozen System Prompt (Identical Across All Arms):**
  > *"You are a software engineering assistant. You are given a GitHub issue description and a strictly budgeted repository context block. Produce a minimal, syntactically valid unified diff (`git apply` compatible) that resolves the issue without breaking existing tests. Output ONLY the unified diff enclosed in a single ```diff ... ``` fenced code block. Do not invent symbols or files not grounded in the provided context."*
- **Tool Configuration:**
  - *Single-Turn Controlled Evaluation (Primary Endpoint):* Zero external filesystem read tools (strictly tests context-selection quality of the supplied `B`-token context; separates model-visible context `exact_tokens` from filesystem reads `agent_filesystem_read_tokens = 0`).
  - *Multi-Turn Two-Zone Cache Study (Secondary Study):* Fixed read-only tool schema with explicit `acknowledge_delivery` after every model call, separately logging `model_visible_context_tokens`, `agent_filesystem_read_tokens`, `cache_creation_tokens`, and `cache_read_tokens`.

---

## 6. Stage 4.2 Decision: **`BLOCKED`**

Proceeding to Stage 4.4 live held-out execution is **halted** at this gate. No paid API calls were made, no oversized models were pulled onto the `8 GB` host, and no sub-7B proxy runs were substituted.

# 42 — Phase 4 Model-Provider Qualification Report (Stage 4.4B.2)

> **Stage:** 4.4B.2 — Real Model-Provider Connectivity Qualification  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Authoritative Provisioning Spec:** [36_phase_4_model_provisioning_report.md](36_phase_4_model_provisioning_report.md)  
> **Date:** 2026-12-15  
> **Stage 4.4B.2 Verdict:** **`FAIL / BLOCKED (Missing Commercial API Credentials & Local 8 GB Host Limit)`**

---

## 1. Qualification Check Results (Separated by Dimension)

| Qualification Check | Result | Exact Observed Evidence |
|---|---|---|
| **1. Environment Variable Check** | **`FAIL`** | `ANTHROPIC_API_KEY=UNSET`, `OPENAI_API_KEY=UNSET`, `GEMINI_API_KEY=UNSET`, `GOOGLE_API_KEY=UNSET`, `OPENROUTER_API_KEY=UNSET`. Workspace contains only `.env.example` (no `.env`). |
| **2. Provider HTTP Integration Availability** | **`PASS`** | `AnthropicMessagesProvider` and `OpenAIChatProvider` use Python stdlib `urllib.request` + `json` (zero missing third-party SDK dependencies). |
| **3. Provider Authentication (`graphlox eval check-provider`)** | **`FAIL (BLOCKED)`** | `AnthropicMessagesProvider("claude-sonnet-4-20250514").verify_auth()` returned `ready=False` (`"ANTHROPIC_API_KEY is unset"`). `OpenAIChatProvider("gpt-4.1-2025-04-14").verify_auth()` returned `ready=False` (`"OPENAI_API_KEY is unset"`). |
| **4. Model Identification (Live Response)** | **`NOT_RUN (BLOCKED)`** | Blocked by Check 1/3; no live API call could be authenticated. |
| **5. Minimal Harmless Connectivity Request** | **`NOT_RUN (BLOCKED)`** | Zero live API requests sent; zero held-out tasks or code sent; `$0.00` spent. |
| **6. Returned Model Version & Request ID** | **`NOT_RUN (BLOCKED)`** | Unavailable without live authentication. |
| **7. Usage / Cache / Cost Telemetry** | **`NOT_RUN (BLOCKED)`** | Mocked tests verified `None` (JSON `null`) preservation when cost/usage is omitted; real provider response telemetry remains unverified. |
| **8. Credential Redaction Verification** | **`PASS (Unit/Mocked)`** | `CredentialRedactor` verified in `test_providers_and_agent.py` to strip exact active secrets, `sk-ant-...`, `sk-...`, and `Authorization: Bearer ...` headers from exceptions and logs. |
| **9. No Silent Weak-Model Fallback** | **`PASS`** | Confirmed `AuthenticationError` is raised cleanly when credentials are missing; runner never falls back to local `qwen3:1.7b` or `phi3:mini`. |

---

## 2. Root Cause & Required External Remediation

- **Root Cause:** No commercial API key (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY`) is exported in the host environment, and the local Apple M2 host (`8.0 GiB` total unified RAM) cannot stably run a `7B–14B` coding model at `num_ctx=8192` (`research/36` §4).
- **Code Changes Required?** **No.** Provider integration, error classification, null-safe usage mapping, and secret redaction are already implemented and unit-tested.
- **External Setup Required to Pass Stage 4.4B.2:**
  1. Export `ANTHROPIC_API_KEY` (for `claude-sonnet-4-20250514`) OR `OPENAI_API_KEY` (for `gpt-4.1-2025-04-14`) in the shell environment (never commit to Git), OR migrate to a `>= 16 GB` RAM/VRAM host with `ollama pull qwen2.5-coder:7b-instruct-q4_K_M`.
  2. Run `uv run graphlox eval check-provider --provider anthropic` (must exit `0`), followed by a single harmless non-benchmark qualification ping (`"Reply with the exact word QUALIFIED."`) to verify live model ID, request ID, and response usage metadata.

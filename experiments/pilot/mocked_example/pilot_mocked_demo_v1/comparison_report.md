# GraphLox Pilot Comparison Report — `pilot_mocked_demo_v1`

> **Notice:** Development pilot comparison only — NOT the formal Phase 4 held-out evaluation. Small-sample pilot results must not be interpreted as scientific proof.

## 1. Aggregate Comparison (Completed Runs Only: Arm A Baseline vs. Arm B GraphLox)

| Metric | Arm A (Baseline) | Arm B (GraphLox) | Notes |
|---|---:|---:|---|
| Tasks Attempted / Completed | 2 / 2 | 2 / 2 | Failed/timed-out runs excluded from completed |
| Tasks Passed (Completed Runs) | 2 / 2 | 2 / 2 | Identical test suite |
| Initial GraphLox Context Tokens (Local Estimate) | N/A (not injected) | 1,291 | Local tokenizer `tiktoken:0.14.0:cl100k_base` (NOT provider-reported) |
| Total Model Input Tokens (Provider-Reported, All Turns) | 11,840 | 7,150 | Delta B vs A: -39.61% |
| Total Model Output Tokens (Provider-Reported, All Turns) | 409 | 270 | Provider-reported only |
| Total Cost (USD) | unavailable (null) | unavailable (null) | `null` whenever unexposed |
| Total Agent Turns | 10 | 7 | Identical turn limit |
| Total Tool Calls | 8 | 5 | Executed tool calls |
| Total Execution Time (s) | 0.695 | 0.756 | Wall-clock agent + test |

## 2. Per-Task Side-by-Side Results

| Task ID | Arm A Status/Pass | Arm B Status/Pass | Arm B Init Ctx (Local) | Arm A Prov In Toks | Arm B Prov In Toks | In Tok Δ% | Arm A Turns/Tools | Arm B Turns/Tools | Arm A Cost | Arm B Cost |
|---|---|---|---:|---:|---:|---:|---|---|---:|---:|
| `mock_task_01_discount_sign` | COMPLETED / PASS | COMPLETED / PASS | 253 | 5,780 | 2,890 | -50.00% | 5/4 | 3/2 | $0.018400 | $0.007700 |
| `mock_task_02_tax_validation` | COMPLETED / PASS | COMPLETED / PASS | 1,038 | 6,060 | 4,260 | -29.70% | 5/4 | 4/3 | unavailable (null) | unavailable (null) |

## 3. File Access, Re-Reads & Cache Telemetry Breakdown

### `mock_task_01_discount_sign` — Fix apply_discount sign bug
- **Arm A (Baseline):** tool_accessed=['billing/pricing.py'], changed=['billing/pricing.py'], cache_read=unavailable (null), cache_create=unavailable (null)
- **Arm B (GraphLox):** initial_context_files=['billing/pricing.py', 'billing/rules.py'], reread_context_files=['billing/pricing.py'], additional_files_accessed_after_context=[], tool_accessed=['billing/pricing.py'], changed=['billing/pricing.py'], cache_read=1,370, cache_create=unavailable (null)

### `mock_task_02_tax_validation` — Validate negative tax_rate in compute_tax
- **Arm A (Baseline):** tool_accessed=['billing/__init__.py', 'billing/pricing.py', 'tests/test_billing.py'], changed=['billing/pricing.py'], cache_read=unavailable (null), cache_create=unavailable (null)
- **Arm B (GraphLox):** initial_context_files=['billing/__init__.py', 'billing/pricing.py', 'billing/rules.py', 'tests/test_billing.py'], reread_context_files=['billing/pricing.py', 'tests/test_billing.py'], additional_files_accessed_after_context=[], tool_accessed=['billing/pricing.py', 'tests/test_billing.py'], changed=['billing/pricing.py'], cache_read=incomplete (3/4 calls; null), cache_create=unavailable (null)

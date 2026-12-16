# Known Limitations & Research Boundaries

## 1. Language Scope
- **Current scope:** Python-first (`tree-sitter-python`, Python 3.12+ syntax). Multi-language grammars (TypeScript, Java, Go, Rust) are architecturally supported via `ParserInterface` and `SymbolSpan`, but not yet implemented.

## 2. Static Graph Analysis Limits
- **Dynamic dispatch & reflection:** Dynamic Python calls (`getattr`, `eval`, `exec`, metaclass injection, runtime monkey-patching) are conservatively left unresolved rather than guessed.
- **Static-graph recall ceiling:** Per Stratum (`arXiv:2610.36153`), 47.3% of co-edited file pairs in real bug-fix commits lack static transitive import or test links. Historical co-edit mining is explicitly deferred beyond ADCO v1.1.

## 3. Algorithmic Bounds
- **No worst-case `(1 - 1/e)` claim:** Although the unconstrained ADCO v1.1 objective is monotone submodular, mandatory 1-hop `Tier 3 -> Tier 2` constraints break downward-closedness. Empirical optimality gaps should be measured against the optional offline HiGHS MILP oracle on small pools (`|C| <= 100`).
- **Linearized MILP vs. exact BPE:** The MILP oracle solves the additive block+edge token model; final rendered prompts still pass through authoritative `Tok(Render) <= B` verification.

## 4. Empirical & Prompt-Cache Verification Status
- **UDD-1 Two-Zone Assembly:** **Implemented** and verified deterministically in unit, integration, and offline benchmark tests.
- **Prompt-cache cost savings & SWE-bench resolve rates:** **Not Experimentally Measured / Not Demonstrated** in offline runs (no paid LLM provider APIs were invoked). Controlled A/B experiments comparing `TWO_ZONE_APPEND_ONLY` vs. `FRESH_RENDER` against live model providers (`uncached_input`, `cache_creation`, `cache_read`, `output`, billed USD, resolve rate) remain the next empirical research step once external API credentials and benchmark harnesses are authorized.

# Candidate Intelligence & Requirement Extraction (`Phase 1.5`)

## 1. Overview
`src/graphlox/intelligence/` implements Layer D of GraphLox, preparing all deterministic task requirements, lexical relevance signals, soft-damped dependency expansions, and fixed-seed Personalized PageRank (PPR) scores required by the frozen **ADCO v1.1** optimizer (`research/15_adco_v1_1_specification.md`).

## 2. Deterministic Requirement Extraction (`requirements.py`, UDD-2)
- Zero LLM calls in the default pipeline.
- Extracts and deduplicates `RequirementUnit` objects by `normalized_key` retaining `max(weight)` and `any(is_explicit)`:
  - Explicit user constraints (`explicit_constraints`), file paths, stack-trace frames, and code identifiers: `weight = 1.0`.
  - High-IDF task keywords (filtered to tokens appearing in $\ge 1$ node label/signature/path and ranked by repository IDF, so `df == 0` noise words never crowd out matchable keywords): `weight = 0.5`.
- Partitions requirements per Phase 0.5.1 Audit B:
  1. `matchable_requirements`: participate in $\text{Cov}_{\text{match}}(S, \mathcal{R})$ and stopping checks.
  2. `unresolved_explicit_requirements`: explicit requirements with zero symbol match, preserved for in-band `[UNRESOLVED_EXPLICIT_REQUIREMENT]` notices (`all_explicit_requirements_resolved = False`).
  3. `unmatched_non_explicit_keywords`: kept out-of-band in `RequirementSet`.

## 3. Lexical Relevance (`lexical.py`)
- Indexes symbol metadata **only** (`name`, `qualified_name`, `file_path`, `Tier 1` summary, `Tier 2` signature — never Tier 3 full code).
- Combines normalized BM25 (`k1=1.5, b=0.75`), Unicode-safe character 3-gram Jaccard similarity, and exact identifier/path match signals into `[0.0, 1.0]`, while keeping all individual components available in `LexicalScoreBreakdown`.

## 4. Soft-Damped Dependency Expansion (`expansion.py`)
- Applies ADCO v1.1 §5.1 soft degree damping $\psi(u) = \frac{1}{\log_2(2 + \deg(u))}$ using total incident graph degree $\deg(u)$.
- Multiplies by task-conditioned edge weight $\alpha_\kappa(\tau_E(e))$ and confidence weight (`EXTRACTED=1.0`, `INFERRED=0.75`, `AMBIGUOUS=0.35`).
- Always allows 1-hop `INHERITS` traversal regardless of node degree; skips `AMBIGUOUS` edges when an `EXTRACTED` path exists from the same frontier node (otherwise retains `AMBIGUOUS` edges down-weighted by `0.35`); ignores `UNRESOLVED` targets; prevents cycles and duplicate candidates.

## 5. Fixed-Seed Personalized PageRank (`ppr.py`)
- Pure deterministic power iteration (`damping=0.85`, `max_iter=100`, `tol=1e-8`, zero randomness, sorted node/neighbor traversal) anchored strictly on fixed initial seeds $C_0$ over canonical task-weighted edges (`edge_weight_for_task`).
- Dangling nodes teleport their probability mass back to the seed personalization vector.
- Output scores are normalized to `[0.0, 1.0]` (`0.0` on empty graphs or empty seeds).
- An opt-in `experimental_dest_degree_damping: bool = False` flag is isolated strictly for experimental ablations and disabled in canonical ADCO v1.1.

## 6. Determinism & Current Limitations
- Repeated runs on identical `(CodeGraph, task_text, explicit_constraints)` produce bit-identical requirements, lexical scores, expansions, PPR vectors, and candidate ordering (floating-point tolerance `< 1e-12`).
- Token costs (`tier_token_costs`) are left empty in Phase 1.5 and populated by the tokenizer/ADCO v1.1 optimizer in Phase 1.6.

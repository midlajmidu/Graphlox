# 12 — Research Gap Validation and Contribution Finalization

> **Phase:** 0.2 — Research Gap Validation  
> **Date:** 2026-12-14  
> **Epistemic Rule:** Literature evidence, Graphify source-code evidence (`research/11_graphify_architecture_audit.md`), and GraphLox hypotheses are strictly separated. No unverified claims or fabricated results are included.

---

## 1. Literature Verification (7 Core Papers + 2025–2026 Context)

### 1.1 Seven Core Papers

| Paper | Venue / ID | Exact Problem | Retrieval / Optimization Method | Token-Budget & Dependency Handling | Limitations Relative to GraphLox |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **RepoGraph** (Ouyang et al.) | ICLR 2025, `arXiv:2410.14684` | Repository-level SE navigation (SWE-bench, CrossCodeEval) | Tree-sitter line-level code graph (`networkx`); ego-graph & def/ref retrieval plug-in | Fixed k-hop / ego-graph retrieval; no explicit utility-per-token knapsack or adaptive stopping | Plug-in navigation structure without explicit budget-constrained optimization or trajectory feedback |
| **Repoformer** (Wu et al.) | ICML 2024 Oral, `arXiv:2403.10059` | Avoiding unnecessary RAG calls in repo-level code completion | Self-supervised selective RAG policy deciding *when* to retrieve | Binary skip/retrieve gating (saves ~70% latency); no graph traversal or dependency-preserving slice packing | Single-turn code completion focus; no persistent KG or multi-turn agent budget allocation |
| **CodexGraph** (Liu et al.) | `arXiv:2408.03910` | Bridging LLMs and codebases (CrossCodeEval, SWE-bench, EvoCodeBench) | Static-analysis code graph stored in a graph database; LLM writes graph queries | Query-driven retrieval; no formal token-budget optimization or dependency-preserving slice packing | Relies on LLM query formulation quality; no budget-constrained subgraph optimizer |
| **SubgraphRAG** (Li et al.) | `arXiv:2410.20724` | KGQA grounding (WebQSP, CWQ) | Lightweight MLP + parallel triple scoring + Directional Structural Distance Encoding (DDE) | Adjustable subgraph sizing by query complexity; no AST/code dependency invariants | Designed for general KGQA triples, not source-code ASTs, edit anchors, or coding-agent trajectories |
| **GraphCoder** (Liu et al.) | `arXiv:2406.07003` | Repository-level code completion | Statement-level Code Context Graph (CFG + CDG + DDG) + coarse-to-fine decay-with-distance re-ranking | Preserves control/data dependencies via CCG slicing; hop-bounded slicing | Targets single-turn completion, not multi-turn coding agents, task-type adaptation, or end-to-end cost |
| **LocAgent** (Chen et al.) | `arXiv:2503.09089` | Code localization (identifying target files/classes/functions for issues) | Directed heterogeneous graph + multi-hop LLM agent navigation | Focuses on localization accuracy/cost (`Qwen-2.5-Coder-32B`, 92.7% file-level) | Scoped to *localization*, not full-patch context packing or dependency-preserving slice delivery |
| **AgentDiet** (Xiao et al.) | `arXiv:2509.23586` | Multi-turn agent trajectory bloat | Inference-time trajectory reduction purging useless, redundant, and expired past tool observations | Cuts input tokens 39.9%–59.7% and cost 21.1%–35.9% on coding agents | Operates on *past conversation/tool history*, not *repository knowledge-graph retrieval* or dependency selection |

### 1.2 Recent 2025–2026 Overlapping Work

1. **Observation Masking ("The Complexity Trap", Lindenbauer et al., `arXiv:2508.21433`, DL4C @ NeurIPS 2025):**
   - Shows simple environment observation masking cuts coding-agent token costs by ~50% while matching LLM summarization on SWE-bench Verified.
   - *Implication:* Trajectory history pruning/masking is already well-addressed by AgentDiet and Observation Masking. GraphLox should **not** claim trajectory-history pruning as its primary novelty.
2. **Prometheus (Chen et al., `arXiv:2507.19942`, July 2025/2026):**
   - Builds a Unified Knowledge Graph (files + ASTs + docs in Neo4j) for multilingual SWE-bench issue resolution.
   - *Implication:* Unified KGs for multilingual SWE-bench already exist. GraphLox must differentiate on **how context is selected, packed, and bounded** under a strict token budget rather than merely building a Neo4j KG.
3. **Token Reduction Is Not Cost Reduction (Weinberger & Hozez, `arXiv:2607.12161`, July 2026):**
   - Demonstrates empirically that aggressive tool-output token reduction (`-38.4%` tokens) can *increase* end-to-end billed cost (`+6.8%` to `+48.4%`) by breaking prompt-cache prefixes (`80%–87%` of input cost) and inducing extra debugging/retrieval turns.
   - *Implication:* Directly validates GraphLox's emphasis on **dependency-preserving** context selection (avoiding missing anchors/tracebacks that trigger extra turns) and **end-to-end success-adjusted cost** (including cache-read tokens and turn count) as primary metrics.

---

## 2. Feature-Level Comparison Matrix

**Statuses:** `Fully addressed` | `Partially addressed` | `Not addressed` | `Not applicable` | `Unverified`

| Feature / Dimension | RepoGraph | Repoformer | CodexGraph | SubgraphRAG | GraphCoder | LocAgent | AgentDiet | Graphify (Audited) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Repository graph construction** | Fully addressed | Not addressed | Fully addressed | Not applicable (KGQA) | Fully addressed (CCG) | Fully addressed | Not applicable | Fully addressed (`extract.py`, `build.py`) |
| **Task-aware retrieval** | Partially addressed (ego-graph) | Partially addressed (retrieve vs skip) | Partially addressed (LLM writes queries) | Partially addressed (query-conditioned MLP) | Partially addressed (completion target) | Partially addressed (localization) | Not applicable | Partially addressed (`demote_docs`, `context_filter`) |
| **Token-budget optimization** | Not addressed | Not addressed | Not addressed | Partially addressed (adjustable size) | Not addressed | Not addressed | Partially addressed (history budget) | Partially addressed (post-hoc `char_budget`; 4–6x edge overrun) |
| **Evidence utility scoring** | Partially addressed | Partially addressed (self-eval) | Not addressed | Fully addressed (MLP + DDE) | Partially addressed (edit distance) | Partially addressed (agent-guided) | Partially addressed (observation utility) | Partially addressed (trigram + IDF lexical score) |
| **Dependency-preserving selection** | Partially addressed (def/ref edges) | Not addressed | Partially addressed (graph schema) | Not applicable | Fully addressed (CFG/CDG/DDG slicing) | Partially addressed (dependency edges) | Not addressed | Not addressed (returns node/edge metadata, not code slices) |
| **Adaptive graph expansion** | Not addressed (fixed k-hop) | Not applicable | Partially addressed (multi-turn queries) | Not addressed | Not addressed (hop-bounded) | Partially addressed (agent multi-hop) | Not applicable | Not addressed (fixed `depth` BFS/DFS) |
| **Retrieval stopping criteria** | Not addressed | Partially addressed (skip gate) | Partially addressed (agent stops) | Not addressed | Not addressed | Partially addressed (agent stops) | Not applicable | Partially addressed (`depth` + hub cap) |
| **Context compression** | Not addressed | Not addressed | Not addressed | Not addressed | Not addressed | Not addressed | Fully addressed (trajectory reduction) | Partially addressed (`terse.py` CLI) |
| **Evidence feedback** | Not addressed | Not addressed | Not addressed | Not addressed | Not addressed | Not addressed | Partially addressed (past turn expiry) | Partially addressed (`reflect.py` display-only) |
| **Graph freshness** | Not addressed | Not applicable | Not addressed | Not applicable | Not addressed | Not addressed | Not applicable | Partially addressed (`cache.py`, `watch.py`) |
| **Coding-agent integration** | Fully addressed (SWE-agent/Agentless) | Not addressed | Fully addressed (ModelScope-Agent) | Not applicable | Not addressed | Fully addressed (LocAgent) | Fully addressed | Fully addressed (13-tool MCP server) |
| **End-to-end task evaluation** | Fully addressed (SWE-bench) | Partially addressed (completion) | Fully addressed (SWE-bench) | Not applicable (KGQA) | Partially addressed (completion) | Fully addressed (SWE-bench loc + Pass@10) | Fully addressed (SWE-bench) | Not addressed (`benchmark.py` is token-count only) |

---

## 3. Overlapping Research & Combined Gap Analysis

No single verified system combines **all** of:
1. Persistent multi-language repository knowledge graph (`Graphify` / `Prometheus` / `RepoGraph`),
2. **Task-conditioned** evidence ranking,
3. **Explicit utility-per-token budget optimization** (avoiding Graphify's post-hoc `char_budget` truncation and 4–6x edge overruns),
4. **Dependency-preserving code-slice selection** (extending GraphCoder's single-turn dependency slicing to multi-turn agentic issue resolution), and
5. **End-to-end trajectory & cost evaluation** (accounting for prompt-cache effects and turn-count shifts per `arXiv:2607.12161`).

Specifically:
- **Trajectory-history compression** (`AgentDiet`, `arXiv:2508.21433`) is **already solved** as a standalone problem—GraphLox should treat it as orthogonal/complementary rather than primary novelty.
- **Graph-based localization** (`LocAgent`, `RepoGraph`, `Prometheus`) is **established**—GraphLox should not claim "using a code graph for SWE-bench" as novel.

---

## 4. Evaluation of Candidate Contributions

| Candidate | What Already Exists | What Is Potentially Different | Technical Difficulty | Evaluation Method | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A. Utility-per-token evidence selection** | SubgraphRAG (KGQA MLP), Graphify (post-hoc char truncation) | Knapsack / submodular utility-per-token selection over code KG nodes & edges before rendering | Medium–High | ContextBench precision/recall vs token budget curves; SWE-bench success-adjusted cost | **Strong Primary Contribution** |
| **B. Dependency-preserving context selection** | GraphCoder (CFG/CDG/DDG for completion), RepoGraph (def/ref) | Packing minimal coherent code slices + structural contracts under budget $B$ so agents don't trigger extra turns (`arXiv:2607.12161`) | High | Turn count, cache-read tokens, edit-anchor errors, and resolve rate under fixed budget | **Strong Primary Contribution** |
| **C. Adaptive graph expansion under fixed budget** | LocAgent (agent-driven), Graphify (fixed-depth BFS) | Budget-aware iterative expansion stopping on marginal utility / dependency closure | Medium | Ablation: adaptive vs fixed depth ($d \in \{1,2,3\}$) on ContextBench & SWE-bench | **Supporting Feature** (co-component of A+B) |
| **D. Evidence usefulness feedback** | Graphify `reflect.py` (display-only), AgentDiet (history expiry) | Using live trajectory signals (inspected/edited symbols) to re-weight retrieval priors | Medium | Multi-turn ablation with/without feedback priors | **Supporting Feature** |
| **E. Stale-context prevention** | Graphify `cache.py` & `watch.py` | Query-time hash verification of returned code slices | Low | Unit/integration tests on edited repos | **Supporting Engineering Feature** (not primary novelty) |

---

## 5. Candidate Research Questions (Max 3) & Recommendation

1. **RQ-A (Context Quality & Budget):** *Under a strict per-query token budget $B$, does utility-per-token, dependency-preserving subgraph selection over a persistent repository knowledge graph improve context precision and reduce usage-drop on ContextBench compared to fixed-depth BFS truncation (Graphify) and conventional retrieval?*
2. **RQ-B (End-to-End Cost & Task Success — RECOMMENDED):** *Does task-aware, dependency-preserving, token-budget-constrained context selection over a persistent repository knowledge graph reduce end-to-end success-adjusted inference cost (input + cache-read + output tokens and agent turns) while maintaining or improving issue-resolution rate on SWE-bench Lite/Verified and context precision/recall on ContextBench compared to native agent exploration, conventional RAG, and Graphify's fixed-depth retrieval?*
3. **RQ-C (Feedback Adaptation):** *Does incorporating trajectory-level evidence usefulness feedback into graph retrieval ranking reduce redundant exploration turns in multi-turn software engineering tasks?*

**Recommendation:** **RQ-B** is selected because it directly tests the core Pareto frontier (success-adjusted end-to-end cost vs. solve rate), incorporates process-level retrieval quality (ContextBench), and explicitly guards against the `arXiv:2607.12161` trap where naive token reduction increases total cost.

---

## 6. Experimental Feasibility: Benchmarks & Baselines

### 6.1 Benchmark Comparison

| Benchmark | Scale & Languages | License & Availability | Evaluation Harness | Suitability for GraphLox |
| :--- | :--- | :--- | :--- | :--- |
| **ContextBench** (`arXiv:2602.05892`) | 1,136 tasks, 66 repos, 8 languages; human-annotated gold contexts (file/block/line) | **Apache-2.0** (GitHub + HF) | Automated trajectory tracking (Precision, Recall, F1, Efficiency, Usage Drop) | **High (Primary for retrieval quality)** — directly measures context precision/recall and usage drop |
| **SWE-bench Lite / Verified** | 300 (Lite) / 500 (Verified) Python GitHub issues | Underlying repo licenses; HF datasets | Official Docker harness (`swebench.harness.run_evaluation`) | **High (Primary for end-to-end resolution & cost)** — gold standard for test-pass rate & cost/turn telemetry |
| **RepoBench** | Python & Java next-line/chunk completion | HF (`tianyang/repobench_python_v1.1`) | Completion EM / Edit Similarity | **Low–Medium (Secondary)** — single-turn completion only; does not test multi-turn agent trajectories |

### 6.2 Recommended Baselines

1. **Native Coding Agent:** Standard agent with `grep`/`read`/`list` tools (no KG).
2. **Conventional Retrieval:** Coding agent + BM25 / dense chunk RAG.
3. **Graphify Baseline:** Coding agent + upstream Graphify `query_graph` (fixed-depth BFS + post-hoc `char_budget`).
4. **GraphLox (Proposed):** Coding agent + task-aware, utility-per-token, dependency-preserving context optimizer.

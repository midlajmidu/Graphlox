# 28 — ADCO v1.2.1 Formal Research Specification

> **Algorithm Name:** **ADCO v1.2.1** (*Adaptive Dependency-aware Context Optimization, Version 1.2.1*)  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Date:** 2026-12-15  
> **Document Status:** **Revised Complete Specification (Resolving All 18 Findings from Audit 26 & Incorporating Phase 2.2 OOP Resolution — Not Implemented)**  
> **Predecessor Preservation:** Frozen **ADCO v1.1** ([15_adco_v1_1_specification.md](15_adco_v1_1_specification.md), [16_adco_v1_1_final_consistency_audit.md](16_adco_v1_1_final_consistency_audit.md)), canonical `src/graphlox/optimization/`, stored `Tier1Summary`/`Tier2Signature`/`Tier3FullCode` models, and all prior experimental results remain **100% unmodified**. ADCO v1.2.1 is specified as a versioned opt-in optimization algorithm (`algorithm_version="adco_v1_2_1"`).

---

## 1. Research Motivation

Post-acceptance empirical evaluation of frozen ADCO v1.1 ([24_post_acceptance_adco_investigation.md](24_post_acceptance_adco_investigation.md)) demonstrated that while ADCO v1.1 achieved `100%` strict budget compliance, `87.7%–100%` 1-hop mandatory dependency completeness, and `35.2%–38.5%` steady-state Turn-3 live KV prompt-cache hit rates, five interacting mechanisms degraded live single-turn edit performance on `ollama/qwen3:1.7b` relative to `bm25_flat`:
1. Mandatory `CONTAINS` closure over whole-file `MODULE` containers (`+593` tokens on `expansion.py`) and full-method `CLASS` skeletons (`+246` tokens on `ADCOObjectiveEvaluator`).
2. Symmetric `CONTAINS` transitions in fixed-seed PPR inflating `MODULE`/`CLASS` hub ranks (`ppr = 1.000` on 4/5 tasks) so containers hijacked the Tier-3 seed anchor on `5/5` tasks.
3. Tiny (~15-token) `IMPORT` leaf nodes with zero outgoing dependencies winning density greedy and capturing `100%` of Tier-3 slots on `3/5` tasks.
4. High Tier-2 signature fidelity (`eta(2) = 0.55–0.70`) making Tier-2 standalone density outscore Tier-3 standalone density even before mandatory dependencies, and unimplemented stubs wasting Tier-3 slots on `FEATURE` tasks.
5. Unreserved Two-Zone header/prefix tokens triggering post-ADCO `[PRIMARY_TARGET_DOWNGRADED]` cascades (`billing_T1`), plus in-band UDD-2 notices for prose local variables (`raw`, `self.max_delay`).

**ADCO v1.2.1** formalizes a unified, mathematically consistent, codebase-compatible resolution of all five mechanisms while preserving mandatory collaborator contracts under **Option A3 (Two-Regime Contract)** and incorporating GraphLox's verified Phase 2.2 opt-in conservative OOP dependency resolver.

---

## 2. Scope and Non-Goals

### In Scope
- Deterministic, training-free, agent-agnostic context selection over GraphLox's existing Python `CodeGraph` schema (`5` `RelationshipType` values, `9` `SymbolType` values).
- Strict Two-Regime mandatory dependency optimization (**Option A3**) with exact greedy/MILP equivalence on the strict feasible region.
- Two-Zone cache-aware session assembly with exact pre-optimization stale invalidation, Zone-1 token accounting, tentative `PREFIX_RESET`, and authoritative final `Tok(Render) <= B`.
- Leak-free, properly powered offline + live experimental protocol.

### Explicit Non-Goals
- Does **not** modify frozen ADCO v1.1 (`15`, `16`, `src/graphlox/optimization/`).
- Does **not** add `USES_TYPE` or `OVERRIDES` graph relationship types or migrate SQLite/JSON schemas.
- Does **not** introduce an LLM dependency inside requirement extraction, candidate scoring, or optimization.
- Does **not** claim superiority over `bm25_flat` or ADCO v1.1 prior to running the pre-registered unseen-repository evaluation (§27–§30).
- Does **not** claim a worst-case $(1 - 1/e)$ approximation bound under mandatory dependency constraints (which break downward-closedness).

---

## 3. Formal Notation

| Symbol | Type / Domain | Operational Definition |
|---|---|---|
| $G = (V, E, \tau_V, \tau_E, \phi_V, \phi_E)$ | Canonical `CodeGraph` | Nodes $V$ (`Symbol`), directed edges $E$ (`Relationship`), node types $\tau_V$, edge types $\tau_E$, metadata $\phi_V, \phi_E$. |
| $Q = (q_{\text{text}}, \mathcal{R}_{1.2}, \kappa, \mathcal{R}_{\text{explicit}}^{\text{user}})$ | Coding task | Prompt text, extracted requirements, task class $\kappa$, explicit caller-supplied constraints. |
| $B \in \mathbb{Z}_{>0}$ | Strict token budget | Hard upper bound on final rendered tokens: $\text{Tok}(\text{Render}(S, \tilde{E}_S)) \le B$. |
| $S: V \to \{0, 1, 2, 3\}$ | Active context state | Effective tier of every symbol across combined Zone 1 $\cup$ Zone 2 (`0`=excluded, `1`=T1 summary, `2`=T2 contract/signature, `3`=T3 full code). |
| $z_v \in \{0, 1, 2, 3\}$ | Fixed Zone-1 tier | Post-invalidation retained Tier of $v$ in Zone 1 ($z_v = 0$ for all $v$ under `FRESH_RENDER` or after `PREFIX_RESET`). |
| $x_{v,\ell} \in \{0, 1\}$ | Zone-2 decision variable | $1$ iff $v$ is emitted in Zone 2 at tier $\ell \in \mathcal{L}_{1.2}^+(v)$ with $\ell > z_v$. |
| $y_{v,\ell} \in \{0, 1\}$ | Effective active tier indicator | Linear function of $x$ and $z_v$ indicating whether $v$'s final active tier across Zone 1 $\cup$ Zone 2 equals $\ell$ (§23). |
| $S \oplus \mathcal{B}$ | Monotone upgrade operator | $(S \oplus \mathcal{B})(v) = \max(S(v), \mathcal{B}(v))\;\forall v \in V$. |
| $C_0 \subseteq V$ | Fixed initial seed set | Top-$k_0$ lexically ranked seeds ($k_0 = 10$ default) before dependency expansion; fixed across all selection rounds. |
| $C \subseteq V$ | Expanded candidate pool | $C_0$ plus bounded soft-damped expansion neighbors ($|C| \le K_{\max}$, default $100$). |
| $C_{\text{ext}} \subseteq V$ | Dependency-closed universe | $C \cup \bigcup_{v \in C \cap V_{\text{T3-elig}}} M_{1.2}(v)$ (§17.1). Shared identically by strict greedy and MILP. |
| $M_{1.2}(v)$ | 1-hop mandatory deps of $v$ | Contract-scoped 1-hop mandatory dependency set when $v$ is selected at Tier 3 (§13). |
| $\tilde{E}_C$ | Deduplicated edge lines | Unique canonical triples `(source_id, relation_type, target_id)` induced by $C_{\text{ext}} \cup V_{\text{zone1}}$ (§23). |
| $\Phi_{\text{anc}}(S) \in \{0, 1\}$ | Unified anchor predicate | `1` iff the task's required anchor (callable T3, `FEATURE` contract bundle, or $\varnothing$) is satisfied by $S$ (§15). |
| $B_{\text{work}}^{\text{mode}} \in \mathbb{Z}_{\ge 0}$ | Mode-aware working budget | Additive optimization budget after subtracting exact mode overhead and $\delta_{\text{BPE}}$ (§21). |

---

## 4. Actual GraphLox Graph Schema

ADCO v1.2.1 operates strictly over GraphLox's implemented schema (`src/graphlox/models/enums.py:8-45`):
- **Canonical `RelationshipType` (5 values — unchanged):**
  `CALLS`, `IMPORTS`, `INHERITS`, `CONTAINS`, `TESTS`.
  *(Neither `USES_TYPE` nor `OVERRIDES` exists as a graph edge type in v1.2.1.)*
- **Canonical `SymbolType` (9 values — unchanged):**
  `MODULE`, `CLASS`, `FUNCTION`, `METHOD`, `IMPORT`, `VARIABLE`, `ATTRIBUTE`, `TEST`, `UNKNOWN`.
- **Canonical `ResolutionStatus` (3 values):** `RESOLVED`, `PARTIAL`, `UNRESOLVED`.
- **Canonical `ConfidenceLevel` (3 values):** `EXTRACTED` (`1.0`), `INFERRED` (`0.75`), `AMBIGUOUS` (`0.35`).
- **Storage Invariant:** `Tier1Summary`, `Tier2Signature`, and `Tier3FullCode` stored in `CodeGraph`, `SQLiteGraphStore`, and `JSONGraphStore` are **read-only** for ADCO v1.2.1.

---

## 5. Symbol Partition (Complete Disjoint Partition of $V$)

Every node $v \in V$ belongs to **exactly one** of six disjoint structural sets defined directly over the nine actual `SymbolType` values:

1. $V_{\text{call}} = \{v \in V \mid \tau_V(v) \in \{\texttt{FUNCTION}, \texttt{METHOD}\}\}$ — production callables.
2. $V_{\text{test}} = \{v \in V \mid \tau_V(v) = \texttt{TEST}\}$ — `test_*` functions/methods (`python_parser.py:433-438`).
3. $V_{\text{type}} = \{v \in V \mid \tau_V(v) = \texttt{CLASS}\}$ — classes (including dataclasses, enums, ABCs, and nested classes).
4. $V_{\text{mod}} = \{v \in V \mid \tau_V(v) = \texttt{MODULE}\}$ — file/module containers.
5. $V_{\text{imp}} = \{v \in V \mid \tau_V(v) = \texttt{IMPORT}\}$ — import statements.
6. $V_{\text{data}} = \{v \in V \mid \tau_V(v) \in \{\texttt{VARIABLE}, \texttt{ATTRIBUTE}, \texttt{UNKNOWN}\}\}$, partitioned further into:
   - $V_{\text{var}} = \{v \mid \tau_V(v) = \texttt{VARIABLE}\}$ (module-level constants and Python 3.12 `type X = Y` aliases, `python_parser.py:637, 703`),
   - $V_{\text{attr}} = \{v \mid \tau_V(v) = \texttt{ATTRIBUTE}\}$ (class-level annotated fields, `python_parser.py:703`),
   - $V_{\text{unk}} = \{v \mid \tau_V(v) = \texttt{UNKNOWN}\}$.

**Verification:** $V_{\text{call}} \sqcup V_{\text{test}} \sqcup V_{\text{type}} \sqcup V_{\text{mod}} \sqcup V_{\text{imp}} \sqcup V_{\text{var}} \sqcup V_{\text{attr}} \sqcup V_{\text{unk}} = V$ (pairwise disjoint, exhaustive).

---

## 6. Tier Eligibility $\mathcal{L}_{1.2}(v)$

Let $V_{\text{stub}} = \{v \in V_{\text{call}} \cup V_{\text{test}} \mid \text{stub\_status}(v) = \texttt{CONFIRMED\_STUB}\}$ (§7). Define eligible tier domain $\mathcal{L}_{1.2}(v) \subseteq \{0, 1, 2, 3\}$ and positive tiers $\mathcal{L}_{1.2}^+(v) = \mathcal{L}_{1.2}(v) \setminus \{0\}$:

| Symbol Set | Eligible Tiers $\mathcal{L}_{1.2}(v)$ | Operational Justification |
|---|---|---|
| $V_{\text{call}} \setminus V_{\text{stub}}$ | $\{0, 1, 2, 3\}$ | Full body eligible for editing, bug fixing, refactoring, and body tracing. |
| $V_{\text{test}} \setminus V_{\text{stub}}$ | $\{0, 1, 2, 3\}$ | Full test body eligible when tests are relevant (especially `TEST` / `BUG_FIX`). |
| $V_{\text{type}}$ (`CLASS`) | $\{0, 1, 2, 3\}$ | Tier 2 renders compact class contract (§14); Tier 3 full class source eligible subject to span-containment ($x_{u,3} + x_{v,3} \le 1$ with child methods). |
| $V_{\text{mod}}$ (`MODULE`) | $\{0, 1, 2\}$ | Capped at Tier 2; module Tier 3 duplicates entire file and conflicts with every child span. |
| $V_{\text{var}}$ (`VARIABLE`) | $\{0, 1, 2, 3\}$ | Top-level constants and `type` aliases may carry critical literal tables (e.g., `TIER_DISCOUNTS`). |
| $V_{\text{imp}}$ (`IMPORT`) | $\{0, 1, 2\}$ | Prevents tiny ~15-token `import` lines from hijacking Tier-3 full-code slots. |
| $V_{\text{stub}}$ (confirmed stubs) | $\{0, 1, 2\}$ | Tier-2 signature already contains 100% of stub contract (`pass`/`...`/`NotImplementedError`). |
| $V_{\text{attr}}$ (`ATTRIBUTE`) | $\{0, 1, 2\}$ | Already included inside enclosing compact class Tier-2 contract (§14); capped at Tier 2 to prevent redundant Tier-3 selection. |
| $V_{\text{unk}}$ (`UNKNOWN`) | $\{0, 1, 2\}$ | Conservative policy: unknown symbols never trigger Tier-3 mandatory closure. |

Let $V_{\text{T3-elig}} = \{v \in V \mid 3 \in \mathcal{L}_{1.2}(v)\}$. Note: if a symbol lacks `Tier3FullCode.content` (`content is None`), $3$ is dynamically removed from $\mathcal{L}_{1.2}(v)$ for that snapshot so Tier-3 cannot be selected without source text.

---

## 7. Deterministic Stub Detection (`stub_status(v)`)

For every $v \in V_{\text{call}} \cup V_{\text{test}}$, define a 3-state deterministic AST classification `stub_status(v)` $\in \{\texttt{CONFIRMED\_STUB}, \texttt{CONFIRMED\_CONCRETE}, \texttt{INDETERMINATE}\}$:

1. **Unavailable Source (`Tier3FullCode` missing or `content is None`):**
   Return `INDETERMINATE`. Never falsely assert concrete or stub when source is absent; Tier-3 is already unavailable because `content is None`, and $v$ is excluded from callable Tier-3 anchoring.
2. **Parse `textwrap.dedent(Tier3FullCode.content)` with Python `ast.parse`:**
   Locate the top-level `FunctionDef` / `AsyncFunctionDef` node `fn`. If parsing fails, return `INDETERMINATE`.
3. **Strip optional leading docstring:** Let `stmts = fn.body[1:]` if `fn.body` begins with an `ast.Expr` whose value is a `str` `ast.Constant`, else `stmts = fn.body`.
4. **Decorator & Body Classification:**
   - **Rule S1 (`@overload`):** If `fn.decorator_list` contains `overload` or `typing.overload`, return `CONFIRMED_STUB`.
   - **Rule S2 (`@abstractmethod`):** If `fn.decorator_list` contains `abstractmethod` or `abc.abstractmethod` AND every statement in `stmts` is trivial (Rule S3), return `CONFIRMED_STUB`. If an `@abstractmethod` contains non-trivial concrete default logic (mixed abstract/concrete base method), return `CONFIRMED_CONCRETE` so callers inspecting the base body can retrieve it at Tier 3.
   - **Rule S3 (Trivial / Docstring-Only / Placeholder Body):** Return `CONFIRMED_STUB` iff `stmts` is empty (docstring-only body) OR every `s in stmts` is one of:
     - `ast.Pass`,
     - `ast.Expr` with `ast.Constant(value=Ellipsis)` (`...`), or
     - `ast.Raise` raising `NotImplementedError` (either `raise NotImplementedError` or `raise NotImplementedError(...)`).
   - Otherwise return `CONFIRMED_CONCRETE`. *(Legitimate one-liners like `return round(value, 2)` always return `CONFIRMED_CONCRETE`.)*

Only `CONFIRMED_STUB` enters $V_{\text{stub}}$.

---

## 8. Task Classification ($\kappa$)

Retains the exact five canonical `TaskKind` enum values (`src/graphlox/intelligence/expansion.py:24-31`):
`BUG_FIX`, `FEATURE`, `REFACTOR`, `TEST`, `EXPLAIN`.

The caller supplies `task_kind` explicitly (default `BUG_FIX`). No LLM classifier is invoked.

---

## 9. Deterministic Requirement Extraction ($\mathcal{R}_{1.2}$, Refined UDD-2)

Strictly deterministic, zero-LLM extractor building $\mathcal{R}_{1.2}$ over three partitioned tiers:

1. **Tier A — Explicit User Constraints ($\mathcal{R}_{\text{explicit}}^{\text{user}}$, $\omega_r = 1.0$, `is_explicit=True`):**
   - Caller-supplied `--constraint` / `explicit_constraints` arguments,
   - Repository-relative file paths (`_FILE_PATH_RE`),
   - Stack-trace frames (`_STACK_FRAME_RE`).
   - Any $r \in \mathcal{R}_{\text{explicit}}^{\text{user}} \setminus \mathcal{R}_{\text{match}}$ is emitted **in-band** (§26) and sets `all_explicit_requirements_resolved = False`.
2. **Tier B — Prompt-Extracted Code Mentions ($\mathcal{R}_{\text{mention}}$, $\omega_r = 1.0$ when matched):**
   - Backticked spans (`_BACKTICK_RE`), `CamelCase`, `snake_case`, and qualified names (`_CAMEL_OR_SNAKE_RE`) extracted from `q_text`.
   - If $\max_{v \in V} \text{match}(v, r) > 0$: enters $\mathcal{R}_{\text{match}}$ with $\omega_r = 1.0$.
   - If unmatched AND syntactically a prose local variable or instance attribute (`r.startswith("self.")` OR single lowercase identifier matching `^[a-z_][a-z0-9_]*$` without `.`): classified as `UNMATCHED_LOCAL_MENTION` and logged **out-of-band** in $\mathcal{X}$ (does NOT emit an in-band notice and does NOT set `all_explicit_requirements_resolved = False`).
   - If unmatched AND syntactically a qualified or PascalCase symbol reference (`ClassName.method`, `pkg.mod.fn`, or `CamelCase`): classified as `UNRESOLVED_QUALIFIED_MENTION` and handled strictly per §26's deterministic budget policy.
3. **Tier C — High-IDF Repository Keywords ($\omega_r = 0.5$, `is_explicit=False`):**
   - Top-$k$ non-stopword tokens ranked by repository IDF appearing in $\ge 1$ node label or docstring (unchanged from v1.1). Unmatched keywords remain out-of-band in $\mathcal{X}$.

Deduplication retains $\max(\omega_r)$ and promotes `is_explicit = True` if any duplicate originated in Tier A.

---

## 10. Lexical Relevance ($s_{\text{rel}}(v, Q)$)

Unchanged deterministic non-LLM lexical scoring (`src/graphlox/intelligence/lexical.py`):
- Indexes `qualified_name`, `name`, `relative_path`, `Tier1Summary`, and `Tier2Signature` (never full Tier-3 source).
- Combines normalized BM25 + character-trigram similarity + exact symbol/path match boost into $s_{\text{rel}}(v, Q) \in [0.0, 1.0]$.

---

## 11. Role-Aware Container-Damped Fixed-Seed PPR & Candidate Generation

### 11.1 Fixed Initial Seed Set $C_0$
Select top-$k_0$ symbols ($k_0 = 10$ default) with $s_{\text{rel}}(v, Q) > 0$ ordered deterministically by `(-s_rel(v, Q), canonical_symbol_id)`. $C_0$ is fixed prior to expansion and optimization.

### 11.2 Role-Aware Symmetric Transition Weights (Exact Alignment with `ppr.py`)
In GraphLox (`src/graphlox/intelligence/ppr.py:83-84`), each resolved edge $e = (u \to v)$ contributes both a forward and reverse transition in the PPR adjacency table. To eliminate `CONTAINS` hub pooling on `MODULE` and `CLASS` parents while preserving semantic traversal along `CALLS`, `INHERITS`, `IMPORTS`, `TESTS`, and downward `CONTAINS`:

For every non-`UNRESOLVED` edge $e = (u \to v)$ ($u \neq v$) with canonical task weight $w_{\text{task}}(e, \kappa) = \alpha_\kappa(\tau_E(e)) \cdot \text{conf\_scale}(\phi_E(e)) \cdot \text{conf}(e)$:
$$w_{\text{fwd}}(u \to v) = w_{\text{task}}(e, \kappa) \cdot \gamma_{\text{role}}(\tau_E(e), \tau_V(v))$$
$$w_{\text{rev}}(v \to u) = w_{\text{task}}(e, \kappa) \cdot \gamma_{\text{role}}(\tau_E(e), \tau_V(u))$$
where:
$$\gamma_{\text{role}}(\tau_E, \tau_{\text{dest}}) = \begin{cases} \gamma_{\text{mod}} & \text{if } \tau_E = \texttt{CONTAINS} \text{ and } \tau_{\text{dest}} = \texttt{MODULE} \quad (\text{initial prior } \gamma_{\text{mod}} = 0.15) \\ \gamma_{\text{cls}} & \text{if } \tau_E = \texttt{CONTAINS} \text{ and } \tau_{\text{dest}} = \texttt{CLASS} \quad (\text{initial prior } \gamma_{\text{cls}} = 0.35) \\ 1.0 & \text{otherwise} \end{cases}$$

Run deterministic power iteration (restart damping $d = 0.85$, `max_iter = 100`, `tol = 1e-8`, sorted node iteration, dangling-node teleportation to fixed $C_0$) and max-normalize to $s_{\text{dep}}^{1.2}(v \mid C_0, G, \kappa) \in [0, 1]$.
- Setting $\gamma_{\text{mod}} = \gamma_{\text{cls}} = 1.0$ recovers exact frozen ADCO v1.1 PPR.
- Because $C_0$ is fixed, $s_{\text{dep}}^{1.2}$ is static across greedy iterations (zero supermodular drift).

### 11.3 Soft-Damped Expansion
Unchanged from frozen ADCO v1.1 (`src/graphlox/intelligence/expansion.py`):
$\psi(u) = 1 / \log_2(2 + \deg(u))$, $\text{prio}(u \to w) = \psi(u) \cdot w_{\text{task}}(e, \kappa)$, unconditional 1-hop `INHERITS` traversal, top-$k_{\text{nbr}} = 15$ per frontier node, max hops $d_{\max} = 2$, capped at $|C| \le K_{\max} = 100$.

---

## 12. Conservative OOP Resolver Configuration (Phase 2.2 Integration)

ADCO v1.2.1 integrates GraphLox's verified Phase 2.2 opt-in conservative OOP resolver (`src/graphlox/graph/builder.py`, `src/graphlox/graph/oop_resolver.py`):
- **Default Graph Mode:** `enable_oop_resolution=False` remains the unchanged default for `build_code_graph` so all frozen ADCO v1.1 benchmarks remain bit-for-bit reproducible.
- **ADCO v1.2.1 Graph Mode:** ADCO v1.2.1 runs with `enable_oop_resolution=True` by specification, resolving `self.method()`, `self.<attr>.<method>()`, `self.base_method()`, `super().method()`, `cls.method()`, and `ClassName.method()` / `mod.ClassName.method()` as canonical `RelationshipType.CALLS` edges (`ConfidenceLevel.INFERRED`, `0.85–0.95`).
- **Experimental Control Rule:** Every comparison experiment MUST record `enable_oop_resolution` explicitly in run metadata. Primary ADCO v1.2.1 vs. baseline comparisons evaluate:
  1. **System-level comparison:** `adco_v1_2_1 (oop=True)` vs. `adco_v1_1 (oop=False)` vs. `bm25_flat` (measuring full system impact), AND
  2. **Graph-held-constant ablation (`A0_oop_control`):** `adco_v1_1 (oop=True)` vs. `adco_v1_2_1 (oop=True)` and `adco_v1_2_1 (oop=False)` (isolating optimizer gains from graph-resolver gains!).
- **Read-Only Overrides:** `find_method_overrides(graph)` may be queried for diagnostics/telemetry, never adding new graph edges.
- **Documented Static Limitations (Inherited from Phase 2.2):** Local-variable instance calls (`calc.calculate_total()`), chained attribute calls (`self.a.b.m()`), 2-arg `super(Cls, self).m()`, dynamic `setattr`/`getattr`, duck-typed runtime dispatch, and `USES_TYPE` annotation edges remain unresolved.

---

## 13. Mandatory Dependency Semantics — Option A3 (Two-Regime Contract)

### 13.1 Contract-Scoped 1-Hop Mandatory Dependency Set $M_{1.2}(v)$
For every Tier-3 eligible symbol $v \in V_{\text{T3-elig}}$:
$$M_{1.2}(v) = M_{\text{collab}}(v) \cup M_{\text{encl}}(v)$$
where:
1. **$M_{\text{collab}}(v)$ (Project-Local Collaborator Contracts):**
   All nodes $u \in V \setminus V_{\text{mod}}$ ($u \neq v$) connected by an outgoing edge $(v, u)$ with:
   - `relation_type` $\in \{\texttt{CALLS}, \texttt{INHERITS}\}$, AND
   - `resolution_status == ResolutionStatus.RESOLVED`, AND
   - `graph.has_symbol(u) == True`.
   *(Under `enable_oop_resolution=True`, this automatically includes conservatively resolved `self._attr.method()`, `self.base_method()`, `super().method()`, `cls.method()`, and `ClassName.method()` collaborator targets using strictly the canonical `CALLS` edge type!)*
2. **$M_{\text{encl}}(v)$ (Immediate Enclosing Class Contract Only):**
   The unique direct parent $u \in V_{\text{type}}$ (`SymbolType.CLASS` ONLY!) with incoming `CONTAINS` edge $(u, v)$ (`ResolutionStatus.RESOLVED`, $u \neq v$).
   - **Whole-file `MODULE` containers ($V_{\text{mod}}$) are EXCLUDED** because file path and qualified module name are already rendered in every block header.
   - **Nested-function parents (`FUNCTION`/`METHOD`) are EXCLUDED** (`L-01` resolution: enclosing functions cannot coexist at Tier 3 due to span containment and are not class contracts).
3. **Strict 1-Hop Non-Cascading Rule:** Selecting $v$ at Tier 3 requires $u \in M_{1.2}(v)$ at Tier $\ge 2$; selecting $u$ at Tier 2 NEVER triggers $M_{1.2}(u)$.

### 13.2 Two-Regime Semantics (Option A3)
ADCO v1.2.1 separates optimization into two strictly disjoint, explicitly tagged regimes:

1. **Regime 1 — `strict` (Primary Optimization Regime):**
   - **Hard Constraint:** For every $v \in C_{\text{ext}} \cap V_{\text{T3-elig}}$ and every $u \in M_{1.2}(v)$:
     $$y_{u,2} + y_{u,3} \ge y_{v,3}$$
   - Neither Tier-1 degradation nor mandatory omission is permitted during strict greedy or MILP solving.
   - Both strict greedy and strict MILP operate over the **exact same universe $C_{\text{ext}}$**, **exact same objective $F_{1.2}$**, and **exact same strict feasible set $\mathcal{F}_{\text{strict}}$**.
   - **Optimality Ratio Rule:** Strict greedy-vs-MILP ratios $F_{1.2}(S_{\text{greedy}})/F_{1.2}(S_{\text{MILP}}^{\text{free}})$ and $F_{1.2}(S_{\text{anchor}})/F_{1.2}(S_{\text{MILP}}^{\text{anc}})$ are computed **exclusively** on instances with `solver_regime == "strict"`.

2. **Regime 2 — `degraded_recovery` (Explicit Out-of-Oracle Infeasibility Recovery):**
   - **Exact Activation Condition:** Activated **if and only if** the task has a required Tier-3 callable anchor $v^*$ ($\Phi_{\text{anc}}$ is callable-type) AND its strict full Tier-2 bundle $\mathcal{B}_{\text{strict}}(v^*, 3)$ is **infeasible** in $B_{\text{work}}^{\text{mode}}$ (i.e., $\Delta c(\mathcal{B}_{\text{strict}}(v^*, 3) \mid S_{\text{zone1}}) > B_{\text{work}}^{\text{mode}}$), AND $(v^*, 3)$ standalone fits $B_{\text{work}}^{\text{mode}}$.
   - Never activated for non-anchor candidates, never activated when strict closure fits, and never mislabeled as `strict`.
   - Detailed recovery ladder specified in §18.

3. **Regime 3 — `bpe_fallback_degraded` (Post-Optimization BPE Safety Regime):**
   - Triggered ONLY if exact `Tok(Render(S, E_S)) > B` forces Steps 2, 3, or 6 of the authoritative BPE fallback (§22) to degrade or omit a mandatory dependency of a retained Tier-3 symbol.

### 13.3 Mandatory Result Metadata & Completeness Metrics
Every ADCO v1.2.1 result MUST report all five fields:
- `solver_regime` $\in \{\texttt{"strict"}, \texttt{"degraded\_recovery"}, \texttt{"bpe\_fallback\_degraded"}\}$,
- `tier2_complete_ratio` $= |\{(v, u) : S(v)=3, u \in M_{1.2}(v), S(u) \ge 2\}| / \max(1, |\{(v, u) : S(v)=3, u \in M_{1.2}(v)\}|)$ (`1.0` if no Tier-3 nodes have mandatory deps),
- `tier1_degraded_count` $= |\{(v, u) : S(v)=3, u \in M_{1.2}(v), S(u) = 1\}|$,
- `omitted_count` $= |\{(v, u) : S(v)=3, u \in M_{1.2}(v), S(u) = 0\}|$,
- `dependency_tier2_complete` $= (\texttt{tier1\_degraded\_count} == 0 \land \texttt{omitted\_count} == 0)$.

---

## 14. Compact Class Tier-2 Rendering (`render_compact_class_tier2`)

Resolves `H-04` without modifying `Tier2Signature.signature_text`, `Tier2Signature.class_header`, or any parser output used by frozen ADCO v1.1.

### 14.1 Non-Mutating Derivation Contract
Define a pure deterministic helper `render_compact_class_tier2(graph: CodeGraph, class_symbol_id: str) -> str` invoked **only** by ADCO v1.2.1 rendering & tokenization:
1. **Header & Bases:** Start with `tier2.class_header` (which preserves decorators such as `@dataclass(frozen=True)` and base classes `class Foo(Bar):`, `python_parser.py:567-569`).
2. **Class Docstring (First Paragraph Only):** If `Tier3FullCode.content` is available, parse class node via stdlib `ast.parse` and extract `ast.get_docstring(cls_node)`; if non-empty, take the first paragraph (split on `\n\n`, truncated deterministically to $\le 200$ chars) rendered as an indented triple-quoted docstring. If `Tier3FullCode.content` is `None`, omit docstring cleanly.
3. **Structural Attributes & `__init__` Signature:**
   - **Type-annotated class attributes:** Collect direct `SymbolType.ATTRIBUTE` children of `class_symbol_id` (sorted by `(span.start_line, symbol_id)`) using `attr.signature`.
   - **Unannotated simple class constants (e.g., `Enum` members or `MAX_RETRIES = 3`):** When `Tier3FullCode.content` is available, include top-level simple `ast.Assign` statements inside the class body whose target is a single `ast.Name` and whose value is a literal/constant/tuple/dict of $\le 80$ chars (capped at first 12 members for large `Enum`s, appending `# ... (+N more)`).
   - **`__init__` signature:** If `class_symbol_id` has a direct `__init__` method child, include its `Tier2Signature.signature_text` (header + parameter annotations + `...`, no body).
   - **Explicit Exclusions:** Do **NOT** include sibling method signatures (other than `__init__`), method bodies, or nested class bodies (nested classes appear as a single-line header `class NestedName: ...` only).
4. **Deterministic Behavior Across Python Class Kinds:**
   - *Ordinary classes:* header + docstring + annotated/simple class attrs + `__init__` sig.
   - *Dataclasses:* `@dataclass(...)` decorator + header + docstring + all annotated dataclass fields (+ `__init__` if custom).
   - *Enums:* `class MyEnum(Enum):` + docstring + up to 12 enum member constants.
   - *Abstract classes (ABCs):* `class Base(ABC):` + docstring + `@abstractmethod` signatures **only if** the class defines no `__init__` and has $\le 5$ `@abstractmethod` declarations (otherwise header + docstring + `# abstract methods: m1, m2, ...`).
   - *Nested classes:* Rendered identically when selected directly; referenced by 1-line header inside outer class.
   - *Type aliases (`type TokenStr = str`):* Stored as `SymbolType.VARIABLE` (`python_parser.py:637`); rendered by standard Tier-2 variable signature (unchanged).
5. **Tokenizer Cache-Key Isolation:**
   ADCO v1.2.1 token cache keys MUST include rendering profile tag: `tok_cache[(profile="v1_2_compact", content_hash, symbol_id, tier)]`, guaranteeing zero cache-key collision with ADCO v1.1's `tok_cache[(content_hash, tier)]`.

---

## 15. Unified Anchor Abstraction ($\Phi_{\text{anc}}(S)$)

Resolves `C-02`, `H-03`, and `M-01` across all five task categories.

### 15.1 Anchor Parameterization
- `tau_anchor` $\in (0, 1]$: minimum lexical relevance threshold required to assert a callable anchor (initial unvalidated prior `0.50`; MUST be calibrated strictly on `DEVELOPMENT_AND_CALIBRATION` repositories in §27, never claimed pre-validated).
- `k_feat` $\in \mathbb{Z}_{>0}$: maximum collaborator count in `FEATURE` contract bundle (initial prior `k_feat = 4`).
- `rho_feat` $\in (0, 1)$: maximum fraction of $B_{\text{work}}^{\text{mode}}$ allocable to `FEATURE` contract bundle (initial prior `rho_feat = 0.50`).

### 15.2 Deterministic Anchor Construction by Task Category

For a task $(Q, \kappa)$ over $C_0$:

1. **`BUG_FIX` and `REFACTOR`:**
   - Candidate callable set: $A_{\text{call}} = \{v \in C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}}) \mid s_{\text{rel}}(v, Q) \ge \tau_{\text{anchor}}\}$.
   - If $A_{\text{call}} \neq \emptyset$: select $v^* = \arg\min_{v \in A_{\text{call}}} (-s_{\text{rel}}(v, Q), -u_{1.2}(v, 3), v)$, yielding **Tier-3 Anchor** `ANCHOR_TIER3(v*, min_tier=3)`.
   - Else (e.g., class-level refactor with no qualifying callable): check $A_{\text{type}} = \{v \in C_0 \cap V_{\text{type}} \mid s_{\text{rel}}(v, Q) \ge \tau_{\text{anchor}}\}$. If non-empty and its strict Tier-3 bundle fits $B_{\text{work}}^{\text{mode}}$, select top $v^* \in A_{\text{type}}$ by $(-s_{\text{rel}}, -u_{1.2}(v, 3), v)$ as `ANCHOR_TIER3(v*, min_tier=3)`. Otherwise `ANCHOR_NONE`.

2. **`TEST`:**
   - Partition $V_{\text{call}}$ (production callables) from $V_{\text{test}}$ (`SymbolType.TEST`).
   - If $\mathcal{R}_{\text{explicit}}^{\text{user}}$ or matched code identifiers in $\mathcal{R}_{\text{match}}$ explicitly match a non-stub `SymbolType.TEST` symbol $v_t \in C_0 \cap (V_{\text{test}} \setminus V_{\text{stub}})$ with $s_{\text{rel}}(v_t, Q) \ge \tau_{\text{anchor}}$ (failing-test repair): select $v^* = v_t$ as `ANCHOR_TIER3(v*, min_tier=3)`.
   - Otherwise restrict $A_{\text{call}}$ strictly to production callables $C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ with $s_{\text{rel}} \ge \tau_{\text{anchor}}$; if non-empty select top $v^*$, else `ANCHOR_NONE`.

3. **`EXPLAIN` (Dependency Tracing / Comprehension):**
   - Require BOTH: (a) $v \in C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ matches at least one `FILE_PATH`, `STACK_FRAME`, `EXPLICIT_CONSTRAINT`, or `CODE_IDENTIFIER` requirement in $\mathcal{R}_{\text{match}}$ with $\text{match}(v, r) = 1.0$, AND (b) $s_{\text{rel}}(v, Q) \ge \tau_{\text{anchor}}$.
   - If non-empty: select top $v^*$ as `ANCHOR_TIER3(v*, min_tier=3)` (exposing internal call body for dependency tracing).
   - Otherwise (broad architecture question): `ANCHOR_NONE` (no forced Tier-3 anchor!).

4. **`FEATURE` (Formal `B_feat` Contract Anchor Bundle):**
   - **Subcase 4a (Existing Non-Stub Callable Modification):** If $\exists v \in C_0 \cap (V_{\text{call}} \setminus V_{\text{stub}})$ matching an explicit/code requirement with $s_{\text{rel}}(v, Q) \ge \tau_{\text{feat\_call}}$ (initial prior `0.65`, calibrated on dev split), select `ANCHOR_TIER3(v*, min_tier=3)`.
   - **Subcase 4b (New Method / Stub Implementation — Formal $\mathcal{B}_{\text{feat}}$):**
     Construct $\mathcal{B}_{\text{feat}}$ deterministically as an ordered set of `(symbol_id, min_tier=2)` pairs:
     1. *Enclosing class:* If a stub $v_{\text{stub}} \in C_0 \cap V_{\text{stub}}$ exists, take its `CLASS` parent $u_{\text{cls}} \in M_{\text{encl}}(v_{\text{stub}})$; else take top-ranked $u_{\text{cls}} \in C_0 \cap V_{\text{type}}$ with $s_{\text{rel}}(u_{\text{cls}}, Q) \ge \tau_{\text{anchor}}$ (if any). Add `(u_cls, 2)` first (deduplicated).
     2. *Collaborator contracts:* Collect $U_{\text{collab}} = \{w \in C \cap (V_{\text{call}} \cup V_{\text{type}}) \setminus (V_{\text{stub}} \cup \{u_{\text{cls}}\}) \mid w \text{ matches } r \in \mathcal{R}_{\text{match}} \text{ or } (u_{\text{cls}}, w) \in E_{\text{CALLS}} \cup E_{\text{INHERITS}}\}$, ordered deterministically by `(-s_rel(w, Q), -s_dep_1_2(w), w)`.
     3. *Bounded greedy packing into $\mathcal{B}_{\text{feat}}$:* Take `(u_cls, 2)` (if present) plus up to `k_feat` distinct items from $U_{\text{collab}}$ at Tier 2 in order, skipping any item already satisfied in Zone 1 ($z_w \ge 2$) for cost counting (still recorded in $\Phi_{\text{anc}}$) and stopping before cumulative Zone-2 token cost exceeds $\lfloor \rho_{\text{feat}} \cdot B_{\text{work}}^{\text{mode}} \rfloor$.
     4. If $\mathcal{B}_{\text{feat}}$ is empty (neither class nor collaborators fit or exist), fall back to `ANCHOR_NONE`; otherwise yield `ANCHOR_FEATURE(B_feat)`.

### 15.3 Unified Anchor Satisfaction Predicate $\Phi_{\text{anc}}(S)$
$$\Phi_{\text{anc}}(S) = \begin{cases} \mathbb{I}[S(v^*) = 3] & \text{if } \texttt{ANCHOR\_TIER3}(v^*, 3) \\ \mathbb{I}\big[\forall (u, 2) \in \mathcal{B}_{\text{feat}},\; S(u) \ge 2\big] & \text{if } \texttt{ANCHOR\_FEATURE}(\mathcal{B}_{\text{feat}}) \\ 1 & \text{if } \texttt{ANCHOR\_NONE} \end{cases}$$

---

## 16. Authoritative Objective & Bounded-Regret Selection

### 16.1 Authoritative Global Objective $F_{1.2}(S)$
$$F_{1.2}(S) = \sum_{v : S(v) > 0} u_{1.2}\big(v, S(v)\big) + w_{\text{cov}} \cdot \text{Cov}_{\text{match}}(S, \mathcal{R}_{1.2})$$
where for $\ell \in \mathcal{L}_{1.2}^+(v)$ (and $u_{1.2}(v, 0) = 0$):
$$u_{1.2}(v, \ell) = \eta_{1.2}(\ell, \kappa) \cdot p_{\text{conf}}(v) \cdot s_{\text{fresh}}(v) \cdot \Big(w_{\text{rel}}\, s_{\text{rel}}(v, Q) + w_{\text{dep}}\, s_{\text{dep}}^{1.2}(v \mid C_0, G, \kappa)\Big)$$
with $u_{1.2}(v, \ell) = 0$ for dependency-only nodes $v \in C_{\text{ext}} \setminus C$.

**Task-Conditioned Tier Fidelity Schedule $\eta_{1.2}(\ell, \kappa)$ (Initial Priors — Calibrated on Dev Split Only):**
- `BUG_FIX`: `(0.0, 0.15, 0.30, 1.00)`
- `REFACTOR`: `(0.0, 0.15, 0.30, 1.00)`
- `TEST`: `(0.0, 0.15, 0.35, 1.00)`
- `FEATURE`: `(0.0, 0.15, 0.40, 1.00)`
- `EXPLAIN`: `(0.0, 0.20, 0.45, 1.00)`

**Exact Marginal Gain (Zero Double-Counting):**
$$\Delta F_{1.2}(\mathcal{B} \mid S) = F_{1.2}(S \oplus \mathcal{B}) - F_{1.2}(S) \ge 0$$

### 16.2 Unified Bounded-Regret Decision Rule (Identical for Greedy & Paired MILP)
Given an unconstrained solution $S_{\text{free}}$ and an anchor-constrained solution $S_{\text{anc}}$ (when an anchor exists and is feasible in $\mathcal{F}_{\text{strict}}$):
$$S^* = \begin{cases} S_{\text{anc}} & \text{if } \Phi_{\text{anc}}(S_{\text{free}}) = 0 \;\land\; S_{\text{anc}} \text{ is feasible} \;\land\; F_{1.2}(S_{\text{anc}}) \ge \lambda_{\text{anchor}} \cdot F_{1.2}(S_{\text{free}}) \\ \arg\max_{S \in \{S_{\text{free}}, S_{\text{anc}}\}} F_{1.2}(S) & \text{otherwise (tie-break: prefer } S_{\text{anc}} \text{ if } \Phi_{\text{anc}}(S_{\text{anc}}) = 1\text{)} \end{cases}$$
Default $\lambda_{\text{anchor}} = 0.85$ (ablated over $\{0.75, 0.85, 0.95, 1.00\}$; $\lambda_{\text{anchor}} = 1.00$ recovers pure objective maximization).

---

## 17. Strict Optimization (Regime 1)

### 17.1 Closed Candidate Universe $C_{\text{ext}}$
Before running EITHER strict greedy OR strict MILP:
$$C_{\text{ext}} = C \cup \bigcup_{v \in C \cap V_{\text{T3-elig}}} M_{1.2}(v)$$
Ordered deterministically by canonical `symbol_id`. Nodes in $C_{\text{ext}} \setminus C$ have $u_{1.2}(v, \ell) = 0$ and $\text{match}(v, r) = 0$ (no recursive 2-hop expansion!).

### 17.2 Strict Bundle Feasibility Check
From active state $S$ (initialized at retained Zone-1 state $S_{\text{zone1}}$, where $S_{\text{zone1}}(v) = z_v$), candidate move $(v, \ell)$ with $v \in C_{\text{ext}}$, $\ell \in \mathcal{L}_{1.2}^+(v)$, $\ell > S(v)$ constructs:
- If $\ell \in \{1, 2\}$: $\mathcal{B} = \{(v, \ell)\}$.
- If $\ell = 3$: $\mathcal{B} = \{(v, 3)\} \cup \{(u, 2) \mid u \in M_{1.2}(v),\; S(u) < 2\}$.

$\mathcal{B}$ is **strictly feasible** iff:
1. No span-containment conflict in $S \oplus \mathcal{B}$ ($x_{a,3} + x_{b,3} \le 1\;\forall (a,b) \in E_{\text{contained}}$), AND
2. Incremental Zone-2 + supersession + deduplicated edge token cost $\Delta c_{\text{mode}}(\mathcal{B} \mid S) \le B_{\text{work}}^{\text{mode}} - T_{\text{z2,used}}(S)$.

No Tier-1 degradation or omission is ever performed inside strict optimization.

---

## 18. Degraded Recovery Regime (Regime 2 — Out-of-Oracle)

**Activation Condition:** Entered **iff** anchor is `ANCHOR_TIER3(v*, 3)` AND $\mathcal{B}_{\text{strict}}(v^*, 3)$ is **infeasible** in $B_{\text{work}}^{\text{mode}}$ AND standalone $\{(v^*, 3)\}$ has $\Delta c_{\text{mode}}(\{(v^*, 3)\} \mid S_{\text{zone1}}) \le B_{\text{work}}^{\text{mode}} - \text{EdgeTokens}(S_{\text{zone1}})$ with no span conflict with retained Zone-1 Tier-3 blocks.

**Deterministic Degradation Ladder for $\mathcal{B}_{\text{rec}}(v^*, 3)$:**
1. **Level 1 (Enclosing-Class Pointer Downgrade):** If $u_{\text{encl}} \in M_{\text{encl}}(v^*)$ has $z_{u_{\text{encl}}} < 2$, downgrade $u_{\text{encl}}$ from `T2 -> T1` while keeping 100% of $M_{\text{collab}}(v^*)$ at Tier 2. Reserve notice cost `Tok("[DEPENDENCY_DEGRADED: ...]")`. Accept if total $\le B_{\text{work}}^{\text{mode}}$.
2. **Level 2 (Collaborator Pointer Downgrade, Reverse $s_{\text{dep}}^{1.2}$):** Sort non-Zone-1 $u \in M_{\text{collab}}(v^*)$ by ascending `(s_dep_1_2(u), u)` and downgrade `T2 -> T1` one by one (reserving each degradation notice token cost) until total $\le B_{\text{work}}^{\text{mode}}$.
3. **Level 3 (Maximal Feasible Collaborator Subset + Explicit Omission):** Start with $\{(v^*, 3)\}$ plus all mandatory deps already in Zone 1, then greedily add remaining $u \in M_{1.2}(v^*)$ (collaborators first, then enclosing class; descending `(s_dep_1_2(u), u)`) at Tier 2 (or Tier 1 if Tier 2 doesn't fit), reserving exact in-band `[DEPENDENCY_OMITTED: v* -> u (budget)]` notice tokens for every omitted $u$. If even $(v^*, 3)$ + omission notices exceed $B_{\text{work}}^{\text{mode}}$, abort recovery and return `S_free` under `solver_regime = "strict"` (v* remains at Tier $\le 2$).
4. **Remaining Budget Fill:** After placing $\mathcal{B}_{\text{rec}}(v^*, 3)$, fill remaining $B_{\text{work}}^{\text{mode}}$ using **strict** moves only (non-anchors may NEVER degrade or omit dependencies!).
5. **Bounded-Regret Check & Labeling:** Compare $S_{\text{rec}}$ vs. $S_{\text{free}}$ using §16.2 (`F(S_rec) >= lambda_anchor * F(S_free)`). If $S_{\text{rec}}$ is chosen, set `solver_regime = "degraded_recovery"`, `dependency_tier2_complete = False`, and emit all exact degradation/omission notices in-band.

---

## 19. Deterministic Greedy Algorithm Pseudocode

```text
ALGORITHM ADCO_v1_2_1_Select(G, Q, B, mode, session_state, hash_provider):
  1. Reconcile Zone-1 state (Section 20):
     (retained_z1, z_map, session_notices, tentative_reset, epoch, turn)
         <- PreOptimizeTwoZoneReconcile(G, mode, session_state, hash_provider, B)
  2. Compute exact mode overhead c_overhead and B_work^mode (Section 21).
     If B_work^mode == 0:
         return FinalAssemblyAndBPEFallback(retained_z1, {}, B, ...)
  3. Build C_0, damped PPR s_dep^1.2, expanded C, and closed C_ext (Sections 11, 17.1).
  4. Determine anchor specification A_spec (Section 15.2).
  5. Pass A (Strict Free):
     S_free <- StrictGreedyFill(G, C_ext, z_map, seed_bundle={}, notice_reserve=0, B_work^mode)
  6. Pass B (Strict Anchored):
     S_anc <- None; regime <- "strict"
     if A_spec is ANCHOR_TIER3(v*, 3):
         B_anc <- StrictBundle(v*, 3, state=z_map)
         if StrictFeasible(B_anc, z_map, B_work^mode - EdgeTokens(z_map)):
             S_anc <- StrictGreedyFill(G, C_ext, z_map, seed_bundle=B_anc, notice_reserve=0, B_work^mode)
         else:
             (B_rec, rec_notice_toks) <- DegradedRecoveryBundle(v*, 3, z_map, B_work^mode)   # Section 18
             if B_rec is not None:
                 S_anc <- StrictGreedyFill(G, C_ext, z_map, seed_bundle=B_rec, notice_reserve=rec_notice_toks, B_work^mode)
                 regime <- "degraded_recovery"
     elif A_spec is ANCHOR_FEATURE(B_feat):
         if StrictFeasible(B_feat, z_map, B_work^mode - EdgeTokens(z_map)):
             S_anc <- StrictGreedyFill(G, C_ext, z_map, seed_bundle=B_feat, notice_reserve=0, B_work^mode)
  7. Bounded-Regret Selection (Section 16.2):
     S_chosen <- ApplyBoundedRegret(S_free, S_anc, Phi_anc, lambda_anchor)
     final_regime <- regime if (S_chosen is S_anc) else "strict"
  8. Authoritative Assembly + Exact BPE Fallback (Section 22):
     return FinalAssemblyAndBPEFallback(retained_z1, S_chosen, final_regime, B, ...)

SUBROUTINE StrictGreedyFill(G, C_ext, z_map, seed_bundle, notice_reserve, B_work):
  S <- z_map oplus seed_bundle
  used <- EdgeTokens(z_map) + DeltaCost(seed_bundle | z_map) + notice_reserve
  while True:
      rem <- B_work - used
      if rem <= 0: break
      best <- None
      for v in sorted(C_ext):
          for ell in L_1_2^+(v) with ell > S[v]:
              B_cand <- StrictBundle(v, ell, S)
              if not StrictFeasible(B_cand, S, rem): continue
              dF <- F_1_2(S oplus B_cand) - F_1_2(S)
              dc <- DeltaCost(B_cand | S)
              if dF <= 0 or dc <= 0 or (dF / dc) < epsilon_util: continue
              key <- (-dF / dc, -dF, dc, v, ell)   # Minimize key deterministically
              if best is None or key < best.key: best <- (key, B_cand, dc)
      if best is None: break
      S <- S oplus best.B_cand
      used <- used + best.dc
  return S
```

**Termination & Complexity:** Each iteration raises $\sum_{v \in C_{\text{ext}}} S(v) \le 3|C_{\text{ext}}|$ by $\ge 1$, guaranteeing deterministic termination in $\le 3|C_{\text{ext}}|$ rounds, $O(K \cdot |C_{\text{ext}}| \cdot 3 \cdot \bar{d}_{\text{mand}})$ time per selection pass plus one $O(B)$ final BPE render check.

---

## 20. Two-Zone Session Assembly (Exact 13-Step Execution Order)

Resolves `H-05` and `M-04` in exact alignment with `assembly/session.py`, `assembly/budget.py`, and UDD-1 (`Generation != Model Delivery`):

1. **Load persisted session state** (recover corrupt JSON cleanly via `restore_or_reset_session_state`). If `prev_state.delivered_to_model == False`, treat prior Zone-1 blocks as empty `()`. If `prev_state.repo_id != graph.repo_id`, mark tentative `PREFIX_RESET` (`reason="repository_changed"`).
2. **Verify source freshness** of every candidate and every prior Zone-1 block via injected `SourceHashProvider` (no disk I/O inside assembly; fail-closed exclusion of `STALE`, `MISSING_SOURCE`, `VERIFICATION_FAILED`).
3. **Evict stale / deleted blocks from Zone 1** *before* evaluating any reset threshold (`_check_zone1_block_validity`).
4. **Reconcile removals and session notices:** collect exact deterministic `[STALE_EVIDENCE_INVALIDATED: ...]`, `[EVIDENCE_REMOVED: ...]`, and repo-change notices.
5. **Compute exact rendered Zone-1 prefix token count:**
   $$T_{\text{zone1}} = \begin{cases} 0 & \text{if } \texttt{retained\_blocks} = \emptyset \\ \text{Tok}\big(\text{RenderZone1}(\texttt{retained\_blocks})\big) & \text{otherwise} \end{cases}$$
   *(Measures exact rendered `# Zone 1: Stable Context Prefix` header + all `\n---\n` separators + all retained block contents — NEVER `sum(b.token_cost)`!)*
6. **Evaluate `PREFIX_RESET` threshold (`UDD-1.7-C`):**
   Let $c_{\text{fixed}} = c_{\text{banner}} + c_{\text{zone2\_hdr}} + c_{\text{session\_notices}} + c_{\text{explicit\_unres}} + c_{\text{sep\_overhead}}$.
   Trigger tentative `PREFIX_RESET` (`reason="prefix_overflow"`) iff `retained_blocks` is non-empty AND:
   $$T_{\text{zone1}} + c_{\text{fixed}} > \theta_{\text{reset}} \cdot B \qquad (\text{default } \theta_{\text{reset}} = 0.75)$$
7. **Construct tentative reset state (if triggered):** Set `retained_blocks = ()`, `z_map = {}`, `T_zone1 = 0`, `tentative_epoch = prev_epoch + 1`, append `[PREFIX_RESET: epoch=tentative_epoch (prefix_overflow)]`, and **DO NOT mutate or write persisted `SessionAssemblyState`**!
8. **Calculate mode-aware working budget $B_{\text{work}}^{\text{mode}}$** (§21).
9. **Run strict ADCO v1.2.1 selection** (§17) over $B_{\text{work}}^{\text{mode}}$.
10. **Run degraded recovery (§18) ONLY if authorized** by Option A3 activation condition.
11. **Assemble combined context** in canonical `UDD-1.7-B` order (`1. Banner -> 2. Zone 1 -> 3. Turn notices -> 4. Zone 2 + Preserved Dependencies`).
12. **Run exact authoritative BPE token validation** (`Tok(Render) <= B`) and §22 fallback cascade if needed.
13. **Persist updated `SessionAssemblyState` ONLY after explicit `acknowledge_delivery`** (`context_hash` verified). On crash, retry, or non-delivery without acknowledgement, persisted `SessionAssemblyState` remains untouched at its previous acknowledged epoch/turn.

---

## 21. Complete Mode-Aware Token Accounting (Zero Double Subtraction)

### 21.1 Exact Mode Overhead $c_{\text{overhead}}(\text{mode}, \tau)$
Compute the **exact rendered token cost of the empty-Zone-2 frame** directly via the real renderer:
$$c_{\text{frame}}(\text{mode}, \tau) = \text{Tok}\Big(\text{RenderFrame}\big(\text{banner}(\text{mode}),\; \texttt{retained\_blocks},\; \texttt{session\_notices},\; \mathcal{R}_{\text{explicit,unres}}^{\text{user}}\big)\Big)$$
Plus deterministic conditional Zone-2 structural reserve (added once, only when `retained_blocks` or Zone 2 is non-empty):
$$c_{\text{z2\_struct}}(\text{mode}, \tau) = \mathbb{I}[\text{mode}=\texttt{TWO\_ZONE}] \cdot \text{Tok}\big(\texttt{"\n---\n# Zone 2: Turn "} \tau \texttt{" Context Delta"}\big) + \mathbb{I}[\texttt{include\_edges}] \cdot \text{Tok}\big(\texttt{"\n---\n# Preserved Dependencies\n"}\big)$$
Total mode overhead:
$$c_{\text{overhead}}(\text{mode}, \tau) = c_{\text{frame}}(\text{mode}, \tau) + c_{\text{z2\_struct}}(\text{mode}, \tau)$$

### 21.2 Mode-Aware Working Budget (Relation to Frozen v1.1)
In frozen v1.1, $B_{\text{work}}^{1.1} = \max(0, B - c_{\text{header}} - \lceil 0.02 B \rceil)$ assumed `FRESH_RENDER`. In ADCO v1.2.1:
$$B_{\text{work}}^{\text{mode}} = \max\!\Big(0,\; B - c_{\text{overhead}}(\text{mode}, \tau) - \delta_{\text{BPE}}\Big), \qquad \delta_{\text{BPE}} = \lceil 0.02\, B \rceil$$
- Under `FRESH_RENDER` with `retained_blocks = ()` and `session_notices = ()`, $c_{\text{overhead}}$ reduces cleanly to `Tok(FreshBanner + unresolved_explicit)` + edge header reserve (never subtracting `c_header` twice!).
- Per-block Zone-2 cost for selecting $(v, \ell)$ with $\ell > z_v$ includes its `\n---\n` separator AND (when $z_v > 0$) its exact supersession line token cost:
  $$c_{\text{block}}^{\text{z2}}(v, \ell \mid z_v) = \text{tok\_cache}_{1.2}(v, \ell) + \text{Tok}(\texttt{"\n---\n"}) + \mathbb{I}[z_v > 0] \cdot \text{Tok}\big(\texttt{f"[SUPERSEDES: {blk\_id} (tier {z\_v} -> tier {ell})]\n"}\big)$$
- Unchanged retained Zone-1 blocks ($x_{v,\ell} = 0$) incur **zero** Zone-2 cost (already paid inside $c_{\text{frame}}$!).

---

## 22. Exact Authoritative BPE Fallback Cascade (`Tok(Render) <= B` for All $B \ge 1$)

Because BPE merges across block boundaries can deviate slightly from additive costs, final `Tok(Render(S, E_S)) <= B` is the **sole authoritative enforcement invariant**:

If `Tok(Render(S, E_S)) > B`, execute strictly in order, re-measuring exact `Tok(Render)` after each step:
1. Drop lowest-density **optional** Zone-2 node (not anchor, not in $M_{1.2}(w)$ for any active Tier-3 $w$).
2. Downgrade lowest-density non-seed **enclosing-class** mandatory dep in Zone 2 `T2 -> T1` (`[DEPENDENCY_DEGRADED]`; sets `solver_regime = "bpe_fallback_degraded"`).
3. Downgrade lowest-density non-seed **collaborator** mandatory dep in Zone 2 `T2 -> T1` (`[DEPENDENCY_DEGRADED]`; sets `solver_regime = "bpe_fallback_degraded"`).
4. Downgrade lowest-density non-anchor Zone-2 Tier-3 node `T3 -> T2` (releasing its no-longer-mandatory deps to optional).
5. Downgrade anchor $v^*$ `T3 -> T2` (`[PRIMARY_TARGET_DOWNGRADED: v*]`).
6. Drop lowest-density Zone-2 Tier-1 dep pointer (logging `[DEPENDENCY_OMITTED]`, setting `solver_regime = "bpe_fallback_degraded"`, `dependency_tier2_complete = False`), else drop lowest-density remaining Zone-2 node.
7. **Post-Trim Zone-1 Overflow Reset (Two-Zone Only):** If Zone 2 is empty and `Tok(Render) > B` with non-empty Zone 1, execute tentative `PREFIX_RESET` (`retained_blocks = ()`, increment epoch) and re-run Steps 1–6 on Turn $\tau$'s selection.
8. **Tiny Budget Termination ($B$ smaller than banner/notices):** Suppress advisory notices; if still $> B$, emit `[BUDGET_TOO_SMALL]` iff `Tok("[BUDGET_TOO_SMALL]") <= B` (`6` tokens under `cl100k_base`), else emit `""` (`0` tokens $\le B$).

**Guarantee:** `Tok(Render(S, E_S)) <= B` holds unconditionally for every $B \in \mathbb{Z}_{>0}$, including $B = 1$.

---

## 23. Complete Corrected Two-Zone Linearized MILP Formulation

Over closed universe $C_{\text{ext}}$ ($|C_{\text{ext}}| \le 150$), retained Zone-1 nodes $V_{\text{zone1}}$ with fixed tiers $z_v \in \{0, 1, 2, 3\}$ (for $v \notin V_{\text{zone1}}$, $z_v = 0$), and deduplicated canonical induced edge lines $\tilde{E}_C = \{(u, \tau_E, w)\}$ over $U = C_{\text{ext}} \cup V_{\text{zone1}}$:

### Variables
- $x_{v,\ell} \in \{0, 1\}$ for $v \in C_{\text{ext}}$ and $\ell \in \mathcal{L}_{1.2}^+(v)$ with $\ell > z_v$ (binary Zone-2 selection/upgrade variables; $x_{v,3} \equiv 0$ for $v \notin V_{\text{T3-elig}}$).
- **Linear effective active-tier expressions $y_{v,\ell}$** (no extra binary variables; $y_{v,\ell} \in \{0, 1\}$ automatically):
  $$y_{v,\ell} = \begin{cases} x_{v,\ell} & \text{if } \ell > z_v \text{ and } v \in C_{\text{ext}} \\ 1 - \sum_{\ell' \in \mathcal{L}_{1.2}^+(v),\, \ell' > z_v} x_{v,\ell'} & \text{if } \ell = z_v > 0 \\ 0 & \text{otherwise} \end{cases}$$
  *(Check: For any $v$ with $z_v > 0$, if upgraded to $\ell^* > z_v$, $x_{v,\ell^*}=1 \implies y_{v,\ell^*}=1$ and $y_{v,z_v}=0$ — exact tier replacement with zero double-counting!)*
- $p_{r,v,\ell} \in [0, 1]$ for $r \in \mathcal{R}_{\text{match}},\, v \in U,\, \ell \in \mathcal{L}_{1.2}^+(v)$.
- $q_e \in [0, 1]$ for each deduplicated canonical edge line $e = (u, \tau_E, w) \in \tilde{E}_C$.

### Objective
$$\max_{x, p, q} \quad \sum_{v \in U} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} u_{1.2}(v, \ell)\, y_{v,\ell} + \frac{w_{\text{cov}}}{\sum_{r \in \mathcal{R}_{\text{match}}} \omega_r} \sum_{r \in \mathcal{R}_{\text{match}}} \omega_r \sum_{v \in U} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} \eta_{1.2}(\ell, \kappa)\,\text{match}(v, r)\, p_{r,v,\ell}$$

### Constraints
1. **Zone-2 tier exclusivity:** $\sum_{\ell \in \mathcal{L}_{1.2}^+(v),\, \ell > z_v} x_{v,\ell} \le 1 \quad \forall v \in C_{\text{ext}}$.
2. **Exact $\max$-coverage linearization:**
   $$\sum_{v \in U} \sum_{\ell \in \mathcal{L}_{1.2}^+(v)} p_{r,v,\ell} \le 1 \quad \forall r \in \mathcal{R}_{\text{match}}, \qquad p_{r,v,\ell} \le y_{v,\ell} \quad \forall r, v, \ell$$
   *(Exactness proof: identical to Audit 16 §6 — non-selected $(v,\ell)$ have $p=0$, total mass $\le 1$, strictly positive objective weight places mass $1$ on $\arg\max$ selected $(v,\ell)$.)*
3. **Strict 1-hop mandatory dependency closure (combined Zone 1 $\cup$ Zone 2):**
   $$y_{u,2} + y_{u,3} \ge y_{v,3} \qquad \forall v \in C_{\text{ext}} \cap V_{\text{T3-elig}},\; \forall u \in M_{1.2}(v)$$
   *(If $z_u \ge 2$ in Zone 1, then $y_{u,2} + y_{u,3} = 1$ identically at zero Zone-2 cost!)*
4. **Hard span-containment deduplication:**
   $$y_{u,3} + y_{v,3} \le 1 \qquad \forall (v, u) \in E_{\text{contained}} \cap (U \times U)$$
5. **Deduplicated induced edge indicators (including cross-zone Zone 1 $\leftrightarrow$ Zone 2 edges):**
   $$q_e \ge \sum_{\ell \in \mathcal{L}_{1.2}^+(u)} y_{u,\ell} + \sum_{\ell \in \mathcal{L}_{1.2}^+(w)} y_{w,\ell} - 1 \qquad \forall e = (u, \tau_E, w) \in \tilde{E}_C$$
6. **Mode-aware additive linearized token budget (zero double-counting of Zone 1 or headers):**
   $$\sum_{v \in C_{\text{ext}}} \sum_{\ell \in \mathcal{L}_{1.2}^+(v),\, \ell > z_v} c_{\text{block}}^{\text{z2}}(v, \ell \mid z_v)\, x_{v,\ell} + \sum_{e \in \tilde{E}_C} c_{\text{edge}}(e)\, q_e \le B_{\text{work}}^{\text{mode}}$$
7. **Anchor constraint (included ONLY in $S_{\text{MILP}}^{\text{anc}}$):**
   - `ANCHOR_TIER3(v*, 3)`: $y_{v^*,3} = 1$.
   - `ANCHOR_FEATURE(B_feat)`: $y_{u,2} + y_{u,3} \ge 1\;\forall (u, 2) \in \mathcal{B}_{\text{feat}}$.

### Additive Model vs. Exact BPE Rendering Distinction
This MILP is **exact for the additive block+supersession+deduplicated-edge token model** under $B_{\text{work}}^{\text{mode}}$. It is **not** exact at the BPE cross-block merge level; every MILP solution still passes through §22's authoritative `Tok(Render) <= B` verification.

---

## 24. Paired MILP Oracle Evaluation

For every `strict` instance ($|C_{\text{ext}}| \le 150$), solve BOTH:
1. $S_{\text{MILP}}^{\text{free}}$ (Constraints 1–6 only), and
2. $S_{\text{MILP}}^{\text{anc}}$ (Constraints 1–7, when an anchor exists).

Apply the **exact §16.2 bounded-regret rule** to $(S_{\text{MILP}}^{\text{free}}, S_{\text{MILP}}^{\text{anc}})$ to obtain $S_{\text{MILP}}^*$. Report three distinct metrics:
- **Unconstrained optimality ratio:** $F_{1.2}(S_{\text{free}}) / F_{1.2}(S_{\text{MILP}}^{\text{free}})$,
- **Anchored optimality ratio:** $F_{1.2}(S_{\text{anc}}) / F_{1.2}(S_{\text{MILP}}^{\text{anc}})$ (when $S_{\text{MILP}}^{\text{anc}}$ is feasible),
- **Final decision alignment:** whether greedy and paired MILP make the same free-vs-anchored choice.

---

## 25. Adaptive Expansion Stopping Criteria

Retains frozen v1.1 stopping criteria (`15` §5.2) with v1.2.1 consistency:
1. **Coverage Sufficiency & Structural Closure:** $\text{Cov}_{\text{match}}(S_t, \mathcal{R}_{1.2}) \ge \gamma_{\text{cov}}$ (`0.90`), zero unresolved mandatory dependencies (`dependency_tier2_complete == True`), AND $\exists v \in V_{\text{call}}$ with $S_t(v) = 3$ (prevents docs/tests/imports from stopping expansion prematurely).
2. **Marginal Utility Floor:** $\max_{\mathcal{B}} \Delta F_{1.2}(\mathcal{B} \mid S_t) / \Delta c(\mathcal{B} \mid S_t) < \epsilon_{\text{util}}$ (`1e-5`).
3. **Budget Exhaustion:** remaining working budget smaller than minimum feasible move cost.
4. **Iteration / Depth Cap:** $t \ge T_{\max}$ (`4`) or hop depth $\ge d_{\max}$ (`3`).

---

## 26. Unresolved Requirement Notices & Deterministic Budget Policy

Resolves `L-02` completely:

| Requirement Class | In-Band Format | Objective Coverage | Priority & Budget Rule |
|---|---|---|---|
| `EXPLICIT_CONSTRAINT` / `FILE_PATH` / `STACK_FRAME` unmatched ($\mathcal{R}_{\text{explicit}}^{\text{user}} \setminus \mathcal{R}_{\text{match}}$) | `[UNRESOLVED_EXPLICIT_REQUIREMENT: <text> (not found in graph)]` | Excluded from $\text{Cov}_{\text{match}}$; included in denominator of $\text{Cov}_{\text{total}}$; sets `all_explicit_requirements_resolved = False`. | **Mandatory in-band** (pre-reserved inside $c_{\text{frame}}$; dropped ONLY in Step 8 tiny-budget fallback when even header+notices exceed $B$). |
| `UNRESOLVED_QUALIFIED_MENTION` (unmatched `Class.method` / `CamelCase` from prose) | `[UNRESOLVED_SYMBOL_MENTION: <text>]` | Logged in `unresolved_mentions` metadata; excluded from $\text{Cov}_{\text{match}}$. | **Advisory bounded notice:** emitted in-band **iff** total mention-notice tokens $\le \min(40,\, \lfloor 0.05 B \rfloor)$ AND remaining post-selection headroom satisfies `Tok(Render) <= B`; otherwise logged out-of-band in $\mathcal{X}$. |
| `UNMATCHED_LOCAL_MENTION` (`raw`, `self.x`) & `KEYWORD` | None (out-of-band in $\mathcal{X}$ only) | Excluded from $\text{Cov}_{\text{match}}$; included in $\text{Cov}_{\text{total}}$ for keywords. | **Strictly out-of-band** (`0` in-band tokens). |

---

## 27. Leak-Free Evaluation Datasets & Acquisition Protocol

Resolves `C-04` completely:

1. **`DEVELOPMENT_AND_CALIBRATION` Split (NEVER in Held-Out Primary Test Set):**
   - `sample_repo`, `billing_demo`, `taskflow_repo`, `graphlox_repo`, `inventory_repo` (all 5 previously inspected repositories!).
   - Used exclusively for unit regression, hyperparameter calibration of $(\eta_{1.2}, \gamma_{\text{mod}}, \gamma_{\text{cls}}, \tau_{\text{anchor}}, \tau_{\text{feat\_call}}, \lambda_{\text{anchor}})$, and debugging.
2. **`HELD_OUT_PRIMARY_TEST` Split (**Pending External Prerequisite — Not Yet Acquired**):**
   - Must contain **ZERO** repositories from `DEVELOPMENT_AND_CALIBRATION`.
   - Target size: **$N \ge 75$ multi-file tasks** (see §29 exact power calculation!) across **$\ge 8$ previously unseen open-source Python repositories** (e.g., pinned multi-file commits from SWE-bench Lite / Verified repositories such as `scikit-learn`, `pytest`, `requests`, `sympy`, `django`, `flask`, `matplotlib`, `astropy`, filtered to issues touching $\ge 2$ files or requiring cross-file contract awareness, balanced across `BUG_FIX`, `FEATURE`, `REFACTOR`, `TEST`, `EXPLAIN`).
   - Acquisition manifest MUST record per task: `task_id`, `repo_url`, `commit_sha`, `sha256_tree_hash`, `category`, `gold_files`, `gold_symbols`, `test_command`, and pre-verified failing baseline test output.

---

## 28. Nine Unconfounded Single-Factor Ablations

Resolves `H-07` by splitting confounded `A2` and `A4` plus isolating Phase 2.2 OOP resolution (`A0`):

| Arm ID | Single Changed Factor | Reference (`ADCO v1.2.1`) | Ablated Behavior | Hypothesis Tested | Offline Metrics | Live LLM |
|---|---|---|---|---|---|---|
| `A0_no_oop_res` | Graph OOP resolver | `enable_oop_resolution=True` | `enable_oop_resolution=False` | Isolates optimizer gain vs. Phase 2.2 OOP edges | All 9 offline metrics | Anchor budget `B=2000` |
| `A1_v11_fidelity` | Tier fidelity $\eta$ | $\eta_{1.2}$ (`0.30/0.30/0.35/0.40/0.45`) | Frozen $\eta_{1.1}$ (`0.55/0.60/0.65/0.55/0.70`) | Tests edit/body fidelity calibration | All 9 | Anchor budget `B=2000` |
| `A2a_restore_mod` | `MODULE` closure | Exclude $V_{\text{mod}}$ from $M_{1.2}$ | Restore $V_{\text{mod}}$ in $M_{1.2}$ | Isolates `MODULE` bloat removal | All 9 | Offline only (or `B=2000`) |
| `A2b_full_cls_t2` | Class Tier-2 format | `render_compact_class_tier2` | Full method-list `Tier2Signature` | Isolates compact class contract header | All 9 | Anchor budget `B=2000` |
| `A3_no_ppr_damp` | Container PPR damping | $\gamma_{\text{mod}}=0.15, \gamma_{\text{cls}}=0.35$ | $\gamma_{\text{mod}}=\gamma_{\text{cls}}=1.0$ | Isolates container-hub PPR damping | All 9 | Offline only |
| `A4a_allow_imp_t3` | `IMPORT` T3 cap | $V_{\text{imp}} \le \text{Tier } 2$ | $V_{\text{imp}} \le \text{Tier } 3$ | Isolates `IMPORT` T3 slot protection | All 9 | Offline only |
| `A4b_allow_stub_t3` | `STUB` T3 cap | $V_{\text{stub}} \le \text{Tier } 2$ | $V_{\text{stub}} \le \text{Tier } 3$ | Isolates `FEATURE` stub protection | All 9 | Anchor budget `B=2000` |
| `A5_no_anchor_regret` | Bounded regret | $\lambda_{\text{anchor}} = 0.85$ | $\lambda_{\text{anchor}} = 1.00$ (plus sweep `0.75, 0.95`) | Isolates bounded-regret anchor guard | All 9 | Anchor budget `B=2000` |
| `A6_no_tz_reserve` | Two-Zone reservation | Pre-reserved $B_{\text{work}}^{\text{mode}}$ | v1.1 unreserved `FRESH` $B_{\text{work}}$ | Isolates `[PRIMARY_TARGET_DOWNGRADED]` prevention | Multi-turn cache & downgrades | Multi-turn study |

*(Additional isolated multi-turn ablation `A7_turn1_direct_zone1` compares Turn-1 Zone-2 promotion vs. direct Turn-1 Zone-1 emission on Turn-2/Turn-3 KV cache hit ratio.)*

---

## 29. Statistical Methodology & Exact Power Analysis

Resolves `H-06` via exact trinomial summation over $(n_{10}, n_{01})$ using `scipy.stats.binom` & `scipy.stats.binomtest` (verified numerically):

### 29.1 Exact Two-Sided McNemar Power Table

| True Effect ($\Delta = p_{10} - p_{01}$) | Significance Level | $N=52$ | $N=65$ | $N=80$ | $N=100$ | $N=150$ | $N=200$ |
|---|---|---:|---:|---:|---:|---:|---:|
| `+25 pp` recovery (`p10=0.30, p01=0.05`) | $\alpha = 0.025$ (2-way Holm) | `79.4%` | **`89.3%`** | `95.6%` | `98.8%` | `100.0%` | `100.0%` |
| `+25 pp` recovery (`p10=0.30, p01=0.05`) | $\alpha = 0.0125$ (4-way Holm) | `68.8%` | **`83.4%`** | `92.0%` | `97.4%` | `99.9%` | `100.0%` |
| `+20 pp` recovery (`p10=0.25, p01=0.05`) | $\alpha = 0.025$ (2-way Holm) | `62.0%` | `74.4%` | **`85.0%`** | `93.5%` | `99.3%` | `99.9%` |
| `+20 pp` recovery (`p10=0.25, p01=0.05`) | $\alpha = 0.0125$ (4-way Holm) | `48.0%` | `64.1%` | `77.8%` | **`88.6%`** | `98.5%` | `99.8%` |
| `+10 pp` vs BM25 (`p10=0.18, p01=0.08`) | $\alpha = 0.025$ (2-way Holm) | `14.0%` | `18.4%` | `24.0%` | `32.7%` | `51.8%` | `67.3%` |

### 29.2 Pre-Registered Primary Endpoints & Sample-Size Decision
- **Pre-Registered Primary Family (2 Endpoints, 2-way Holm–Bonferroni $\alpha_{\text{adj}} \in \{0.025, 0.05\}$):**
  1. **Endpoint P1 (Recovery over ADCO v1.1):** `adco_v1_2_1` vs. frozen `adco_v1_1` on held-out resolve rate (powered at **`>= 80%` for `+20 pp` recovery at $N \ge 75$**, exact `85.0%` at $N=80$; or `>= 89%` for `+25 pp` at $N = 65$).
  2. **Endpoint P2 (BM25 Comparison):** `adco_v1_2_1` vs. `bm25_flat` on held-out resolve rate and dependency completeness. **Explicit Power Caveat:** At $N = 75\text{–}85$, small resolve-rate superiority over BM25 (`+5–10 pp`) has only `22%–26%` power and MUST be reported strictly as exploratory/non-inferiority unless $N \ge 250$!
- **Secondary / Exploratory Comparisons:** `adco_v1_2_1` vs. `aider_repomap`, `pacms`, `graphify_bfs`, and all 9 ablations — analyzed via omnibus **Cochran's Q**, paired **exact McNemar** (binary), paired **Wilcoxon signed-rank** (continuous) with Holm–Bonferroni correction, **10,000-sample bootstrap 95% CIs** (seed `42`), and Cliff's $\delta$ effect sizes.

---

## 30. Tractable Offline & Live LLM Experimental Matrices

Resolves `H-07` and `M-05`:

### 30.1 Offline Deterministic Matrix (Zero LLM Cost)
- **Arms (16):** `naive_file_scan`, `bm25_flat`, `aider_repomap_style`, `pacms_flat_submodular`, `graphify_bfs_style`, `adco_v1_1 (oop=False)`, `adco_v1_1 (oop=True)`, `adco_v1_2_1 (oop=True)`, `A0–A6` ablations, plus `milp_oracle_v1_2_1` (paired free + anchored).
- **Budgets (5):** $B \in \{500, 1000, 2000, 4000, 8000\}$.
- **Metrics (9):** gold recall, gold precision/F1, `tier2_complete_ratio`, `tier1_degraded_count` / `omitted_count`, Tier-3 target inclusion, strict `Tok(Render) <= B` compliance, strict MILP optimality ratios (free & anchored), `solver_regime` distribution, retrieval latency (ms).

### 30.2 Live LLM Core Matrix (Tractable Compute Plan)
- **Core Arms (4):** `bm25_flat`, `aider_repomap_style`, `adco_v1_1`, `adco_v1_2_1`.
- **Budgets (2):** $B \in \{1000, 4000\}$.
- **Tasks:** $N = 75$ unseen held-out multi-file tasks (`4 × 2 × 75 = 600` core runs; `1` deterministic pass at `temperature=0, seed=42`, cold KV cache per single-turn task, randomized task-arm execution order with fixed permutation seed `42`).
- **Live Ablations (Subset):** Selected key ablations (`A0`, `A1`, `A2b`, `A4b`, `A5`) at single anchor budget `B = 2000` (`5 × 75 = 375` runs, strictly optional/staged after core matrix).
- **Model Availability Status (Verified Locally 2026-12-15):**
  - *Currently installed local Ollama models:* `qwen3:1.7b`, `qwen3:0.6b`, `phi3:mini`/`phi3:latest`, `nomic-embed-text:latest`.
  - *External Prerequisites:* Stronger local coding models (`qwen2.5-coder:7b/14b`) and commercial frontier APIs (Claude / GPT / Gemini) are **not currently provisioned** and are explicitly classified as external evaluation prerequisites.

---

## 31. Telemetry & Cost Accounting

Strictly separates local and commercial telemetry (never conflating local inference with billed USD):
- **Local Ollama Telemetry:** `prompt_eval_count`, `prompt_eval_cached_count`, `eval_count`, `prompt_eval_duration_ms`, `total_duration_ms`, `retrieval_latency_ms`, `agent_turns`, `local_api_cost_usd = 0.0` (annotated `local_ollama_zero_billing`).
- **Commercial Provider Telemetry (when credentials exist):** Normalized canonical `{uncached_input_tokens, cache_creation_tokens, cache_read_tokens, output_tokens}`, exact provider-billed `input_cost_usd`, `output_cost_usd`, `total_billed_usd` (never fabricated from list-price estimates!).

---

## 32. Reproducibility Requirements

Every experiment run must persist a self-contained JSON manifest recording: exact Git SHA (or working-tree SHA-256 digest), pinned `uv.lock` hash, Python & package versions (`tiktoken`, `scipy`, `tree-sitter`), exact tokenizer ID (`cl100k_base`), exact `enable_oop_resolution` flag, model digest/ID and decoding parameters (`temperature=0`, `seed=42`, `num_ctx`), repository snapshot SHA-256 hashes, per-run `solver_regime` and completeness metrics, and versioned output paths (`experiments/results/adco_v1_2_1_*`) that never overwrite prior v1.1/v1.2 artifacts.

---

## 33. Failure Handling & Pre-Registered Falsification Criteria

- **Runtime Failure Handling:** Missing files/stale hashes fail closed (never rendered); corrupt sessions recover cleanly to epoch 1; malformed hash providers emit `VERIFICATION_FAILED` (never `SNAPSHOT_ONLY`); tiny budgets terminate deterministically with `[BUDGET_TOO_SMALL]` or `""` ($\le B$).
- **Pre-Registered Scientific Falsification Criteria (Held-Out Unseen Split):**
  ADCO v1.2.1 is falsified for single-turn static AST optimization if:
  1. `Tok(Render) <= B` compliance $< 100\%$, OR
  2. Strict-regime `tier2_complete_ratio` $< 1.00$ (implementation bug), OR
  3. Endpoint P1 (`adco_v1_2_1` vs `adco_v1_1`) fails Holm-adjusted $p < 0.05$ on resolve rate, OR
  4. `adco_v1_2_1` regresses on `FEATURE` resolve rate relative to `adco_v1_1`, OR
  5. Even at $B = 4000$ with a stronger coding model on multi-file tasks, `adco_v1_2_1` fails to achieve non-inferior resolve rate vs. `bm25_flat` (within $-3$ pp) while improving dependency completeness.

---

## 34. Known Limitations

1. **Static Analysis Ceiling:** Dynamic dispatch (`getattr`, runtime DI without type hints), local-variable method calls (`calc.calculate_total()`), chained calls (`self.a.b.m()`), and 47.3% of historically co-edited file pairs lacking static links (Stratum, `arXiv:2610.36153`) remain outside static AST graph scope.
2. **Additive vs. BPE Gap:** MILP optimality holds strictly for the additive token model over $B_{\text{work}}^{\text{mode}}$, not exact BPE merges.
3. **Python-First Scope:** Tree-sitter extraction and conservative OOP resolution target Python 3.12+.
4. **External Evaluation Prerequisites:** Unseen $N \ge 75$ multi-file benchmark acquisition and stronger local/commercial coding model provisioning are pending external prerequisites.

---

## 35. Frozen ADCO v1.1 Invariant Crosswalk & Implementation Acceptance Criteria

### 35.1 Frozen v1.1 Invariant Crosswalk

| # | Frozen v1.1 Invariant | ADCO v1.2.1 Treatment | Status | Justification |
|---|---|---|---|---|
| 1 | 4-level state model $\{0,1,2,3\}$ | Identical $\{0,1,2,3\}$; compact class header stays Tier 2 | **Preserved** | Zero tier-lattice migration. |
| 2 | Authoritative objective $F(S)$ | Same linear + weighted max-coverage form with $\eta_{1.2}, s_{\text{dep}}^{1.2}$ | **Extended** | Fixes signature-over-body bias & hub inversion. |
| 3 | Exact marginal gain $\Delta F(\mathcal{B} \mid S)$ | Identical $F_{1.2}(S \oplus \mathcal{B}) - F_{1.2}(S) \ge 0$ | **Preserved** | Zero tier-upgrade double-counting. |
| 4 | Monotone max-coverage semantics | Identical weighted max-coverage over $\mathcal{R}_{\text{match}}$ | **Preserved** | Exact MILP linearization retained. |
| 5 | Matchable vs. total coverage | Identical $\text{Cov}_{\text{match}}$ & $\text{Cov}_{\text{total}}$ | **Preserved** | Never claims 100% total coverage with unresolved items. |
| 6 | Mandatory dependency closure | Excludes $V_{\text{mod}}$; compact `CLASS` T2; Option A3 strict core | **Changed** | Eliminates `+593` tok module bloat & greedy/MILP contradiction (`C-01`). |
| 7 | Strictly 1-hop closure | Identical 1-hop `T3 -> T2`; T2 never cascades | **Preserved** | Keeps $O(\bar{d}_{\text{mand}})$ closure. |
| 8 | Span containment ($x_{u,3}+x_{v,3} \le 1$) | Identical hard constraint across combined Zone 1 $\cup$ Zone 2 | **Preserved** | Prevents duplicate nested code blocks. |
| 9 | Bundle degradation semantics | Isolated strictly into Option A3 `degraded_recovery` (anchor only) | **Changed** | Resolves `C-01` & prevents `feat_03` collaborator loss. |
| 10 | Memoized newline-isolated blocks | Identical + isolated `profile="v1_2_compact"` cache key | **Extended** | Prevents cache collision with v1.1 (`H-04`). |
| 11 | Working budget $B_{\text{work}}$ | Mode-aware $B_{\text{work}}^{\text{mode}} = \max(0, B - c_{\text{overhead}} - \delta_{\text{BPE}})$ | **Extended** | Eliminates Two-Zone post-ADCO downgrades (`H-05`). |
| 12 | Final exact BPE check `Tok(Render)<=B` | Identical authoritative 8-step check for all $B \ge 1$ | **Preserved** | Hard budget safety guaranteed. |
| 13 | Best-of-two selection | Generalized to unified $\Phi_{\text{anc}}(S)$ + bounded regret $\lambda_{\text{anchor}}$ | **Changed** | Solves hub anchor hijacking & `FEATURE` contract anchor (`C-02`). |
| 14 | Fixed-seed PPR | Identical fixed $C_0$, zero supermodular drift | **Preserved** | Static node utilities across greedy steps. |
| 15 | Canonical PPR edge weights | Adds $\gamma_{\text{role}}$ container damping on `CONTAINS` to `MODULE`/`CLASS` | **Extended** | Eliminates 5/5 container hub inversion ($\gamma=1$ recovers v1.1). |
| 16 | Soft degree damping $\psi(u)$ | Identical $1/\log_2(2+\deg(u))$ + unconditional `INHERITS` | **Preserved** | Proven sound in v1.1. |
| 17 | Stopping conditions | Identical 4 criteria (requires $\ge 1$ `V_call` Tier-3 node) | **Preserved** | Prevents premature doc/test/import stopping. |
| 18 | UDD-1 Two-Zone assembly boundary | Exact 13-step order; stale eviction before tentative `PREFIX_RESET` | **Extended** | Fixes `H-05` & `M-04` while keeping `Generation != Delivery`. |
| 19 | UDD-2 deterministic extraction | Moves prose locals out-of-band; explicit user constraints stay in-band | **Extended** | Fixes `L-02` & removes `raw`/`self.x` token waste. |
| 20 | Optional HiGHS/SciPy oracle | Extended to closed $C_{\text{ext}}$, Two-Zone $z_v$, deduplicated $\tilde{E}_C$, paired anchor | **Extended** | Fixes `H-01`, `H-02`, `H-03`, `M-03`; SciPy stays optional. |
| 21 | 12 core research metrics | Preserved + adds `solver_regime` & 3-part dependency metrics | **Extended** | Distinguishes strict vs. degraded regimes transparently. |
| 22 | Controlled comparison rules | Leak-free unseen split + exact trinomial Holm power + 9 single-factor ablations | **Extended** | Fixes `C-04`, `H-06`, `H-07`, `M-05`. |

### 35.2 Implementation Acceptance Criteria (For Future Phase 3 Implementation)
An ADCO v1.2.1 implementation passes acceptance ONLY when:
1. Frozen ADCO v1.1 (`algorithm_version="adco_v1_1"`) produces **bit-for-bit identical** outputs across all existing 78 tests.
2. All 20 Stage-13 mathematical sanity scenarios pass automated unit tests (both greedy and paired HiGHS MILP).
3. On every `strict` test fixture ($|C_{\text{ext}}| \le 150$), greedy output is feasible in the strict MILP (`F(greedy) <= F(MILP) + 1e-6`), and paired MILP matches exact independent objective evaluation within `1e-6`.
4. `Tok(Render) <= B` holds across `B in {1, 5, 10, 50, 150, 500, 1000, 4000}` for both `FRESH_RENDER` and multi-turn `TWO_ZONE_APPEND_ONLY` (with stale invalidation & tentative `PREFIX_RESET`).
5. `pytest`, `ruff check`, `ruff format --check`, and `mypy --strict` all exit `0`, with SciPy remaining strictly optional.

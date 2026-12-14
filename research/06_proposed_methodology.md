# 06 — Proposed Methodology

> **Status:** Initial Experimental Methodology (Provisional)

## 1. Comparison Arms

1. **Baseline Coding Agent:** Standard coding agent operating with native file/search tools and no external knowledge graph.
2. **Conventional Retrieval:** Coding agent augmented with standard lexical or embedding-based chunk retrieval.
3. **Graphify Baseline:** Coding agent augmented with Graphify's upstream graph representation (pending evaluation of Graphify as a baseline).
4. **GraphLox Experimental Approach:** Coding agent augmented with GraphLox's task-aware, token-budget-constrained context optimizer.

## 2. Evaluation Metrics

All comparison arms will be evaluated across the following dimensions:

- **Input tokens:** Total prompt tokens consumed across the task trajectory.
- **Cache-read tokens:** Tokens served from prompt cache (tracked separately where supported).
- **Output tokens:** Total completion tokens generated.
- **Task success:** Binary or graded resolution rate (e.g., resolved issues).
- **Test pass rate:** Percentage of repository test suite / evaluation tests passing after agent edits.
- **Context precision and recall:** Alignment between retrieved context and ground-truth modified/referenced symbols.
- **Redundant context:** Proportion of retrieved tokens that are duplicated or unused by the agent.
- **Retrieval latency:** Time spent constructing, querying, and selecting context.
- **Task duration:** End-to-end wall-clock time to complete a task.
- **Cost:** Estimated API inference cost under uniform pricing.

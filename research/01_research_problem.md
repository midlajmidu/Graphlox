# 01 — Research Problem

## 1. Repository-Level Context Challenges

Modern software engineering tasks—such as bug fixing, feature addition, and refactoring—require understanding cross-file dependencies, call hierarchies, type definitions, and test suites across an entire repository. Unlike isolated function-level code generation, repository-level tasks cannot be solved reliably from a single file.

## 2. Repeated Code Exploration by Coding Agents

AI coding agents typically explore repositories iteratively using search, directory listing, and file-reading tools. Without a persistent, structured representation of repository relationships, agents frequently:

- Re-read the same files across multiple reasoning turns.
- Re-run similar keyword or symbol searches.
- Traverse irrelevant branches of the codebase before locating relevant definitions.

## 3. Context Window and Token Consumption Issues

Even as LLM context windows grow, feeding large portions of a repository into every turn is impractical:

- **Cost:** Input token volume scales rapidly across multi-turn agent trajectories.
- **Latency:** Larger prompts increase time-to-first-token and overall task duration.
- **Attention degradation:** Excessive or poorly ordered context can dilute model focus on the most relevant code spans.

## 4. Redundant and Irrelevant Context

Ad-hoc retrieval (e.g., returning entire files or unranked search hits) introduces substantial redundant and irrelevant tokens—such as unrelated helper functions, boilerplate, or duplicate definitions—consuming budget without improving task-solving accuracy.

## 5. Trade-off Between Context Reduction and Task Success

Simply minimizing context size is insufficient: aggressive truncation or naive filtering can omit critical upstream/downstream dependencies, causing incorrect edits, type mismatches, or failing tests. The core challenge is optimizing the **Pareto frontier** between token efficiency and task-solving performance.

## 6. Initial Research Question

> **RQ1 (Provisional):** How can a persistent software knowledge graph enable an agent-agnostic context optimization mechanism that reduces redundant token consumption under a fixed token budget while preserving or improving AI coding-agent task-solving performance?

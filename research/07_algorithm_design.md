# 07 — Algorithm Design (Initial Investigation)

> **Status:** Design Exploration Only — Do not implement or finalize the algorithm during initialization.

This document outlines the conceptual stages to be investigated for GraphLox's context-optimization algorithm:

## 1. Task Analysis
- Parse the incoming task description or agent query to identify intent (e.g., bug localization, feature addition, refactoring) and seed entities (files, symbols, error traces).

## 2. Evidence Extraction
- Query the persistent software knowledge graph for candidate nodes (files, classes, functions, tests) and structural edges (calls, imports, inheritance, references).

## 3. Evidence Ranking
- Score candidate evidence units using a combination of structural proximity, task relevance, and estimated utility.

## 4. Token-Budget Selection
- Select a subset of ranked evidence units subject to a strict token budget \(B\), balancing relevance against token cost.

## 5. Adaptive Graph Expansion
- When initial evidence is insufficient or ambiguous, selectively expand high-utility neighbors rather than loading entire subgraphs upfront.

## 6. Stopping Criteria
- Define clear termination conditions based on token budget exhaustion, marginal utility thresholds, or coverage of required dependencies.

## 7. Evidence Feedback
- Incorporate lightweight trajectory feedback (e.g., which retrieved symbols were actually inspected or edited) to refine subsequent retrieval turns.

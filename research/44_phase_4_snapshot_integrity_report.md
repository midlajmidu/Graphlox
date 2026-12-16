# 44 — Phase 4 Snapshot Integrity Report (Stage 4.4B.4)

> **Stage:** 4.4B.4 — SWE-bench Repository Snapshot Preparation & Integrity Audit  
> **Project:** GraphLox — *An Agent-Agnostic Knowledge Graph Framework for Context Optimization in AI-Assisted Software Development*  
> **Frozen Manifest:** [phase_4_dataset_manifest.json](datasets/phase_4_dataset_manifest.json) (`SHA-256: feefd9255cc33a9b61b764aeac557c56ad754f1bdf1d51241a7cabcbb5ff144a`)  
> **Verification Artifact:** [phase_4_snapshot_verification.json](datasets/phase_4_snapshot_verification.json) (`SHA-256: b7aba0102c79dffb8e1cacdc3abcb4738ee841a1b428a34a908f77a1c8363840`)  
> **Date:** 2026-12-15  
> **Stage 4.4B.4 Verdict:** **`FAIL / BLOCKED (0/80 Local Repository Checkouts Provisioned; Hashing Logic Qualified & Hardened)`**

---

## 1. Manifest & Commit Pin Audit

| Metric | Value | Status |
|---|---:|---|
| Manifest SHA-256 match (`feefd925...144a`) | Verified | **`PASS`** |
| Total held-out tasks | `80` | **`PASS`** |
| Total unseen repositories | `12` (`0` overlap with `DEVELOPMENT_AND_CALIBRATION`) | **`PASS`** |
| Unique `(repository_id, base_commit)` pairs | `80` (all 80 tasks pin distinct historical commits) | **`PASS`** |
| Valid 40-char lowercase Git SHA-1 `base_commit` format | `80 / 80` (`100%`) | **`PASS`** |
| Local checked-out snapshots verified on disk | **`0 / 80`** | **`FAIL (BLOCKED)`** |
| Local checked-out snapshots missing | **`80 / 80`** | **`BLOCKED`** |
| Fabricated or manifest-substituted snapshot hashes | **`0`** (`repository_tree_sha256: null` for all 80 unverified checkouts) | **`PASS`** |

### Why Local Checkouts Were Not Blindly Cloned Into This Workspace
1. All `80` tasks pin **80 distinct historical `base_commit` SHAs** across 12 large open-source repositories (`django`: 32, `sphinx`: 8, `sympy`: 8, `xarray`: 5, `pylint`: 5, `matplotlib`: 4, `pytest`: 4, `scikit-learn`: 4, `requests`: 4, `astropy`: 3, `seaborn`: 2, `flask`: 1).
2. Materializing 80 uncompressed working trees requires `~7–10 GiB` of disk space (plus bare Git object caches) on a host with only `37 GiB` free (`80%` capacity) where Docker is offline and no model credentials exist, and writing multi-GB Git checkouts inside the GraphLox repository tree would violate workspace hygiene.
3. Crucially, a valid Git `base_commit` SHA-1 in the manifest is **necessary but NOT sufficient** to prove checkout tree integrity: actual `git rev-parse HEAD`, `git status --porcelain` clean-tree verification, and deterministic `compute_repository_tree_sha256(checkout_dir)` MUST be executed on the target evaluation host after checking out the 80 snapshots into a dedicated `--snapshots-dir` outside the GraphLox repo!

---

## 2. Tree-Hashing Implementation Audit & Qualification Fix

Inspected `src/graphlox/live_eval/dataset.py` (`compute_repository_tree_sha256`, `compute_python_tree_sha256`, `verify_task_snapshot`) against all Stage 4.4B.4 criteria:

| Integrity Criterion | Audit Result | Detail |
|---|---|---|
| Deterministic file ordering | **`PASS`** | Sorted by `path.relative_to(root).as_posix()` across all platforms. |
| File content & length framing | **`PASS`** | Streams `rel_posix + \x00 + byte_len + \x00 + raw_bytes + \x00` into SHA-256 (prevents length-extension / boundary ambiguity). |
| Source & test inclusion | **`PASS`** | Includes all `.py`, test, config, and package files; excludes ONLY `EXCLUDED_TREE_DIRS` (`.git`, `__pycache__`, `.venv`, `.pytest_cache`, etc.) and `.DS_Store` / `*.pyc` / `*.pyo`. |
| **Symlink handling (Qualification Fix Applied)** | **`FIXED & VERIFIED`** | **Finding caught during Stage 4.4B.4 audit:** Prior implementation used `path.is_file()`, which followed symlinks to regular files outside `repo_root` and silently dropped broken symlinks. **Fix in `src/graphlox/live_eval/dataset.py:128-159`:** `compute_repository_tree_sha256` now checks `path.is_symlink()` and hashes `b"SYMLINK\x00" + len + os.readlink(path)` deterministically without ever following external symlinks; `compute_python_tree_sha256` skips symlinks safely. Verified via new unit test `test_tree_hashing_handles_symlinks_safely_without_following_external_targets`. |
| Executable file metadata | **`DOCUMENTED`** | Content-based hashing intentionally omits POSIX `chmod` bits so Linux Docker containers and macOS APFS checkouts produce identical tree hashes. |
| R4-01 Dev snapshot-hash leakage guard | **`PASS`** | Verified that even a renamed copy of `billing_demo` is rejected by `verify_task_snapshot` via `KNOWN_DEV_SNAPSHOT_SHA256S` / `collect_live_dev_snapshot_hashes`. |

---

## 3. Exact Remediation to Pass Stage 4.4B.4

On the evaluation host (dedicated external checkout directory `/path/to/swebench_checkouts` with `>= 20 GiB` free space):
1. Clone each of the 12 repositories once as a bare blobless mirror (`git clone --bare --filter=blob:none https://github.com/<repo>.git`).
2. Create an immutable detached checkout (`git worktree add --detach /path/to/swebench_checkouts/<task_id> <base_commit>`) for each of the 80 tasks.
3. Verify every checkout's `HEAD == base_commit`, clean `git status --porcelain`, and run:
   ```bash
   uv run graphlox eval verify-snapshots \
     --manifest research/datasets/phase_4_dataset_manifest.json \
     --snapshots-dir /path/to/swebench_checkouts
   ```
4. Record the computed `repository_tree_sha256` per task in `research/datasets/phase_4_snapshot_verification.json` prior to starting Stage 4.4 live execution.

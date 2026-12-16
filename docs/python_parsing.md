# Python Parsing & Repository Intelligence (`Phase 1.3`)

## 1. Architecture
GraphLox's Python repository intelligence pipeline consists of two decoupled packages:
- **`src/graphlox/ingestion/`:** Deterministic repository discovery (`scan_python_repository`), SHA-256 streaming hashing, binary/symlink/exclusion guards, and file-isolated orchestration (`extract_python_repository`).
- **`src/graphlox/parsing/`:** Tree-sitter Python parser (`PythonParser` implementing `ParserInterface`), exact byte-offset span extraction, syntactic evidence collection (`ImportEvidence`, `CallEvidence`, `InheritanceEvidence`), and deterministic Tier 1/2/3 generators (`tiers.py`).

## 2. Supported Python 3.12+ Syntax Categories
- **Modules:** Top-level module identity and dotted package path derived from repository-relative POSIX path.
- **Classes:** Top-level and nested classes, decorators, base-class expressions, and direct member declarations.
- **Functions & Methods:** Sync and `async def`, decorators, multiline parameters and return annotations, nested functions, `@overload` disambiguation via deterministic scope ordinals, and `test_*` test candidates (`SymbolType.TEST`).
- **Imports:** `import module`, `import module as alias`, `from module import name [as alias]`, relative imports (`relative_level`), and wildcard imports (`*`).
- **Type & Attribute Declarations:** Python 3.12 `type` alias statements (`type_alias_statement`) and module/class-level annotated assignments (`VARIABLE` / `ATTRIBUTE`).
- **Syntactic Evidence:** Call expressions (`CallEvidence`), import declarations (`ImportEvidence`), base-class expressions (`InheritanceEvidence`), resolved `CONTAINS` edges, and explicitly `UNRESOLVED` syntactic `IMPORTS`/`CALLS`/`INHERITS` relationships.

## 3. Source-Span Conventions
- **Lines (`start_line`, `end_line`):** 1-based, inclusive on both ends.
- **Bytes (`start_byte`, `end_byte`):** 0-based, end-exclusive `[start_byte, end_byte)` directly from Tree-sitter's C parser (never calculated via Python `str` character counts), ensuring exact UTF-8 and CRLF byte fidelity.
- **Decorated definitions:** Spans begin at the first decorator (`decorated_definition.start_byte`) so Tier 2 and Tier 3 preserve all decorators.

## 4. Tier 1 / 2 / 3 Generation
- **Tier 1 (`Tier1Summary`):** Deterministic metadata summary (`<type> <qualified_name>: <signature>`, `file_path`, `L<start>-L<end>`). No LLM descriptions.
- **Tier 2 (`Tier2Signature`):** Exact AST-sliced declaration skeleton (decorators + signature/header + direct class member signatures) with function bodies elided (`...`).
- **Tier 3 (`Tier3FullCode`):** Verbatim `source_bytes[start_byte:end_byte]` (or lazy `source_ref` `"<path>:<start_byte>:<end_byte>"`) verified against `SourceFile.content_hash`. Never reconstructed from an AST.

## 5. Parse-Error Handling & Isolation
- Tree-sitter `ERROR` and `MISSING` nodes are collected iteratively into `ParseDiagnostic` records with `ParseStatus.PARTIAL`.
- Safe partial symbols are extracted without fabricating missing declarations; one malformed or unreadable file never aborts extraction for the rest of the repository.

## 6. Known Limitations & Future Extensions
- Cross-file import/symbol resolution and call-target resolution are **not** performed in Phase 1.3 (scheduled for Phase 1.4).
- Dynamic runtime constructs (`getattr`, metaclasses, `exec`/`eval`) are outside static AST extraction.
- Future languages (TypeScript/JavaScript, Go, Java) will implement `ParserInterface` under `src/graphlox/parsing/` without altering canonical models or `ADCO v1.1`.

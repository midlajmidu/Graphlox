"""Deterministic Tier 1, Tier 2, and Tier 3 representation generators."""

from __future__ import annotations

from graphlox.models import (
    SourceFile,
    Symbol,
    SymbolSpan,
    SymbolType,
    Tier1Summary,
    Tier2Signature,
    Tier3FullCode,
)


def build_tier1_summary(
    symbol: Symbol,
    span: SymbolSpan,
    source_file: SourceFile,
) -> Tier1Summary:
    """Build deterministic Tier 1 metadata summary for *symbol*."""
    display_name = symbol.qualified_name or symbol.name
    loc = f"L{span.start_line}-L{span.end_line}"
    if symbol.signature:
        summary = f"{symbol.symbol_type.value} {display_name}: {symbol.signature}"
    else:
        summary = f"{symbol.symbol_type.value} {display_name}"
    return Tier1Summary(
        symbol_id=symbol.symbol_id,
        symbol_type=symbol.symbol_type,
        name=symbol.name,
        file_path=source_file.relative_path,
        source_location=loc,
        summary_text=summary,
    )


def build_tier2_signature(
    symbol: Symbol,
    span: SymbolSpan,
    signature_text: str,
    *,
    class_header: str | None = None,
    structural_declarations: tuple[str, ...] = (),
    import_context: tuple[str, ...] = (),
) -> Tier2Signature:
    """Build deterministic Tier 2 contract signature / AST skeleton."""
    clean_sig = signature_text.strip() or f"{symbol.symbol_type.value} {symbol.name}"
    return Tier2Signature(
        symbol_id=symbol.symbol_id,
        span_id=span.span_id,
        signature_text=clean_sig,
        class_header=class_header,
        structural_declarations=structural_declarations,
        import_context=import_context,
    )


def build_tier3_full_code(
    symbol: Symbol,
    span: SymbolSpan,
    source_file: SourceFile,
    source_bytes: bytes,
    *,
    include_content: bool = True,
) -> Tier3FullCode:
    """Build Tier 3 full-code representation directly from original source bytes.

    Never reconstructs source text from an AST. Preserves exact formatting,
    decorators, comments, and line endings via Tree-sitter byte offsets.
    """
    source_ref = f"{source_file.relative_path}:{span.start_byte}:{span.end_byte}"
    content: str | None = None
    if include_content:
        raw_slice = source_bytes[span.start_byte : span.end_byte]
        content = raw_slice.decode("utf-8", errors="replace")
    return Tier3FullCode(
        symbol_id=symbol.symbol_id,
        span=span,
        source_hash=source_file.content_hash,
        content=content,
        source_ref=source_ref,
    )


def format_function_skeleton(
    source_bytes: bytes,
    outer_start_byte: int,
    body_start_byte: int,
) -> str:
    """Slice decorators + function/method header up to body start and append ``...``."""
    header_raw = source_bytes[outer_start_byte:body_start_byte].decode("utf-8", errors="replace")
    header = header_raw.rstrip()
    if header.endswith(":"):
        return f"{header} ..."
    return f"{header}: ..."


def format_class_skeleton(
    source_bytes: bytes,
    outer_start_byte: int,
    body_start_byte: int,
    member_declarations: tuple[str, ...],
) -> tuple[str, str]:
    """Return ``(class_header, skeleton_text)`` for a class without method bodies."""
    header_raw = source_bytes[outer_start_byte:body_start_byte].decode("utf-8", errors="replace")
    header = header_raw.rstrip()
    if not header.endswith(":"):
        header = f"{header}:"
    if not member_declarations:
        return header, f"{header}\n    ..."
    indented = "\n".join(f"    {decl}" for decl in member_declarations)
    return header, f"{header}\n{indented}"


def format_module_skeleton(
    module_name: str,
    symbol_type: SymbolType,
    top_level_decls: tuple[str, ...],
) -> str:
    """Compact deterministic module-level skeleton."""
    header = f"# {symbol_type.value}: {module_name}"
    if not top_level_decls:
        return header
    return header + "\n" + "\n".join(top_level_decls)

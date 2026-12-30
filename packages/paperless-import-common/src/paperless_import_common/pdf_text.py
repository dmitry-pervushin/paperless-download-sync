"""Reusable text transformations for comparison-only in-memory PDF copies."""
from __future__ import annotations


def _text_operands(operator, operands):
    import pikepdf

    if operator == "TJ":
        return [item for item in operands[0] if isinstance(item, pikepdf.String)]
    if operator in ("Tj", "'", '"'):
        return [operands[-1]]
    return []


def mask_page_text(
    pdf, *, replace_text, page_index=0, required_replacements=1,
    ignored_font_pattern=None, font_marker=None,
) -> bool:
    """Prepare one page in memory; return False for an unrecognized layout.

    replace_text maps original string bytes to replacement bytes, or None to
    preserve them. Require an exact replacement count. Optionally mask glyph
    strings for fonts matching a pattern, gated by a literal page marker.
    Keep text positions, other operators, resources, images and other pages.
    """
    import pikepdf

    if page_index < 0 or page_index >= len(pdf.pages):
        return False
    page = pdf.pages[page_index]
    contents = page.obj.get("/Contents")
    streams = list(contents) if isinstance(contents, pikepdf.Array) else [contents]
    if not streams or any(not isinstance(stream, pikepdf.Stream) for stream in streams):
        return False
    if any(set(stream.keys()) - {"/Length", "/Filter", "/DecodeParms"} for stream in streams):
        return False
    # Graphics/text state can span adjacent content streams.
    items = list(pikepdf.parse_content_stream(page))
    if any(not isinstance(item, pikepdf.ContentStreamInstruction) for item in items):
        return False
    marker = font_marker is None or any(
        font_marker in bytes(value) for item in items
        for value in _text_operands(str(item.operator), item.operands)
    )
    fonts = page.obj.get("/Resources", {}).get("/Font", {})
    ignored_fonts = {
        str(key) for key, font in fonts.items()
        if ignored_font_pattern.fullmatch(str(font.get("/BaseFont", "")))
    } if marker and ignored_font_pattern is not None else set()
    font = None
    stack = []
    replacements = 0

    def replace(value):
        nonlocal replacements
        if not isinstance(value, pikepdf.String):
            return value
        replacement = replace_text(bytes(value))
        if replacement is not None:
            replacements += 1
            return pikepdf.String(replacement)
        if font in ignored_fonts:
            return pikepdf.String(b"")
        return value

    instructions = []
    for item in items:
        operator = str(item.operator)
        operands = list(item.operands)
        if operator == "q":
            stack.append(font)
        elif operator == "Q":
            if not stack:
                return False
            font = stack.pop()
        elif operator == "Tf":
            font = str(operands[0])
        if operator == "TJ":
            operands[0] = pikepdf.Array([replace(value) for value in operands[0]])
        elif operator in ("Tj", "'", '"'):
            operands[-1] = replace(operands[-1])
        instructions.append(pikepdf.ContentStreamInstruction(operands, item.operator))
    if replacements != required_replacements or stack:
        return False
    page.obj["/Contents"] = pdf.make_stream(pikepdf.unparse_content_stream(instructions))
    return True

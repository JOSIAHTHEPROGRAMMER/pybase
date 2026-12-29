"""Text helpers shared by the GUI so long names and types are never cut off."""


def wrap_type(text: str, width: int = 28) -> list:
    """
    Split a long type such as enum(a,b,c) into several lines at its commas.
    A single value longer than width stays whole on its own line.
    """
    if len(text) <= width:
        return [text]

    lines = [""]
    for piece in text.replace(",", ",\0").split("\0"):
        if lines[-1] and len(lines[-1]) + len(piece) > width:
            lines.append("")
        lines[-1] += piece
    return lines

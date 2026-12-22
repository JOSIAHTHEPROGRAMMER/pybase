"""Quote-aware removal of -- comments."""


def strip_comments(sql: str) -> str:
    """Remove -- comments, leaving any -- inside quoted strings alone."""
    out, quote, i = [], None, 0
    while i < len(sql):
        char = sql[i]
        if quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            i = len(sql) if end == -1 else end
            continue
        out.append(char)
        i += 1
    return "".join(out)
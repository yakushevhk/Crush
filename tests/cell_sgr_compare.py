"""Cell-level comparison for tmux `capture-pane -e` output.

The canonical mode compares visually significant cell state. Blood's terminal
encoder deliberately treats foreground/bold/italic on plain blanks as
don't-care state; tmux still records the pen state, so raw SGR comparison
reports differences nobody can see. Background, underline, and strike remain
significant on blanks and are still compared.
"""

import re

DEFAULT_STYLE = {
    "fg": None,
    "bg": None,
    "bold": False,
    "italic": False,
    "underline": False,
    "strike": False,
    "reverse": False,
}


def parse_cells_with_state(text, style):
    out = []
    i = 0
    while i < len(text):
        if text[i] == "\x1b":
            match = re.match(r"\x1b\[([0-9;]*)m", text[i:])
            if match:
                parts = [int(x) if x else 0 for x in match.group(1).split(";")]
                j = 0
                while j < len(parts):
                    code = parts[j]
                    if code == 0:
                        style = dict(DEFAULT_STYLE)
                    elif code == 1:
                        style["bold"] = True
                    elif code == 3:
                        style["italic"] = True
                    elif code == 4:
                        style["underline"] = True
                    elif code == 7:
                        style["reverse"] = True
                    elif code == 9:
                        style["strike"] = True
                    elif code == 22:
                        style["bold"] = False
                    elif code == 23:
                        style["italic"] = False
                    elif code == 24:
                        style["underline"] = False
                    elif code == 27:
                        style["reverse"] = False
                    elif code == 29:
                        style["strike"] = False
                    elif 30 <= code <= 37:
                        style["fg"] = code - 30
                    elif 90 <= code <= 97:
                        style["fg"] = code - 90 + 8
                    elif code == 39:
                        style["fg"] = None
                    elif 40 <= code <= 47:
                        style["bg"] = code - 40
                    elif 100 <= code <= 107:
                        style["bg"] = code - 100 + 8
                    elif code == 49:
                        style["bg"] = None
                    elif code == 38 and j + 2 < len(parts) and parts[j + 1] == 5:
                        style["fg"] = parts[j + 2]
                        j += 2
                    elif code == 48 and j + 2 < len(parts) and parts[j + 1] == 5:
                        style["bg"] = parts[j + 2]
                        j += 2
                    elif code == 38 and j + 4 < len(parts) and parts[j + 1] == 2:
                        style["fg"] = ("rgb", parts[j + 2], parts[j + 3], parts[j + 4])
                        j += 4
                    elif code == 48 and j + 4 < len(parts) and parts[j + 1] == 2:
                        style["bg"] = ("rgb", parts[j + 2], parts[j + 3], parts[j + 4])
                        j += 4
                    j += 1
                i += len(match.group(0))
                continue
        out.append((text[i], dict(style)))
        i += 1
    return out, style


def parse_cells(text):
    cells, _ = parse_cells_with_state(text, dict(DEFAULT_STYLE))
    return cells


def canonical_cell(cell):
    char, style = cell
    merged = dict(DEFAULT_STYLE)
    merged.update(style)
    if char == " ":
        merged["fg"] = None
        merged["bold"] = False
        merged["italic"] = False
    return char, merged


def blank_dynamic_placeholders(cells):
    plain = "".join(ch for ch, _ in cells)
    values = (
        "Working!", "Working...", "Brrrrr...", "Prrrrrrrr...", "Processing...", "Thinking...",
        "Ready!", "Ready...", "Ready?", "Ready for instructions",
    )
    out = list(cells)
    for value in values:
        for prefix in ("> ", "::: "):
            needle = prefix + value
            at = plain.find(needle)
            if at >= 0:
                for col in range(at + len(prefix), min(len(out), at + len(prefix) + len(value))):
                    out[col] = (" ", dict(out[col][1]))
    start = 0
    while True:
        at = plain.find(" in ", start)
        if at < 0:
            break
        digit_at = at + 4
        end = digit_at
        while end < len(plain) and plain[end].isdigit():
            end += 1
        if end > digit_at and plain[end:end + 2] == "s ":
            for col in range(digit_at, min(len(out), end)):
                out[col] = (" ", dict(out[col][1]))
        start = end
    for match in re.finditer(r"• [0-9][0-9]:[0-9][0-9]", plain):
        for col in range(match.start() + 2, min(len(out), match.end())):
            if plain[col].isdigit() or plain[col] == ":":
                out[col] = (" ", dict(out[col][1]))
    spinner = re.match(r"^   > ([A-Za-z!?.,]+)", plain)
    if spinner:
        end = spinner.end(1)
        for col in range(spinner.start(1), min(len(out), end)):
            out[col] = (" ", dict(out[col][1]))
    turn_timer = re.match(r"^   (\S{15}) ((?:\d+h \d+m|\d+m \d+s|\d+s))", plain)
    if turn_timer:
        for col in range(turn_timer.start(1), min(len(out), turn_timer.end(1))):
            out[col] = (" ", dict(out[col][1]))
        for col in range(turn_timer.start(2), min(len(out), turn_timer.end(2))):
            if plain[col] != " ":
                out[col] = (" ", dict(out[col][1]))
    return out


def compare_sgr_lines(upstream_lines, blood_lines, canonical=False, normalize_placeholders=False):
    rows = []
    total = 0
    # tmux serializes SGR pen state across captured rows instead of resetting
    # it at every line boundary. Track it per side, otherwise a correctly
    # styled glyph at the start of a row can look unstyled merely because the
    # previous row ended with the same pen and tmux omitted a redundant SGR.
    left_state = dict(DEFAULT_STYLE)
    right_state = dict(DEFAULT_STYLE)
    for row, (upstream, blood) in enumerate(zip(upstream_lines, blood_lines)):
        left, left_state = parse_cells_with_state(upstream, left_state)
        right, right_state = parse_cells_with_state(blood, right_state)
        if normalize_placeholders:
            left = blank_dynamic_placeholders(left)
            right = blank_dynamic_placeholders(right)
        count = max(len(left), len(right))
        mismatches = []
        for col in range(count):
            a = left[col] if col < len(left) else (" ", {})
            b = right[col] if col < len(right) else (" ", {})
            if canonical:
                a = canonical_cell(a)
                b = canonical_cell(b)
            else:
                a = (a[0], {**DEFAULT_STYLE, **a[1]})
                b = (b[0], {**DEFAULT_STYLE, **b[1]})
            if a != b:
                mismatches.append({"col": col, "upstream": repr(a), "blood": repr(b)})
        if mismatches:
            rows.append({"row": row, "count": len(mismatches), "cells": mismatches[:20]})
            total += len(mismatches)
    extra = abs(len(upstream_lines) - len(blood_lines))
    if extra:
        total += extra
    return {"rows": len(rows), "cells": total, "details": rows}

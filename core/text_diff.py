"""The lines that differ between two texts, in a time that no text can stretch.

`difflib` alone can need hours for texts of half a megabyte, and the whole server waits.
"""

from difflib import SequenceMatcher
from typing import Any

# Lines of one side times lines of the other, for everything that one answer compares.
WORK = 40_000_000
ONE = 4_000_000
CONTEXT = 3


def split(text):
    """Only "\\n" ends a line here. Python also ends one at characters that a page shows
    like nothing, and a change of such a character would look like no change."""
    lines = text.split("\n")
    if lines[-1]:
        lines[-1] += "\n\\ No newline at end of file"
    else:
        lines.pop()
    return lines


def span(start, end):
    count = end - start
    return f"{start + 1 if count else start}" + (f",{count}" if count != 1 else "")


def unified(before, after, old_name, new_name, left=None):
    """A unified diff. Where comparing would take too long, the changed part is shown as
    removed and then added as a whole. `left` is the work that the caller still allows."""
    left = [WORK] if left is None else left
    old, new = split(before), split(after)
    if old == new:
        return ""
    head, shorter = 0, min(len(old), len(new))
    while head < shorter and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < shorter - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    a, b = old[head : len(old) - tail], new[head : len(new) - tail]
    work = len(a) * len(b)
    middle: list[Any] = [("replace", 0, len(a), 0, len(b))]
    if work <= min(ONE, left[0]):
        left[0] -= work
        middle = SequenceMatcher(None, a, b).get_opcodes()
    # The standard grouping into hunks, for steps that were found here.
    matcher: Any = SequenceMatcher(None, "", "")
    matcher.opcodes = [
        ("equal", 0, head, 0, head),
        *((kind, *(head + n for n in place)) for kind, *place in middle),
        ("equal", len(old) - tail, len(old), len(new) - tail, len(new)),
    ]
    result = [f"--- {old_name}", f"+++ {new_name}"]
    for group in matcher.get_grouped_opcodes(CONTEXT):
        first, last = group[0], group[-1]
        result.append(f"@@ -{span(first[1], last[2])} +{span(first[3], last[4])} @@")
        for kind, i, j, k, m in group:
            if kind == "equal":
                result += [" " + line for line in old[i:j]]
            else:
                result += ["-" + line for line in old[i:j]]
                result += ["+" + line for line in new[k:m]]
    return "\n".join(result)

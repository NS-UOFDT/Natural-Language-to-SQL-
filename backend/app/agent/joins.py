"""Explain table relationships and catch joins that pair unrelated key columns."""
from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Optional, Tuple

import sqlglot
from sqlglot import exp

Tables = Dict[str, Dict[str, Any]]
Column = Tuple[str, str]  # (table, column)


def _foreign_keys(tables: Tables) -> List[Tuple[Column, Column]]:
    pairs: List[Tuple[Column, Column]] = []
    for name, meta in tables.items():
        for fk in meta.get("foreign_keys", []):
            ref_table, ref_column = str(fk["references"]).split(".", 1)
            pairs.append(((name, str(fk["column"])), (ref_table, ref_column)))
    return pairs


def describe_relation(tables: Tables, start: str, goal: str) -> str:
    """Shortest foreign-key path between two ticked tables, in plain text."""
    edges: Dict[str, List[Tuple[str, str]]] = {}
    for (t1, c1), (t2, c2) in _foreign_keys(tables):
        condition = f"{t1}.{c1} = {t2}.{c2}"
        edges.setdefault(t1, []).append((t2, condition))
        edges.setdefault(t2, []).append((t1, condition))

    queue = deque([(start, [start], [])])
    seen = {start}
    while queue:
        table, path, conditions = queue.popleft()
        if table == goal:
            return f"{' -> '.join(path)}\nJoin on: {'; '.join(conditions)}"
        for neighbour, condition in edges.get(table, []):
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append((neighbour, path + [neighbour], conditions + [condition]))

    return (
        f"I found no foreign-key link between {start} and {goal} in the ticked tables. "
        "A linking table may not be ticked."
    )


def find_bad_join(sql: str, tables: Tables) -> Optional[str]:
    """Return a message if the SQL equates two key columns that are unrelated."""
    pairs = _foreign_keys(tables)
    allowed = {frozenset(pair) for pair in pairs}
    keys = {column for pair in pairs for column in pair}

    ast = sqlglot.parse_one(sql, read="postgres")
    aliases = {t.alias_or_name.lower(): t.name.lower() for t in ast.find_all(exp.Table)}

    for equals in ast.find_all(exp.EQ):
        left, right = equals.this, equals.expression
        if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
            continue
        a = (aliases.get(left.table.lower(), ""), left.name.lower())
        b = (aliases.get(right.table.lower(), ""), right.name.lower())
        # Same-named columns (two tables sharing customer_id) are a normal join.
        if a in keys and b in keys and a[1] != b[1] and frozenset((a, b)) not in allowed:
            return (
                f"Wrong join: {a[0]}.{a[1]} and {b[0]}.{b[1]} are unrelated. "
                f"{describe_relation(tables, a[0], b[0])}"
            )
    return None
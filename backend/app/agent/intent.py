"""Answer greetings and "what's in my database?" without calling the model."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from app.agent.joins import describe_relation

_GREETING = re.compile(r"(hi|hii+|hello|hey|thanks|thank you|help|what can (you|i) (do|ask))( there)?")

_LEAD = r"(?:(?:can you |could you |please |pls )?(?:show|list|tell|give|display)(?: me)? )?"
_WHAT = r"(?:(?:what|which)(?: all)?|whats)"
_TABLE = r"(?P<table>\w+)"

# Whole-message patterns: anything with filters, counts or dates goes to the model.
_PATTERNS = [
    re.compile(p)
    for p in (
        rf"{_LEAD}(?:{_WHAT} )?(?:all |the |my )*(?:tables|schema)(?: names)?(?: (?:are|is))?(?: there)?(?: (?:do (?:we|i) have|are available|available))?(?: in (?:the |my |this )?(?:database|db))?",
        rf"{_LEAD}(?:{_WHAT})(?: data| info| information)?(?: do)? (?:we|i) have(?: (?:in|on) (?:the |my |this )?(?:tables?|database|db|data))?",
        rf"{_LEAD}{_WHAT}(?: is| are)?(?: there)? in (?:the |my |this )?(?:tables?|database|db|data)",
        rf"{_LEAD}{_WHAT}(?: data)? (?:is )?(?:available|there)",
        rf"{_LEAD}{_WHAT}(?: do we have| is| are)?(?: there)? in (?:the )?{_TABLE}(?: table)?",
        rf"{_LEAD}(?:{_WHAT} )?(?:the )?(?:columns|fields)(?: are)?(?: there)?(?: (?:in|of|for) (?:the )?{_TABLE}(?: table)?)?",
        rf"(?:describe|explain)(?: the)?(?: {_TABLE})?(?: table| database| data| schema)?",
    )
]


def _describe(name: str, meta: Dict[str, Any]) -> str:
    cols = ", ".join(f"{c['name']} ({c['type']})" for c in meta.get("columns", []))
    return f"{name}: {cols}"


def answer_without_sql(prompt: str, tables: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """Return a plain-text answer, or None if the message needs a query."""
    text = prompt.lower().replace("'", "").replace("\u2019", "")
    text = " ".join(re.sub(r"[?!.,]+", " ", text).split())

    if _GREETING.fullmatch(text):
        return (
            "Ask me a question about your data, such as 'how many rows are in "
            f"{next(iter(tables), 'a table')}?', or ask 'what tables do we have?'."
        )

    # "what is the relation between orders and products"
    if re.match(
        r"(what(s| is)?|explain|describe)( the)? (relation|relationship|link|connection)\b"
        r"|how (are|is|do) .+ (related|connected|linked|relate|connect|link)\b",
        text,
    ):
        named = [name for name in tables if re.search(rf"\b{re.escape(name)}\b", text)]
        if len(named) == 2:
            return describe_relation(tables, named[0], named[1])

    for pattern in _PATTERNS:
        match = pattern.fullmatch(text)
        if not match:
            continue
        name = match.groupdict().get("table")
        if name and name not in ("table", "database", "data", "schema", "it", "this"):
            if name in tables:
                return _describe(name, tables[name])
            if name not in ("db", "tables"):
                return None
        if not tables:
            return "No tables are selected for this source."
        lines = "\n".join(_describe(n, m) for n, m in tables.items())
        return f"You can query {len(tables)} table(s):\n{lines}"

    return None
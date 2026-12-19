"""A record's quote, as an answer sends it (Heresay's `docs/decisions/ask-first.md`): the record's kind, its title, by
whom it is kept and its link, and for each field the quote rests on its label, its own name and its value. The service
sends it in that one JSON form; :func:`record_line` writes it as one line of text for a caller that shows text, each
field by its label where it has one and by its own name where it has none.

A quote from a record is never a sentence: each field stands as its label and its value.
"""

import json
from collections.abc import Mapping
from typing import Any

__all__ = ["record_line"]


def _value(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def record_line(quote: Mapping[str, Any]) -> str:
    """One line: ``<by> <kind> "<title>" (<link>): <label>: <value>; ...``. A part the quote does not carry is left
    out, so a quote of a newer form still reads."""
    head = " ".join(str(part) for part in (quote.get("by"), quote.get("kind")) if part)
    if quote.get("title"):
        head = f'{head} "{quote["title"]}"' if head else f'"{quote["title"]}"'
    if quote.get("link"):
        head = f"{head} ({quote['link']})"
    fields = [
        f"{field.get('label') or field.get('name')}: {_value(field.get('value'))}"
        for field in quote.get("fields") or ()
        if isinstance(field, Mapping)
    ]
    return f"{head}: {'; '.join(fields)}" if fields else head

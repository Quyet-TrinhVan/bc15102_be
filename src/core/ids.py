"""Identifiers at the API boundary.

Database primary keys are ``BIGINT``; the frontend treats every id as an opaque
string. Responses send ids as decimal strings; requests accept decimal strings
(or JSON integers) in body and query fields.

- Body/query references use ``EntityId``: malformed values are a 422.
- Path ids are parsed with ``parse_path_id``: a malformed id cannot exist, so the
  service answers 404 like for any unknown id.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BeforeValidator, WithJsonSchema

_MAX_BIGINT = 2**63 - 1
_DIGITS = re.compile(r"^[1-9][0-9]{0,18}$")


def parse_path_id(value: str) -> int | None:
    """Positive BIGINT from a decimal string, else ``None``."""
    if not _DIGITS.fullmatch(value):
        return None
    number = int(value)
    return number if number <= _MAX_BIGINT else None


def _to_entity_id(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("must be an id string")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError("must be an id string")
    parsed = parse_path_id(value.strip())
    if parsed is None:
        raise ValueError("must be a positive numeric id")
    return parsed


EntityId = Annotated[
    int,
    BeforeValidator(_to_entity_id),
    WithJsonSchema({"type": "string", "pattern": _DIGITS.pattern, "examples": ["1"]}),
]


def to_api_id(value: int) -> str:
    return str(value)

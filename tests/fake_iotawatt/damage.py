"""Damage an answer of the fake IoTaWatt at random (issue #217).

The same ``random.Random`` seed always damages the same answer the same way.
"""

from __future__ import annotations

from copy import deepcopy
import json
import random
from typing import Any

# Values that do not belong where the device would put a number or a text.
_JUNK: tuple[Any, ...] = (
    None,
    True,
    False,
    "",
    "abc",
    "0.5",
    " 12",
    "NaN",
    "1e999",
    "x" * 300,
    "Watts",
    "Volts",
    "PF",
    "total",
    [],
    [1, 2],
    ["a"],
    {},
    {"a": 1},
    0,
    -1,
    2,
    1e17,
    -1e17,
    9.7e18,
    10**400,
    float("nan"),
    float("inf"),
)


def _paths(node: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """List the way to every value in a JSON document, the document included."""
    found = [path]
    if isinstance(node, dict):
        for key, child in node.items():
            found += _paths(child, (*path, key))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            found += _paths(child, (*path, index))
    return found


def _damage_value(rng: random.Random, document: Any) -> Any:
    """Replace, remove, repeat or add one value and return the document."""
    path = rng.choice(_paths(document))
    action = rng.choice(("replace", "replace", "replace", "remove", "repeat", "add"))
    # Copies, so a list is never damaged twice or put inside itself.
    junk = deepcopy(rng.choice(_JUNK))
    if not path:
        return junk
    parent = document
    for step in path[:-1]:
        parent = parent[step]
    key = path[-1]
    if action == "remove":
        del parent[key]
    elif action == "repeat" and isinstance(parent, list):
        parent.insert(key, deepcopy(parent[key]))
    elif action == "add" and isinstance(parent, list):
        parent.insert(key, junk)
    elif action == "add":
        parent[rng.choice(("error", "name", "extra"))] = junk
    else:
        parent[key] = junk
    return document


def _damage_bytes(rng: random.Random, body: bytes) -> bytes:
    """Change, insert or cut bytes."""
    at = rng.randrange(len(body) + 1)
    action = rng.choice(("change", "insert", "remove", "cut"))
    if action == "cut":
        return body[:at]
    if action == "remove":
        return body[:at] + body[at + rng.randint(1, 20) :]
    noise = bytes(rng.randrange(256) for _ in range(rng.randint(1, 4)))
    skip = len(noise) if action == "change" else 0
    return body[:at] + noise + body[at + skip :]


def damage(rng: random.Random, body: bytes) -> bytes:
    """Return ``body``, a JSON answer, with one to three random damages."""
    if rng.random() < 0.25:
        return _damage_bytes(rng, body)
    document = json.loads(body)
    for _ in range(rng.choice((1, 1, 1, 2, 3))):
        document = _damage_value(rng, document)
    return json.dumps(document, separators=(",", ":")).encode()

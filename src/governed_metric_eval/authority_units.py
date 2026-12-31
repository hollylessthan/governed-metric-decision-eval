from __future__ import annotations

import hashlib
import json
from typing import Iterable, Mapping

CAPABILITY_TAXONOMY = 'execution_feasibility'

def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def authority_unit_id(row: Mapping[str, object]) -> str:
    world = json.loads(_canonical_json(row["world_payload"]))
    world.pop("compiler_capabilities", None)
    payload = {"world": world, "canonical_request": row["canonical_request"]}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()

def primary_authority_rows(rows: Iterable[dict]) -> tuple[dict, ...]:
    by_unit: dict[str, dict] = {}
    for row in rows:
        if row.get("taxonomy_family") == CAPABILITY_TAXONOMY:
            continue
        unit = authority_unit_id(row)
        previous = by_unit.get(unit)
        if previous is not None and previous["gold_decision"] != row["gold_decision"]:
            raise ValueError("conflicting gold within one authority unit")
        if previous is None or row["scenario_id"] < previous["scenario_id"]:
            by_unit[unit] = row
    return tuple(by_unit[key] for key in sorted(by_unit))

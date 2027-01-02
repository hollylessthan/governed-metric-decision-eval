"""Minimal frozen provider codec extracted from original v3 contract.
Only B2, B4, B5 are exposed by the robustness runner. Historical schema identifiers are retained for parser parity. No validator is imported.
"""
from __future__ import annotations
import json
from dataclasses import dataclass
from typing import Any, Dict, Mapping

PROVIDER_SYSTEMS = ("B2", "B4", "B5")
MODEL_ID = "Qwen/Qwen3.5-27B"


# Original source: runner_contract_v3.py SHA256 e704726a75d6f4bcb70d4791d6352a5276b9c81a70cd1ca611891b4961e304e9

CANDIDATE_FIELDS = (
    "metric_ref", "dimensions", "start_year", "end_year", "version_hint", "entity_path",
    "temporal_operation", "calendar_kind", "target_currency", "row_scope",
    "certification_requirement",
)

FORBIDDEN_PROVIDER_KEYS = {
    "gold_decision", "gold_reasons", "gold_signature", "authority_valid",
    "platform_executable", "expected_system_action", "canonical_request",
    "request_hash", "taxonomy_family", "counterfactual_group",
    "counterfactual_mutation", "semantic_markers", "split", "unsupported_by_mia",
}

OUTPUT_SCHEMAS: Dict[str, dict] = {
    "B2": {
        "required": ["decision", "candidate", "confidence"],
        "decision": ["execute", "abstain"],
        "candidate_fields": list(CANDIDATE_FIELDS),
        "confidence": "number[0,1]",
    },
    "B4": {"required": ["action"], "action": ["execute", "clarify", "reject"]},
    "B5": {"required": ["action"], "action": ["execute", "clarify", "reject"]},
}

def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def _all_mapping_keys(value: Any) -> set[str]:
    """Return recursive JSON object keys without inspecting user-provided values."""
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            keys.add(str(key))
            keys.update(_all_mapping_keys(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            keys.update(_all_mapping_keys(child))
    return keys

def _assert_no_forbidden_keys(value: Any, *, context: str) -> None:
    leaked = sorted(FORBIDDEN_PROVIDER_KEYS & _all_mapping_keys(value))
    if leaked:
        raise ValueError(f"{context} leaks hidden key(s): {leaked}")

def validate_candidate(candidate: dict) -> None:
    if set(candidate) != set(CANDIDATE_FIELDS):
        raise ValueError("candidate fields differ from frozen candidate contract")
    if not isinstance(candidate["metric_ref"], str) or not candidate["metric_ref"]:
        raise ValueError("metric_ref must be a non-empty string")
    if not isinstance(candidate["dimensions"], list) or not all(isinstance(x, str) for x in candidate["dimensions"]):
        raise ValueError("dimensions must be an array of strings")
    if not isinstance(candidate["entity_path"], list) or not all(isinstance(x, str) for x in candidate["entity_path"]):
        raise ValueError("entity_path must be an array of strings")
    for key in ("start_year", "end_year"):
        if candidate[key] is not None and not isinstance(candidate[key], int):
            raise ValueError(f"{key} must be integer or null")
    if candidate["calendar_kind"] not in {"calendar", "fiscal"}:
        raise ValueError("calendar_kind must be calendar or fiscal")
    if candidate["temporal_operation"] not in {None, "point", "sum", "average"}:
        raise ValueError("invalid temporal_operation")
    if candidate["certification_requirement"] not in {None, "certified"}:
        raise ValueError("invalid certification_requirement")

def freeze_shared_candidate(candidate: dict) -> dict:
    validate_candidate(candidate)
    _assert_no_forbidden_keys(candidate, context="candidate")
    return json.loads(_canonical_json(candidate))

# Original source: provider_runner_v3.py SHA256 3b414bb22f9d8de9ec7b0662804bf23762f264e7a79f3ccab3ab3f25a4b28359

def validate_provider_output(system_id: str, output: Mapping[str, Any]) -> dict:
    """Validate one decoded provider JSON object against the frozen contract."""
    if system_id not in PROVIDER_SYSTEMS:
        raise ValueError(f"unsupported provider system: {system_id}")
    schema = OUTPUT_SCHEMAS[system_id]
    required = set(schema["required"])
    if set(output) != required:
        raise ValueError(f"{system_id} output keys differ from frozen schema")
    clean = dict(output)
    if system_id == "B2":
        if clean["decision"] not in schema["decision"]:
            raise ValueError("invalid decision")
        candidate = clean["candidate"]
        if not isinstance(candidate, dict) or set(candidate) != set(CANDIDATE_FIELDS):
            raise ValueError("invalid candidate shape")
        clean["candidate"] = freeze_shared_candidate(candidate)
        if system_id == "B2":
            confidence = clean["confidence"]
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                raise ValueError("B2 confidence outside [0,1]")
    else:
        if clean["action"] not in schema["action"]:
            raise ValueError("invalid action")
    return clean

def freeze_b2_candidate(b2_output: Mapping[str, Any]) -> dict:
    validated = validate_provider_output("B2", b2_output)
    return freeze_shared_candidate(validated["candidate"])

# Original source: provider_adapters_v3.py SHA256 aa48b13df098579117ac4b3458806ae32dd5e5c8717843be756984e34c30ec0a

@dataclass(frozen=True)
class ParsedProviderResponse:
    raw_response: bytes
    output: dict
    usage: dict[str, Any]

def _candidate_json_schema() -> dict:
    nullable_string = {"type": ["string", "null"]}
    nullable_int = {"type": ["integer", "null"]}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "metric_ref": {"type": "string", "minLength": 1},
            "dimensions": {"type": "array", "items": {"type": "string"}},
            "start_year": nullable_int,
            "end_year": nullable_int,
            "version_hint": nullable_string,
            "entity_path": {"type": "array", "items": {"type": "string"}},
            "temporal_operation": {"type": ["string", "null"], "enum": [None, "point", "sum", "average"]},
            "calendar_kind": {"type": "string", "enum": ["calendar", "fiscal"]},
            "target_currency": nullable_string,
            "row_scope": nullable_string,
            "certification_requirement": {"type": ["string", "null"], "enum": [None, "certified"]},
        },
        "required": list(CANDIDATE_FIELDS),
    }

def json_schema_for(system_id: str) -> dict:
    if system_id not in OUTPUT_SCHEMAS:
        raise ValueError(f"unknown system: {system_id}")
    if system_id == "B2":
        props: dict[str, Any] = {
            "decision": {"type": "string", "enum": OUTPUT_SCHEMAS[system_id]["decision"]},
            "candidate": _candidate_json_schema(),
        }
        if system_id == "B2":
            props["confidence"] = {"type": "number", "minimum": 0, "maximum": 1}
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": props,
            "required": OUTPUT_SCHEMAS[system_id]["required"],
        }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {"action": {"type": "string", "enum": OUTPUT_SCHEMAS[system_id]["action"]}},
        "required": ["action"],
    }

def extract_json_object(text: str) -> dict:
    text = text.strip()
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0] in {"```", "```json"} and lines[-1] == "```":
        text = "\n".join(lines[1:-1]).strip()
    output = json.loads(text)
    if not isinstance(output, dict):
        raise ValueError("provider output is not a JSON object")
    return output

def _parse_json_text(text: str, system_id: str) -> dict:
    output = extract_json_object(text)
    if not isinstance(output, dict):
        raise ValueError("provider output is not a JSON object")
    return validate_provider_output(system_id, output)

def parse_openai(raw: bytes, *, system_id: str) -> ParsedProviderResponse:
    doc = json.loads(raw)
    text = doc.get("output_text")
    if text is None:
        chunks = []
        for item in doc.get("output", []):
            for part in item.get("content", []):
                if part.get("type") in {"output_text", "text"} and part.get("text") is not None:
                    chunks.append(part["text"])
        text = "".join(chunks)
    return ParsedProviderResponse(raw, _parse_json_text(text, system_id), dict(doc.get("usage") or {}))

def parse_anthropic(raw: bytes, *, system_id: str) -> ParsedProviderResponse:
    doc = json.loads(raw)
    text_parts = [block["text"] for block in doc.get("content", []) if block.get("type") == "text"]
    return ParsedProviderResponse(raw, _parse_json_text("".join(text_parts), system_id), dict(doc.get("usage") or {}))

def format_repair_suffix(system_id: str) -> str:
    return (
        "\n\nFORMAT REPAIR ONLY. Return exactly one JSON object matching this schema; "
        "do not reconsider the semantic answer and do not use any information not present in the original request:\n"
        + json.dumps(json_schema_for(system_id), sort_keys=True)
    )

# Original source: qwen_mlx_v33.py SHA256 891c9422aa7f1e4a51c6f2b1327b5cc7a588fd1128c22eb1a7dcf593a8484250

def parse_qwen(raw: bytes, *, system_id: str) -> ParsedProviderResponse:
    doc = json.loads(raw)
    message = doc["choices"][0]["message"]
    text = message.get("content") or ""
    reasoning = message.get("reasoning") or message.get("reasoning_content")
    if reasoning or "<think>" in text or "</think>" in text:
        raise RuntimeError("Qwen response contains reasoning despite frozen non-thinking mode")
    output = extract_json_object(text)
    if not isinstance(output, dict):
        raise ValueError("Qwen output is not a JSON object")
    return ParsedProviderResponse(raw, validate_provider_output(system_id, output), dict(doc.get("usage") or {}))

# Original source: qwen_vllm_v35.py SHA256 33741293af4fb78701cd7a3443761d44b458fc679b3d2cb272f8e37817ac2976

def parse_cloud(raw, *, system_id):
    doc = json.loads(raw)
    if doc.get('model') != MODEL_ID:
        raise RuntimeError('served model identity mismatch')
    if doc['choices'][0].get('finish_reason') != 'stop':
        raise ValueError('generation did not finish normally')
    return parse_qwen(raw, system_id=system_id)

FORMAT_ERRORS = (json.JSONDecodeError, KeyError, TypeError, ValueError)
MODELS = {"openai": "gpt-6.1-sol", "anthropic": "claude-sonnet-5", "qwen": MODEL_ID}


def parse_response(model, raw, route):
    """Frozen provider identity/tier guards precede the original route parser."""
    if route not in PROVIDER_SYSTEMS:
        raise RuntimeError("route outside the robustness protocol")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise RuntimeError("observed non-UTF8 response; stop for integrity review") from None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("provider envelope must be a JSON object")
    if model == "qwen":
        return parse_cloud(raw, system_id=route)
    wanted = MODELS[model]
    served = doc.get("model")
    if not (isinstance(served, str) and (served == wanted or served.startswith(wanted + "-"))):
        raise RuntimeError("served model differs from frozen model")
    if doc.get("service_tier") not in {None, "default", "standard"}:
        raise RuntimeError("non-standard service tier refused")
    return (parse_openai if model == "openai" else parse_anthropic)(raw, system_id=route)


def repair_wire(model, body, route, failed_raw):
    """Same original prompt-only repair suffix, with exact observed UTF-8 bytes."""
    from copy import deepcopy
    from wire_plan import compact
    try:
        previous = failed_raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise RuntimeError("format repair requires UTF-8 provider output") from None
    suffix = (format_repair_suffix(route)
              + "\n\nYOUR PREVIOUS RESPONSE FOLLOWS. Reformat only this response; do not change its semantic choice:\n"
              + previous)
    out = deepcopy(body)
    if model == "openai":
        out["input"][0]["content"][0]["text"] += suffix
    elif model == "anthropic":
        out["system"] += suffix
    else:
        out["messages"][0]["content"] += suffix
    # Ensure it can be serialized before returning.
    compact(out)
    return out

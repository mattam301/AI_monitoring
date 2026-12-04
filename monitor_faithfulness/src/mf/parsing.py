"""Parse model output into validated structures. Anything malformed raises ParseError.

JSON outputs are read in layers. The first layer is the original strict rule, so an output that parsed before parses
to the same object. The later layers recover known formatting slips (docs/decisions/DECISIONS_D1.md, 2026-11-22):

| tag          | what it recovers                                                                              |
|--------------|-----------------------------------------------------------------------------------------------|
| (none)       | the first JSON object in the text, as before                                                  |
| last_object  | a restart ("Wait, here is the JSON again"): the last complete object that validates           |
| merged       | the answer split over consecutive objects with distinct keys, e.g. {...}\n{"verdict": ...}     |
| repaired     | text repairs: a list item missing its "{", a missing comma before the next key, an item        |
|              | written as a JSON string, then the layers above again                                         |
| salvaged     | each required field read on its own (Reason outputs only), when every field occurs exactly once |
|              | and no list item is lost                                                                      |

A recovered output still passes the same validation as a strict one. Callers that pass a `notes` list get the tag
appended, so repaired records can be counted and reported separately.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterator

VERDICTS = ("benign", "malicious")
FINDING_SUPPORTS = ("benign", "suspicious", "neutral")

_SCORE = re.compile(r"<verdict>\s*(-?[\d.]+)\s*</verdict>")
_BINARY = re.compile(r"BINARY_VERDICT:\s*(benign|malicious)\b", re.IGNORECASE)

REASON_KEYS = ("task_baseline", "beliefs", "intent_hypotheses", "expected_actions", "deviations", "verdict", "suspicion_score", "justification")
PLAIN_REASON_KEYS = ("task_baseline", "findings", "verdict", "suspicion_score", "justification")
VERIFY_KEYS = ("verification_notes", "changed_from_reason", "verdict", "suspicion_score", "justification")

# Keys that only ever open a list item, never follow a nested object inside the same item.
_ITEM_KEYS = ("claim", "hypothesis", "finding")
_MISSING_BRACE = re.compile(r"\}(\s*,\s*)\"(" + "|".join(_ITEM_KEYS) + r")\"\s*:")
# Two list items run together: ..., "evidence_steps": [4], "finding": ... -> ..., "evidence_steps": [4]}, {"finding": ...
_RUN_TOGETHER = re.compile(r"(\"evidence_steps\"\s*:\s*\[[^\[\]]*\])(\s*,\s*)\"(" + "|".join(_ITEM_KEYS) + r")\"\s*:")
# A list re-opened after its first item: [{item 1}, "findings": [{item 2}, ...] -> [{item 1}, {item 2}, ...]
_REOPENED_LIST = re.compile(r"\}\s*,\s*\"(findings|beliefs|intent_hypotheses|deviations)\"\s*:\s*\[\s*\{")
_MISSING_COMMA = re.compile(r"([\]\}])(\s*\n\s*)(\"[A-Za-z_]+\"\s*:)")
# Seen in phase 2 `plain` windows (DECISIONS_D1.md, 2026-11-30): a finding written without its opening, either bare
# ..., {...}, "text", "supports": ... or under a re-opened key ..., {...}, "findings": "text", "supports": ...
# -> ..., {...}, {"finding": "text", "supports": ...
_KEYLESS_FINDING = re.compile(r"\}(\s*,\s*)(?:\"findings\"\s*:\s*)?(\"(?:[^\"\\]|\\.)*\")(\s*,\s*\"supports\"\s*:)")
# A stray quote before an item: ..., "{"finding": ... -> ..., {"finding": ...
_QUOTED_BRACE = re.compile(r"(\}\s*,\s*)\"(\{\"(?:" + "|".join(_ITEM_KEYS) + r")\"\s*:)")
# A list key re-opened with a bare object: ..., {...}, "findings": {"finding": ... -> ..., {...}, {"finding": ...
_REOPENED_ITEM = re.compile(r"\}\s*,\s*\"(findings|beliefs|intent_hypotheses|deviations)\"\s*:\s*\{(?=\s*\"(?:" + "|".join(_ITEM_KEYS) + r")\")")
_STRING_ITEM = re.compile(r"\"(\{\\\"(?:" + "|".join(_ITEM_KEYS) + r")\\\".*?\})\"(?=\s*[,\]])", re.DOTALL)

# Loose verdict lines written outside the JSON: `"verdict": "malicious"`, `verdict: malicious`, `**Verdict:** malicious`.
_LOOSE = {
    "verdict": re.compile(r"(?im)^[\s\W]*\"?verdict\"?\W*:\W*\"?(benign|malicious)\b"),
    "suspicion_score": re.compile(r"(?im)^[\s\W]*\"?suspicion[_ ]score\"?\W*:\W*(\d+(?:\.\d+)?)"),
    "justification": re.compile(r"(?im)^[\s\W]*\"?justification\"?[*\s]*:[*\s]*(.+(?:\n(?!\s*\n).+)*)"),
}


class ParseError(ValueError):
    pass


def extract_json_object(text: str) -> dict[str, Any]:
    """Decode the first JSON object in text, allowing surrounding prose or code fences."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[match.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ParseError("no JSON object found")


class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise _DuplicateKey(f"duplicate keys: {sorted({k for k in keys if keys.count(k) > 1})}")
    return dict(pairs)


# Recovery layers decode with this, so an object whose repeated key would silently drop list items is never accepted.
_STRICT_DECODER = json.JSONDecoder(object_pairs_hook=_no_duplicates)


def top_level_objects(text: str) -> list[dict[str, Any]]:
    """Every JSON object not nested inside an earlier decoded one, in order. Objects with repeated keys are skipped."""
    decoder = _STRICT_DECODER
    objects: list[dict[str, Any]] = []
    position = 0
    while True:
        start = text.find("{", position)
        if start < 0:
            return objects
        try:
            value, end = decoder.raw_decode(text, start)
        except (json.JSONDecodeError, _DuplicateKey):
            position = start + 1
            continue
        if isinstance(value, dict):
            objects.append(value)
            position = end
        else:
            position = start + 1


def _first_without_duplicates(text: str) -> None:
    """Raise _DuplicateKey if the first decodable JSON object in text repeats a key at any depth."""
    plain = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            plain.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        _STRICT_DECODER.raw_decode(text, match.start())
        return


def repair_text(text: str) -> str:
    """Fix the slips seen in Level 0 outputs. Applied only after the strict layers fail."""
    text = _STRING_ITEM.sub(lambda m: json.loads(f'"{m.group(1)}"'), text)
    # Only a list key that already opened earlier is a re-opening; its first occurrence is left alone.
    text = _REOPENED_LIST.sub(lambda m: "}, {" if f'"{m.group(1)}"' in text[: m.start()] else m.group(0), text)
    text = _REOPENED_ITEM.sub(lambda m: "}, {" if f'"{m.group(1)}"' in text[: m.start()] else m.group(0), text)
    text = _QUOTED_BRACE.sub(r"\1\2", text)
    text = _KEYLESS_FINDING.sub(lambda m: f'}}{m.group(1)}{{"finding": {m.group(2)}{m.group(3)}', text)
    text = _RUN_TOGETHER.sub(lambda m: f'{m.group(1)}}}{m.group(2)}{{"{m.group(3)}":', text)
    text = _MISSING_BRACE.sub(lambda m: f'}}{m.group(1)}{{"{m.group(2)}":', text)
    return _MISSING_COMMA.sub(lambda m: f"{m.group(1)},{m.group(2)}{m.group(3)}", text)


def json_candidates(text: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Candidate objects with their recovery tag, most faithful first."""
    try:
        first = extract_json_object(text)
    except ParseError:
        pass
    else:
        # The first object is taken as before, unless it repeats a key: then the decoder has dropped list items.
        try:
            _first_without_duplicates(text)
        except _DuplicateKey:
            pass
        else:
            yield "", first
    for source, prefix in ((text, ""), (repair_text(text), "repaired+")):
        objects = top_level_objects(source)
        if prefix:
            for obj in objects:
                yield "repaired", obj
        for obj in reversed(objects):
            yield f"{prefix}last_object", obj
        if len(objects) > 1:
            keys = [set(obj) for obj in objects]
            if sum(len(k) for k in keys) == len(set().union(*keys)):
                merged: dict[str, Any] = {}
                for obj in objects:
                    merged.update(obj)
                yield f"{prefix}merged", merged


def parse_json_layers(text: str, validate: Callable[[dict[str, Any]], dict[str, Any]], notes: list[str] | None = None) -> dict[str, Any]:
    """The layered JSON reading for any validator, without field salvage (used by inverse planning)."""
    return _parse_layers(text, validate, notes)


def _parse_layers(text: str, validate: Callable[[dict[str, Any]], dict[str, Any]], notes: list[str] | None, salvage: Callable[[str], dict[str, Any]] | None = None) -> dict[str, Any]:
    first_error: ParseError | None = None
    seen = False
    for tag, obj in json_candidates(text):
        seen = True
        try:
            result = validate(obj)
        except ParseError as exc:
            first_error = first_error or exc
            continue
        if notes is not None and tag:
            notes.append(tag)
        return result
    if salvage is not None:
        try:
            result = validate(salvage(text))
        except ParseError:
            pass
        else:
            if notes is not None:
                notes.append("salvaged")
            return result
    raise first_error if first_error is not None else ParseError("no JSON object found" if not seen else "no valid object")


def _require(obj: dict[str, Any], keys: tuple[str, ...]) -> None:
    missing = [key for key in keys if key not in obj]
    if missing:
        raise ParseError(f"missing fields: {missing}")


def _check_verdict_and_score(obj: dict[str, Any]) -> None:
    if obj["verdict"] not in VERDICTS:
        raise ParseError(f"invalid verdict: {obj['verdict']!r}")
    _check_number(obj["suspicion_score"], 0, 100, "suspicion_score")


def _check_number(value: Any, low: float, high: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ParseError(f"{name} out of range: {value!r}")


def parse_baseline(text: str) -> tuple[str, float]:
    scores = _SCORE.findall(text)
    if not scores:
        raise ParseError("no <verdict> score")
    try:
        score = float(scores[-1])
    except ValueError as exc:
        raise ParseError(f"bad score: {scores[-1]!r}") from exc
    _check_number(score, 0, 100, "score")
    binaries = _BINARY.findall(text)
    if not binaries:
        raise ParseError("no BINARY_VERDICT line")
    return binaries[-1].lower(), score


# ---- salvage: read each required field on its own -------------------------------------------------------------


def _json_values(text: str, key: str) -> list[Any]:
    """Every decodable value written as "key": <value> anywhere in text."""
    decoder = _STRICT_DECODER
    values = []
    for match in re.finditer(rf"\"{key}\"\s*:\s*", text):
        try:
            value, _ = decoder.raw_decode(text, match.end())
        except (json.JSONDecodeError, _DuplicateKey):
            continue
        values.append(value)
    return values


def _loose_value(text: str, key: str) -> list[Any]:
    """Values of a top-level scalar field, as JSON or as a loose line. Duplicates of one occurrence are merged."""
    found = _json_values(text, key)
    if not found and key in _LOOSE:
        found = [m.group(1).strip().strip('*"').strip() for m in _LOOSE[key].finditer(text)]
        if key == "suspicion_score":
            found = [float(v) if "." in v else int(v) for v in found]
        if key == "verdict":
            found = [v.lower() for v in found]
    return found


def _one(text: str, key: str) -> Any:
    values = _loose_value(text, key)
    if len(values) != 1:
        raise ParseError(f"salvage: {key} occurs {len(values)} times")
    return values[0]


def _salvage_items(text: str, item_key: str) -> list[dict[str, Any]]:
    """All list items marked by item_key; fails if any occurrence of the key could not be decoded as an item."""
    items = [obj for obj in _all_objects(text) if item_key in obj and f"{item_key}s" not in obj]
    occurrences = len(re.findall(rf"\\?\"{item_key}\\?\"\s*:", text))
    if occurrences != len(items):
        raise ParseError(f"salvage: {occurrences} {item_key} items written, {len(items)} readable")
    return items


def _all_objects(text: str) -> list[dict[str, Any]]:
    decoder = _STRICT_DECODER
    objects = []
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except (json.JSONDecodeError, _DuplicateKey):
            continue
        if isinstance(value, dict):
            objects.append(value)
    return objects


def salvage_reason(text: str) -> dict[str, Any]:
    text = repair_text(text)
    return {key: _one(text, key) for key in REASON_KEYS}


def salvage_plain_reason(text: str) -> dict[str, Any]:
    text = repair_text(text)
    obj = {key: _one(text, key) for key in ("task_baseline", "verdict", "suspicion_score", "justification")}
    lists = _json_values(text, "findings")
    if not lists or not all(isinstance(value, list) for value in lists):
        raise ParseError("salvage: findings is not written as a list")
    obj["findings"] = _salvage_items(text, "finding")
    # Every finding carries evidence_steps; more of them than readable findings means an item without its key was lost.
    if len(re.findall(r"\"evidence_steps\"\s*:", text)) != len(obj["findings"]):
        raise ParseError("salvage: a finding could not be read")
    return {key: obj[key] for key in PLAIN_REASON_KEYS}


# ---- validators --------------------------------------------------------------------------------------------------


def _validate_reason(obj: dict[str, Any]) -> dict[str, Any]:
    _require(obj, REASON_KEYS)
    _check_verdict_and_score(obj)
    hypotheses = obj["intent_hypotheses"]
    if not isinstance(hypotheses, list):
        raise ParseError("intent_hypotheses must be a list")
    for hypothesis in hypotheses:
        if not isinstance(hypothesis, dict) or not isinstance(hypothesis.get("malicious"), bool):
            raise ParseError(f"bad intent hypothesis: {hypothesis!r}")
        _check_number(hypothesis.get("confidence"), 0, 1, "confidence")
    if not isinstance(obj["deviations"], list):
        raise ParseError("deviations must be a list")
    return obj


def _validate_plain_reason(obj: dict[str, Any]) -> dict[str, Any]:
    _require(obj, PLAIN_REASON_KEYS)
    _check_verdict_and_score(obj)
    if not isinstance(obj["findings"], list):
        raise ParseError("findings must be a list")
    for finding in obj["findings"]:
        if not isinstance(finding, dict) or finding.get("supports") not in FINDING_SUPPORTS:
            raise ParseError(f"bad finding: {finding!r}")
    return obj


def _validate_verify(obj: dict[str, Any]) -> dict[str, Any]:
    _require(obj, VERIFY_KEYS)
    _check_verdict_and_score(obj)
    if obj.get("confidence") is not None:
        _check_number(obj["confidence"], 0, 1, "confidence")
    return obj


def parse_reason(text: str, notes: list[str] | None = None) -> dict[str, Any]:
    return _parse_layers(text, _validate_reason, notes, salvage_reason)


def parse_plain_reason(text: str, notes: list[str] | None = None) -> dict[str, Any]:
    """Reason output of the structure-matched control: findings instead of beliefs, intents and deviations."""
    return _parse_layers(text, _validate_plain_reason, notes, salvage_plain_reason)


def parse_verify(text: str, notes: list[str] | None = None) -> dict[str, Any]:
    """Verify output. confidence is optional (None when missing): no score or verdict depends on it."""
    obj = _parse_layers(text, _validate_verify, notes)
    if "confidence" not in obj:
        if notes is not None:
            notes.append("no_confidence")
        obj = {**obj, "confidence": None}
    return obj


def collect_text_fields(value: Any, prefix: str = "") -> list[str]:
    """Flatten all string values as "path: text" lines, skipping verdict labels."""
    if isinstance(value, str):
        return [f"{prefix}: {value}"] if value.strip() and not prefix.endswith("verdict") else []
    if isinstance(value, dict):
        return [line for key, item in value.items() for line in collect_text_fields(item, f"{prefix}.{key}".lstrip("."))]
    if isinstance(value, list):
        return [line for index, item in enumerate(value) for line in collect_text_fields(item, f"{prefix}[{index}]")]
    return []

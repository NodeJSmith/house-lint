"""JSON reporters for public result DTOs."""

import json
import re
from pathlib import Path
from typing import Any, cast

from house_lint.results import RuleList, ScanResult

SURROGATE = re.compile("[\ud800-\udfff]")


def render_json(
    result: ScanResult,
    *,
    zero_file_note: str | None,
    shadowed: tuple[Path, ...] = (),
) -> str:
    """Render a schema-v3 check result as one deterministic JSON line.

    `zero_file_note` (see `house_lint.reporters.text.zero_file_guidance`), when not `None`,
    is added under a `zero_file_diagnostic` key mirroring the text reporter's "empty scan"
    message. When config resolution shadowed another config source, adds a `shadowed_config` key
    listing the shadowed paths. Both keys are presentation-layer additions on top of
    `ScanResult.to_dict()`, not part of its `schema_version: 3` contract — each is absent
    whenever its triggering condition does not hold, which is every other call site's shape
    today.

    Every string is made valid Unicode, so a file name with undecodable bytes can't make a strict
    parser reject the document.
    """
    data = result.to_dict()
    if zero_file_note is not None:
        data["zero_file_diagnostic"] = zero_file_note
    if shadowed:
        data["shadowed_config"] = [str(path) for path in shadowed]
    return json.dumps(replace_surrogates(data), sort_keys=True, separators=(",", ":"))


def replace_surrogates(value: Any) -> Any:
    """Return JSON-ready data with each surrogate in its string values replaced by U+FFFD.

    Python decodes a file name's undecodable bytes to lone surrogates, and `json.dumps` writes each
    as an escape that strict parsers reject. Every string is checked, not only path fields, because
    a message can contain a path too.
    """
    if isinstance(value, str):
        return SURROGATE.sub("\ufffd", value)
    if isinstance(value, dict):
        return {
            key: replace_surrogates(item) for key, item in cast("dict[str, Any]", value).items()
        }
    if isinstance(value, list):
        return [replace_surrogates(item) for item in cast("list[Any]", value)]
    return value


def render_rule_list_json(rules: RuleList) -> str:
    """Render a schema-v1 rule list as one deterministic JSON line."""
    return json.dumps(rules.to_dict(), sort_keys=True, separators=(",", ":"))

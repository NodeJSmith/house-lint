"""The table of built-in rules: the single source of truth for what each rule is and how it runs.

Adding a rule takes its module under `rules/` and one row here. A rule is either a file rule,
run once per scanned file, or a project rule, run once per scan on the scanned file set.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Generic, Literal, Protocol, TypeVar

import msgspec

from house_lint.analysis import CandidateFinding
from house_lint.language import Language
from house_lint.matching import BaseMatcher, match_by_key
from house_lint.project_rule import ProjectCandidate
from house_lint.python_source import PythonSource
from house_lint.rules import (
    constants_position,
    duplicate_code,
    exception_names,
    file_length,
    lazy_imports,
    llm_cruft,
    spec_tokens,
    type_checking_position,
    type_ignore,
)
from house_lint.rules.duplicate_code import HSL104Options
from house_lint.rules.exception_names import HSL103Options
from house_lint.rules.file_length import HSL102Options
from house_lint.rules.options import RuleOptions
from house_lint.rules.spec_tokens import HSL101Options
from house_lint.source import LoadedFile

OptionsT = TypeVar("OptionsT")
ConfigurableOptionsT = TypeVar("ConfigurableOptionsT", bound=RuleOptions)
Enablement = Literal["default", "opt-in", "always"]
OptionsT_contra = TypeVar("OptionsT_contra", contravariant=True)
RuleT = TypeVar("RuleT", bound="Rule")
# A file rule's detector takes a `PythonSource`, so Python is all a file rule can handle. HSL901
# reports on pragmas, which only Python files have, so it declares the same set.
_FILE_RULE_LANGUAGES = frozenset({Language.PYTHON})
# Reported by the suppression engine, not a detector; see `suppressions.apply_suppressions`.
STALE_SUPPRESSION_RULE_ID = "HSL901"


class Detector(Protocol[OptionsT_contra]):
    def __call__(
        self, source: PythonSource, options: OptionsT_contra, *, limit: int | None = None
    ) -> list[CandidateFinding]: ...


class ProjectRun(Protocol[OptionsT_contra]):
    def __call__(
        self, files: tuple[LoadedFile, ...], options: OptionsT_contra, *, debug: bool
    ) -> list[ProjectCandidate]: ...


def unchanged(text: str) -> str:
    return text


@dataclass(frozen=True)
class Rule:
    """Fixed metadata for one built-in house rule.

    `languages` are the languages whose files the rule applies to, which decides discovery and
    which files' results it joins. HSL900 declares none: it always runs, validates pragmas in every
    scanned file, and never brings a language into a scan. HSL901 declares Python, so selecting it
    alone still discovers the Python files whose pragmas it checks.
    `base_match` pairs the rule's findings across `--base`'s two scans. `base_compared` turns a
    file's decoded text into what those findings are compared on, keeping every line and byte column
    in place, for a rule that ignores part of the source.
    """

    id: str
    name: str
    description: str
    enablement: Enablement
    languages: frozenset[Language] = field(kw_only=True)
    base_match: BaseMatcher = field(default=match_by_key, kw_only=True)
    base_compared: Callable[[str], str] = field(default=unchanged, kw_only=True)


@dataclass(frozen=True)
class FileRule(Rule, Generic[OptionsT]):
    """A rule that runs once per scanned file. `parse_options` is None when it takes no options."""

    detect: Detector[OptionsT]
    parse_options: Callable[[Any], OptionsT] | None = None


@dataclass(frozen=True)
class ProjectRule(Rule, Generic[OptionsT]):
    """A rule that runs once per scan, after the file loop, on the files it applies to.

    `run` raises `ProjectRuleFailure` when it can't run for a reason the user can act on.
    `parse_options` is None when it takes no options.
    """

    run: ProjectRun[OptionsT]
    parse_options: Callable[[Any], OptionsT] | None = None


def file_rule(
    rule_id: str, name: str, description: str, enablement: Enablement, detect: Detector[None]
) -> FileRule[Any]:
    """Build the row for a file rule with no options."""
    return FileRule(rule_id, name, description, enablement, detect, languages=_FILE_RULE_LANGUAGES)


def configurable_rule(
    rule_id: str,
    name: str,
    description: str,
    enablement: Enablement,
    detect: Detector[ConfigurableOptionsT],
    options_type: type[ConfigurableOptionsT],
    *,
    parse: Callable[[Any], ConfigurableOptionsT] | None = None,
    base_match: BaseMatcher = match_by_key,
) -> FileRule[Any]:
    """Build the row for a file rule with options.

    The rows are held as `FileRule[Any]`, where a directly written `FileRule(...)` would accept a
    detector and options type that disagree. Solving `OptionsT` here makes that a type error.

    `parse` replaces the plain conversion of the rule's config table to `options_type`.
    """
    return FileRule(
        rule_id,
        name,
        description,
        enablement,
        detect,
        parse or (lambda raw: msgspec.convert(raw, options_type)),
        languages=_FILE_RULE_LANGUAGES,
        base_match=base_match,
    )


def project_rule(
    rule_id: str,
    name: str,
    description: str,
    enablement: Enablement,
    run: ProjectRun[None],
    languages: frozenset[Language],
) -> ProjectRule[Any]:
    """Build the row for a project rule with no options."""
    return ProjectRule(rule_id, name, description, enablement, run, languages=languages)


def configurable_project_rule(
    rule_id: str,
    name: str,
    description: str,
    enablement: Enablement,
    run: ProjectRun[ConfigurableOptionsT],
    languages: frozenset[Language],
    options_type: type[ConfigurableOptionsT],
    *,
    base_match: BaseMatcher = match_by_key,
    base_compared: Callable[[str], str] = unchanged,
) -> ProjectRule[Any]:
    """Build the row for a project rule with options. See `configurable_rule` for why."""
    return ProjectRule(
        rule_id,
        name,
        description,
        enablement,
        run,
        lambda raw: msgspec.convert(raw, options_type),
        languages=languages,
        base_match=base_match,
        base_compared=base_compared,
    )


def rules_by_id(rows: Iterable[RuleT]) -> Mapping[str, RuleT]:
    """Key the table's rows by ID. A repeated ID would otherwise replace the earlier rule."""
    by_id: dict[str, RuleT] = {}
    for row in rows:
        if row.id in by_id:
            raise RuntimeError(f"rule table has more than one row for {row.id}")
        by_id[row.id] = row
    return MappingProxyType(by_id)


FILE_RULES: Mapping[str, FileRule[Any]] = rules_by_id(
    (
        file_rule("HSL001", "AI-writing cruft", "AI-writing tells", "default", llm_cruft.detect),
        file_rule(
            "HSL002", "Lazy imports", "Imports inside functions", "default", lazy_imports.detect
        ),
        file_rule(
            "HSL003",
            "TYPE_CHECKING position",
            "TYPE_CHECKING blocks followed by imports",
            "default",
            type_checking_position.detect,
        ),
        file_rule(
            "HSL004",
            "Constants position",
            "Constants after definitions",
            "default",
            constants_position.detect,
        ),
        configurable_rule(
            "HSL101",
            "Spec tokens",
            "Built-in and configured spec tokens",
            "opt-in",
            spec_tokens.detect,
            HSL101Options,
            parse=spec_tokens.parse_options,
        ),
        configurable_rule(
            "HSL102",
            "File length",
            "Files exceeding the line limit",
            "opt-in",
            file_length.detect,
            HSL102Options,
            base_match=file_length.match_new,
        ),
        configurable_rule(
            "HSL103",
            "Exception names",
            "Exception binding names",
            "opt-in",
            exception_names.detect,
            HSL103Options,
        ),
        file_rule(
            "HSL105",
            "Bracketed type: ignore",
            "Mypy-style type: ignore comments with error codes",
            "opt-in",
            type_ignore.detect,
        ),
    )
)

PROJECT_RULES: Mapping[str, ProjectRule[Any]] = rules_by_id(
    (
        configurable_project_rule(
            "HSL104",
            "Duplicate code",
            "Code copied across the project",
            "opt-in",
            duplicate_code.run,
            frozenset({Language.PYTHON}),
            HSL104Options,
            base_match=duplicate_code.match_new,
            base_compared=duplicate_code.blank_imports,
        ),
    )
)

RULES: Mapping[str, Rule] = rules_by_id(
    sorted(
        (
            *FILE_RULES.values(),
            *PROJECT_RULES.values(),
            Rule(
                "HSL900",
                "Suppression diagnostics",
                "Invalid suppression pragmas",
                "always",
                languages=frozenset(),
            ),
            Rule(
                STALE_SUPPRESSION_RULE_ID,
                "Stale suppressions",
                "Unused and redundant suppression pragmas",
                "opt-in",
                languages=_FILE_RULE_LANGUAGES,
            ),
        ),
        key=lambda row: row.id,
    )
)

DEFAULT_SELECT: tuple[str, ...] = tuple(
    rule.id for rule in RULES.values() if rule.enablement == "default"
)
ORDINARY_RULES: frozenset[str] = frozenset(
    rule.id for rule in RULES.values() if rule.enablement != "always"
)
# Derived from RULES rather than a second hardcoded literal, so this and the RULES entry it
# names can never drift apart.
_always_on = tuple(rule.id for rule in RULES.values() if rule.enablement == "always")
if len(_always_on) != 1:
    raise RuntimeError(
        f"expected exactly one 'always' rule in RULES, found {_always_on} — "
        "config.py and suppressions.py assume a single always-on rule ID"
    )
ALWAYS_ON_RULE_ID: str = _always_on[0]


def is_known_rule(rule_id: str) -> bool:
    """Return whether a rule ID belongs to the fixed built-in table."""
    return rule_id in RULES


def rule_languages(rule_id: str) -> frozenset[Language]:
    """Return the languages a known rule handles. HSL900 declares none: it never decides a scan."""
    return RULES[rule_id].languages


def is_project_rule(rule_id: str) -> bool:
    """Return whether a known rule runs in the project phase."""
    return isinstance(RULES[rule_id], ProjectRule)


def base_matcher(rule_id: str) -> BaseMatcher:
    """Return how `--base` pairs a known rule's findings across its two scans."""
    return RULES[rule_id].base_match


def rule_ids() -> tuple[str, ...]:
    """Return built-in rule IDs in their stable display order."""
    return tuple(RULES)


def rule_metadata(rule_id: str) -> Rule:
    """Return display metadata for one known built-in rule."""
    return RULES[rule_id]


__all__ = [
    "ALWAYS_ON_RULE_ID",
    "DEFAULT_SELECT",
    "FILE_RULES",
    "ORDINARY_RULES",
    "PROJECT_RULES",
    "RULES",
    "STALE_SUPPRESSION_RULE_ID",
    "Detector",
    "FileRule",
    "ProjectRule",
    "ProjectRun",
    "Rule",
    "base_matcher",
    "configurable_project_rule",
    "configurable_rule",
    "file_rule",
    "is_known_rule",
    "is_project_rule",
    "project_rule",
    "rule_ids",
    "rule_languages",
    "rule_metadata",
    "rules_by_id",
]

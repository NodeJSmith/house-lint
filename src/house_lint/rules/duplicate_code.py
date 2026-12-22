"""HSL104: code copied across a project, found by jscpd and grouped into clusters of copies."""

import ast
import io
import sys
import tokenize
from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from msgspec import Meta

from house_lint.jscpd import ClonePair, Fragment, find_clones
from house_lint.matching import AddedInside, RenameMap, SpanText, exact_passes
from house_lint.project_rule import Location, ProjectCandidate
from house_lint.python_source import decode_python
from house_lint.results import Finding
from house_lint.rules.options import RuleOptions
from house_lint.source import LoadedFile
from house_lint.type_checking import is_type_checking_guard, type_checking_names

DEFAULT_MIN_TOKENS = 30
DEFAULT_MIN_LINES = 5
DEFAULT_MIN_OCCURRENCES = 3
# Far past any real block, so the bound only catches a typo'd value.
MAX_OPTION_VALUE = 100_000


class HSL104Options(RuleOptions, frozen=True):
    min_tokens: Annotated[int, Meta(ge=1, le=MAX_OPTION_VALUE)] = DEFAULT_MIN_TOKENS
    min_lines: Annotated[int, Meta(ge=1, le=MAX_OPTION_VALUE)] = DEFAULT_MIN_LINES
    min_occurrences: Annotated[int, Meta(ge=2, le=MAX_OPTION_VALUE)] = DEFAULT_MIN_OCCURRENCES


@dataclass(frozen=True)
class Occurrence:
    """One copy: a file's overlapping fragments merged into one 1-based span.

    `end_line` is the span's last line; `end_column` is exclusive.
    """

    path: Path
    line: int
    column: int
    end_line: int
    end_column: int

    @property
    def line_count(self) -> int:
        return self.end_line - self.line + 1


def run(
    files: tuple[LoadedFile, ...], options: HSL104Options, *, debug: bool
) -> list[ProjectCandidate]:
    """Report each cluster of at least `min_occurrences` copies as one candidate."""
    # Keyed by resolved path, so a `..` or symlinked spelling can't make a file a copy of itself;
    # each finding is still reported against the input record's own spelling.
    by_path: dict[Path, LoadedFile] = {}
    for file in files:
        by_path.setdefault(file.path.resolve(), file)
    report = find_clones(
        {path: compared_content(file) for path, file in by_path.items()},
        min_tokens=options.min_tokens,
        min_lines=options.min_lines,
    )
    if debug:
        # A first clue when a known copy isn't reported: jscpd names no file it skipped.
        print(
            f"house-lint: debug: HSL104: jscpd analyzed {report.analyzed} of {len(by_path)} files "
            f"(a file under min_tokens={options.min_tokens} tokens isn't counted)",
            file=sys.stderr,
        )

    def reported_order(occurrence: Occurrence) -> tuple[str, int, int]:
        return (by_path[occurrence.path].relative_path, occurrence.line, occurrence.column)

    # Ordered by reported path, then position, both within a cluster and across clusters, so the
    # output is deterministic.
    found = [
        sorted(cluster, key=reported_order)
        for cluster in clusters(report.pairs)
        if len(cluster) >= options.min_occurrences
    ]
    found.sort(key=lambda cluster: reported_order(cluster[0]))
    return [build_candidate(cluster, by_path) for cluster in found]


def compared_content(file: LoadedFile) -> bytes:
    """What jscpd compares for `file`: its text without imports, or its own bytes if undecodable."""
    try:
        text = decode_python(file.content)
    except (LookupError, SyntaxError, UnicodeDecodeError):
        return file.content
    return blank_imports(text).encode()


def blank_imports(text: str) -> str:
    """Python source with its imports turned to spaces, every line and byte column unchanged.

    No helper can remove a repeated import, so imports never count toward a copy. They go before
    jscpd runs, since a match trimmed afterwards would already have met `min_tokens` on the
    imports' tokens. A `TYPE_CHECKING` guard holding only imports goes whole. Text that doesn't
    parse is returned unchanged.
    """
    try:
        # Not `parse_python`, which also tokenizes: this runs on every file in scope.
        tree = ast.parse(text)
    except (RecursionError, SyntaxError, ValueError):
        return text
    lines = [line.encode() for line in text.split("\n")]
    for node in statements_to_blank(tree):
        assert node.end_lineno is not None and node.end_col_offset is not None
        for number in range(node.lineno, node.end_lineno + 1):
            line = lines[number - 1]
            start = node.col_offset if number == node.lineno else 0
            end = node.end_col_offset if number == node.end_lineno else len(line)
            lines[number - 1] = line[:start] + b" " * (end - start) + line[end:]
    return b"\n".join(lines).decode()


def matched_text(text: str) -> str:
    """The part of Python source that HSL104 matches on: imports turned to spaces, comments cut.

    jscpd skips comments itself, so only `--base`, which compares text, needs them gone.
    """
    blanked = blank_imports(text)
    try:
        # Not `blanked`: blanking an indented `import os; x = 1` deepens the line's indent, which
        # the tokenizer rejects.
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, tokenize.TokenError):
        return blanked
    originals = text.split("\n")
    lines = blanked.split("\n")
    for token in tokens:
        if token.type == tokenize.COMMENT:
            # The column counts characters, but a blanked line keeps only byte columns: a non-ASCII
            # import becomes more spaces than it had characters.
            row, column = token.start[0] - 1, token.start[1]
            end = len(originals[row][:column].encode())
            # A comment runs to the end of its line, so no column after it can move.
            lines[row] = lines[row].encode()[:end].decode()
    return "\n".join(lines)


def statements_to_blank(tree: ast.Module) -> list[ast.stmt]:
    """Every import at any depth, and every `TYPE_CHECKING` guard whose branches hold only them.

    An import inside such a guard is listed on its own too; blanking it twice changes nothing.
    """
    flag_names, module_names = type_checking_names(tree)
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        or (
            isinstance(node, ast.If)
            and is_type_checking_guard(node.test, flag_names, module_names)
            and all(
                isinstance(child, (ast.Import, ast.ImportFrom))
                for child in (*node.body, *node.orelse)
            )
        )
    ]


def clusters(pairs: Iterable[ClonePair]) -> list[list[Occurrence]]:
    """Group clone pairs into clusters of copies.

    Fragments in one file whose line ranges overlap merge into one occurrence first, so a partial
    copy joins its cluster and no region counts twice. Pairs then join occurrences transitively,
    because jscpd reports each later copy against one earlier copy only.
    """
    pair_list = list(pairs)
    occurrences_by_path = merge_fragments(
        fragment for pair in pair_list for fragment in (pair.first, pair.second)
    )
    parent = {
        occurrence: occurrence
        for occurrences in occurrences_by_path.values()
        for occurrence in occurrences
    }

    def root(occurrence: Occurrence) -> Occurrence:
        while parent[occurrence] != occurrence:
            parent[occurrence] = parent[parent[occurrence]]
            occurrence = parent[occurrence]
        return occurrence

    for pair in pair_list:
        first = root(occurrence_of(pair.first, occurrences_by_path[pair.first.path]))
        second = root(occurrence_of(pair.second, occurrences_by_path[pair.second.path]))
        parent[first] = second
    grouped: dict[Occurrence, list[Occurrence]] = defaultdict(list)
    for occurrence in parent:
        grouped[root(occurrence)].append(occurrence)
    return list(grouped.values())


def merge_fragments(fragments: Iterable[Fragment]) -> dict[Path, list[Occurrence]]:
    """Merge each file's fragments whose line ranges overlap, keyed by path, in position order.

    Overlap is decided by lines alone, so fragments sharing a line merge even when their columns
    don't meet. An occurrence spans from its earliest fragment
    start to its latest fragment end. The result's spans in one file never overlap, which is what
    lets `occurrence_of` find a fragment's occurrence by its start line.
    """
    fragments_by_path: dict[Path, list[Fragment]] = defaultdict(list)
    for fragment in fragments:
        fragments_by_path[fragment.path].append(fragment)
    merged: dict[Path, list[Occurrence]] = {}
    for path, spans in fragments_by_path.items():
        occurrences: list[Occurrence] = []
        for fragment in sorted(spans, key=lambda f: (f.line, f.column)):
            last = occurrences[-1] if occurrences else None
            if last is not None and fragment.line <= last.end_line:
                end = max(
                    (last.end_line, last.end_column), (fragment.end_line, fragment.end_column)
                )
                occurrences[-1] = Occurrence(path, last.line, last.column, *end)
                continue
            occurrences.append(
                Occurrence(
                    path, fragment.line, fragment.column, fragment.end_line, fragment.end_column
                )
            )
        merged[path] = occurrences
    return merged


def occurrence_of(fragment: Fragment, occurrences: list[Occurrence]) -> Occurrence:
    """Return the occurrence, among its own file's, whose merged span holds `fragment`."""
    for occurrence in occurrences:
        if occurrence.line <= fragment.line <= occurrence.end_line:
            return occurrence
    raise AssertionError(f"no merged occurrence holds {fragment}")


def build_candidate(cluster: list[Occurrence], by_path: dict[Path, LoadedFile]) -> ProjectCandidate:
    """Build one cluster's candidate.

    The message counts places, not copies of one block, because overlapping fragments can join two
    different blocks into one cluster.
    """
    counts = sorted({occurrence.line_count for occurrence in cluster})
    lines = str(counts[0]) if len(counts) == 1 else f"{counts[0]}-{counts[-1]}"
    return ProjectCandidate(
        f"duplicated code of {lines} lines in {len(cluster)} places",
        tuple(
            Location(
                by_path[occurrence.path],
                occurrence.line,
                occurrence.column,
                occurrence.end_line,
                occurrence.end_column,
            )
            for occurrence in cluster
        ),
    )


def match_new(
    head: Sequence[Finding],
    base: Sequence[Finding],
    *,
    head_text: SpanText,
    base_text: SpanText,
    renames: RenameMap,
    added_inside: AddedInside,
) -> tuple[Finding, ...]:
    """Report a head occurrence only when lines were added inside it and it pairs with no base one.

    An untouched occurrence, with no added line, is never reported, even with no base occurrence
    to pair with: its base group was under `min_occurrences`, or the head commit formed the group
    by copying it elsewhere or deleting the line that set it apart. It still claims a base
    occurrence in its own file before the touched ones pair, so a copy pasted beside an old one
    can't pair in its place.

    Touched occurrences pair by text. An occurrence's span depends on the copies jscpd paired it
    with, so a rename or an added copy can grow or shrink an old one. Equal text pairs first, the
    same file before any file. Then an occurrence pairs with one whose text contains it or is
    contained in it, the same file first, the closest length winning, then path and line. Exact
    pairs going first keeps a short new copy from taking a long old one.

    The exact key is the text, not the message, since the message counts places and so changes
    when a copy is added. Only an occurrence whose file couldn't be read back keys on its message,
    and it never pairs by containment.
    """
    base_left = list(base)
    touched: list[Finding] = []
    for finding in head:
        if added_inside(finding):
            touched.append(finding)
        else:
            # Claims only: whether it found a partner doesn't matter, since it's old either way.
            claim_partner(finding, head_text, base_left, base_text, renames, same_file=True)
    head_left, base_left = exact_passes(
        touched,
        base_left,
        key=text_or_message,
        head_text=head_text,
        base_text=base_text,
        renames=renames,
    )
    for same_file in (True, False):
        unpaired: list[Finding] = []
        for finding in head_left:
            if not claim_partner(
                finding, head_text, base_left, base_text, renames, same_file=same_file
            ):
                unpaired.append(finding)
        head_left = unpaired
    return tuple(head_left)


def claim_partner(
    finding: Finding,
    head_text: SpanText,
    base_left: list[Finding],
    base_text: SpanText,
    renames: RenameMap,
    *,
    same_file: bool,
) -> bool:
    """Remove `finding`'s containment partner from `base_left`, and return whether it had one."""
    text = head_text.get(finding)
    path = renames.get(finding.path, finding.path) if same_file else None
    partner = containment_partner(text, path, base_left, base_text) if text else None
    if partner is None:
        return False
    # Equal findings share one text, so removing any of them is the same pairing.
    base_left.remove(partner)
    return True


def text_or_message(finding: Finding, text: SpanText) -> Hashable:
    span = text.get(finding)
    return ("message", finding.message) if span is None else ("text", span)


def containment_partner(
    text: str, path: str | None, candidates: list[Finding], candidate_text: SpanText
) -> Finding | None:
    """The candidate whose text contains `text` or is contained in it, closest length first.

    `path` limits the candidates to one file; None allows any. Neither side may be empty, since
    the empty string is contained in every other.
    """
    best: Finding | None = None
    best_rank: tuple[int, str, int] | None = None
    for candidate in candidates:
        other = candidate_text.get(candidate)
        if not other or (path is not None and candidate.path != path):
            continue
        if text not in other and other not in text:
            continue
        rank = (abs(len(text) - len(other)), candidate.path, candidate.line or 0)
        if best_rank is None or rank < best_rank:
            best, best_rank = candidate, rank
    return best


__all__ = ["HSL104Options", "clusters", "match_new", "matched_text", "run"]

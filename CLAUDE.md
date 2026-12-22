---
audience: personal tool, semver-disciplined
developers: solo
peers: Ruff, flake8, Pylint, wemake-python-styleguide
data-sensitivity: internal
---

# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this project is

`house-lint` flags habits AI assistants leave in code: filler phrases in comments, function-local imports, constants defined below the first function, runaway file length, leaked planning tokens, and code copied across a project. It started as a port of hassette's ad hoc lint scripts so the maintainer's other projects could share them, and that remains its main audience. It flags patterns, not provenance: never infer or report whether code was AI-written.

Before adding a rule, ask two questions:
1. Can you name where AI assistants produce this pattern, ideally with an instance from a real repo?
2. Does Ruff, Pylint, or the type checker already flag it?

If the answer to 2 is yes, configure or wrap that tool instead of reimplementing it. If the answer to 1 is no, it's a general style preference and doesn't belong here. Generating a plausible-sounding rule is cheap, so the bar is evidence that the pattern recurs. Rules are opinionated, not a general plugin framework.

Every shipped rule is Python-only. Most are single-file detectors. `HSL104` (duplicate code) is a project rule, run once on the scanned file set, and wraps jscpd. The suppression rules `HSL900` and `HSL901` have no detector; `suppressions.py` emits their findings. More cross-file checks (complexity and dead code, #53) are in scope. TypeScript is not: a TypeScript rule belongs in a JavaScript-native tool, such as an ESLint or oxlint plugin, which gets parsing and disable comments for free (`design/specs/012-typescript-analysis-and-pragmas/design.md`, Addendum). The ratified plan for the engine work is the milestone ledger at `design/specs/005-cross-file-rules-and-duplicate-code/design.md`, as amended by that addendum.

When a concrete rule or a ratified spec needs the engine to grow, grow the engine, and don't reject an approach because it breaks a single-file assumption. For unrelated changes, keep the diff small. Prefer wrapping a proven external tool over hand-building a complex analyzer.

It's published on PyPI, but the maintainer is the only known user and every consuming project pins its version. Breaking the CLI flags, config schema, JSON output, exit codes, or suppression syntax is acceptable when you can say what the break buys; the cost is one coordinated version bump.
- **No shims.** Don't keep old flags, config keys, or pragma spellings alive. Rename them, and update `docs/` and `README.md` in the same PR.
- **Mark it.** Use `feat!` or `fix!`, and end the PR description with the `BREAKING CHANGE:` footer. The squash commit's body is the PR description, and release-please reads that commit, so a footer that exists only in a commit message on the branch is silently dropped (see `.claude/rules/changelog-quality.md`).

## Commands

Everything runs through `uv run`. There is no Makefile or justfile.

- Test: `uv run pytest`
- Lint: `uv run ruff check .`
- Format: `uv run ruff format`
- Type check: `uv run pyright` (strict mode, `src/` only; tests are not type-checked)
- Build: `uv build` (backend is `uv_build`; don't switch it)

CI has two workflows. `.github/workflows/ci.yml` runs the tests on Python 3.11 through 3.14 and the build on 3.11. `lint.yml` runs every prek hook except gitleaks, which only scans staged files. Each ends in an aggregate job, `tests-complete` and `lint-complete`, and those two plus `validate` (the PR title check) are the required checks. `prek.toml` runs Ruff, Pyright (at pre-push), house-lint on itself, and some hygiene hooks, but not pytest or the build. Install the hooks with `prek install -t pre-commit -t pre-push`.

## Layout

`src/house_lint/`:
- `cli.py`: the cyclopts app: argument parsing, config loading, the internal-error boundary, and rendering
- `pipeline.py`: the whole run (`run_scan`): discovery, the file phase, the project phase, the per-run cache (`RunCache`, at a `CacheLocation`), and result aggregation
- `new_code.py`: `check --base` (`run_gate`): resolving the merge-base, writing both commits' files straight from git's object store (no checkout conversions), scanning each with `run_scan`, and keeping the head findings each rule's matcher calls new
- `matching.py`: how `--base` pairs findings across the two scans: the exact passes and the default matcher. A leaf module, so rule modules can import it
- `config.py`: config discovery and validation, each run's resolved rule options (`LintConfig.rule_options`), which rules apply to a file (`applicable_rules`), and which languages to discover (`discovered_languages`)
- `discovery.py`: file discovery through `git ls-files` or a plain walk, and configured excludes
- `language.py`: the `Language` enum and `language_for(path)`, the one place a file's language is decided
- `source.py`: `load_file`, the one read path every language shares, giving a `LoadedFile` (path and bytes) or a `LoadFailure`
- `jscpd.py`: finds, version-checks, and runs jscpd, the external tool behind `HSL104`, on temporary copies of the content it's given, and parses its report into clone pairs
- `python_source.py`: `parse_python`, which decodes, tokenizes, and parses a `LoadedFile`, giving a `PythonSource` or a `ParseFailure`
- `type_checking.py`: recognizes `if TYPE_CHECKING:` guards, for HSL003 and HSL104
- `scanner.py`: the process boundaries around loading and parsing one file, running its detectors, and applying suppressions
- `rule_catalog.py`: the table of rules: each rule's metadata, detector or project run, languages, and options type
- `project_rule.py`: what a project rule returns (`ProjectCandidate`, `Location`) and how it reports failure (`ProjectRuleFailure`)
- `suppressions.py`: pragma parsing, HSL900, and which project-rule occurrences a file's pragmas claim (`claims_for`)
- `cache.py`: the result cache
- `results.py`: the result model
- `reporters/`: text and JSON output
- `rules/`: one module per rule, holding its detector and its options type

Tests:
- `tests/unit/`, with `tests/unit/rules/` mirroring `src/house_lint/rules/`.
- `tests/integration/`: CLI, reporters, the pre-commit hook, and the `exclude` parity suite.
- `tests/conftest.py` provides `parse_sample(content) -> PythonSource`, which writes dedented content to `tmp_path/sample.py` and parses it, and `write_sample(content) -> Path`, for a test that needs the file itself. Use them in rule tests instead of ad hoc file writes.
- `tests/_source_helpers.py` provides `parse_file(path, root=None) -> PythonSource` and `load(path, root=None) -> LoadedFile`, for a file a test wrote some other way.

`design/` holds research briefs (`design/research/`), sketch ledgers and specs (`design/specs/`), and audits. Check there for prior decisions before re-deciding something.

## Adding a rule

A file rule is a detector `(source: PythonSource, options, *, limit=None) -> list[CandidateFinding]` in `rules/<name>.py`. Adding one touches:

1. `rules/<name>.py`: the detector. A rule with options also declares its options type there, a frozen `RuleOptions` subclass whose fields, defaults, and `Annotated` constraints are the config schema. Cross-field checks go in `__post_init__`, raising `ValueError`.
2. `rule_catalog.py`: one row, `file_rule(...)` or `configurable_rule(...)`. A rule whose findings can't pair across `--base`'s two scans on message and span text passes `base_match=`, a matcher in its own module (see HSL102 and HSL104). One that ignores part of the source also passes `base_compared=`, so `--base` ignores it too (HSL104's imports and comments). This is the single source of truth for ID, display info, default or opt-in tier, detector, and options. Parsing, dispatch, and the cache key all derive from it. A row whose detector and options type disagree fails Pyright. Pass `parse=` only when a rule's config needs more than converting its table to its options type, as HSL101's merge with the built-in families does.
3. `docs/rules.md` and, for options, `docs/configuration.md`. Also update the README rules table.
4. Tests under `tests/unit/rules/`, plus the pins that list rules: `test_rule_catalog_has_fixed_metadata_and_derived_selections` and `test_console_and_module_have_equivalent_rule_listing`, and for a default-tier rule, the tests that pin the default selection.

If a step here doesn't match the code, the code wins; fix this list in the same PR.

A project rule is `(files: tuple[LoadedFile, ...], options, *, debug: bool) -> list[ProjectCandidate]`, with a `project_rule(...)` or `configurable_project_rule(...)` row in `PROJECT_RULES` that declares its languages. It runs once per scan, after the file loop, and raises `ProjectRuleFailure` for a failure the user can act on. Each candidate location becomes its own finding, listing the others in `related`, and a pragma in that location's Python file can suppress it. With explicit paths, the pipeline widens each project rule a named file reached to the whole configured scope (`pipeline.widen_project_inputs`) and reports only locations in the named files; the extra files get no file rules, cache entry, or count. `tests/integration/test_project_phase.py`, `test_project_suppressions.py`, and `test_explicit_project_scope.py` show how to test one with `register_project_rules`. `HSL104`'s tests run the real jscpd from the `dev` group, and a fake binary for its failure paths (`tests/unit/test_jscpd.py`).

IDs: `HSL001`-`HSL0xx` are on by default and `HSL1xx` are opt-in code-pattern rules. `HSL9xx` are suppression diagnostics: `HSL900` is always on, and `HSL901` is opt-in.

## Gotchas

- **HSL900 can't be disabled or suppressed.** It validates the `ignore`, `ignore-next`, and `ignore-file` pragmas that silence every other rule: syntax, placement, and rule IDs. Stale pragmas (unused, redundant, or naming a rule not enabled for the file) are `HSL901`'s, an ordinary opt-in rule a pragma can suppress, so a run selecting one rule doesn't trip over pragmas for others. HSL901 never reports a pragma naming a project rule, by design (spec 010 D9, spec 015 Addendum): finding stale ones would mean re-reading every file with such a pragma after the rule runs, and a project rule often runs in its own hook. Pylint likewise leaves `duplicate-code` out of its unused-suppression check.
- **Inside a repo, git supplies the file list.** Discovery runs `git ls-files` per requested directory, and any git failure there stops the run. Outside a repo, or with `--no-git`, it does a plain walk that reads no ignore files. A `.git` entry at or above the directory decides which, because git's exit code can't tell "not a repo" from a `safe.directory` refusal. See `docs/configuration.md` and `design/specs/007-git-file-discovery/design.md`.
- **Configured `exclude` is the one verdict house-lint makes itself**, through `pathspec`, without negation. A change to pattern handling needs a case in `tests/integration/test_exclude_parity.py`, which compares it against real `git check-ignore`. A case costs one `Scenario` entry with no expected values.
- **Default scope is the whole tree** from the root, minus what git ignores and built-in excludes. `include` narrows it to literal root-relative paths.
- **Only a file in an enabled project rule's input outlives its loop iteration.** With no project rule enabled, no file's bytes are kept. Project-phase results are never cached.
- **Only Python has an analysis layer.** A file in any other language is loaded for the project rules that asked for it and counted, but never parsed, cached, or checked by `HSL900`. The skip is in `run_file_phase`. A Python file with a project-rule finding is parsed a second time in the project phase, from its retained bytes, to read its pragmas; that parse is never cached. `HSL104` also parses every file it compares, to blank its imports.
- **Each scanned file is read exactly once**, by `source.load_file`. The cache key comes from that same buffer (`LoadedFile.content` → `cache.hash_source_content`), so a cache entry can never describe content other than what was scanned. A second read of a scanned path lets the file change between the read that was parsed and the read that was hashed, so a cache entry could describe the wrong content. `test_each_scanned_file_is_read_exactly_once` catches it, and you should not weaken that test. A rule that reads files outside `load_file`, such as an external tool given paths, must either not be cached or hash what it reads.
- **A load failure is never cached; a parse failure is.** A `LoadFailure` has no `LoadedFile` to key on. A `ParseFailure` follows from the bytes, so it's stored like any other result, and a cache hit never decodes. A rule is only ever handed a `PythonSource` that parsed, so it needs no failure checks.
- **The cache is per-file and namespaced** by `<version>-<hash of house-lint's own sources>`, so editing rule code invalidates it without a version bump. Its key includes the Python version. house-lint writes a self-ignoring `.gitignore` only into its default cache directory, never into a user-supplied `--cache-dir`.

## Conventions

- **Commits and PR titles** follow Conventional Commits, enforced in CI on PR titles. PR titles become changelog entries; see `.claude/rules/changelog-quality.md`, which also explains why `.claude/` changes are typed `chore:` here.
- **Releases** are automated by release-please. Don't hand-edit `CHANGELOG.md` or bump `version` in `pyproject.toml`.

## CodeRabbit reviews

CodeRabbit doesn't review PRs here on its own (`.coderabbit.yaml`): its rate limit is shared with every other repo. After opening a PR, comment `@coderabbitai review` on it when the change is worth a second reviewer:

- the suppression rules (`HSL900`, `HSL901`), where a mistake hides other findings
- the result cache or `--base` matching, where a mistake reports the wrong result with no error
- a new rule, or a change to the CLI, config or JSON contract
- a diff over about 200 lines of non-test code

Skip it for docs, dependency updates, test-only changes, and a small fix with a test that pins it. A request reviews the current push only, so ask again after pushing fixes if they need a second look.

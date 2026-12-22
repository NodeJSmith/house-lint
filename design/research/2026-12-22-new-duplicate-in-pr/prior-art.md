---
topic: "how duplicate-code gates decide a copy is new in this PR"
date: 2026-12-22
status: Draft
---

# Prior Art: how duplicate-code gates decide a copy is new in this PR

## The Problem

A gate that reports only duplication a PR introduced has to tell a pasted copy from the older copies of the same code. The text is identical, so content alone can't say which one is new.

## How We Do It Today

This describes `--base` before the fixes made alongside this brief: the first two mismatches below are now fixed, and KI-007 in spec 014 records the other two.

`check --base` scans the merge-base and the head. HSL104 calls a copy new only if a line diff shows a line added inside it and it pairs with no copy reported at the base (`rules/duplicate_code.py` `match_new`, `new_code.py` `added_lines`). The diff ignores whitespace and blank lines and runs on source with imports and comments removed. Spec 014 D1 chose two scans over a diff filter because line overlap alone flags reformatted old findings.

Known mismatches: a line replaced by a blank or a comment counts as added; a comment is cut at the wrong column after a non-ASCII import; an old copy rewrapped over more lines counts as changed; an edit to the spaces inside a string is missed.

## Relevance to Us

- **Both halves are established, the combination isn't.** SonarQube and several smaller tools use changed-line overlap. jscpd and others compare the base with the head. No duplicate detector found does both, and no source found warns against it. jscpd preferred a single mechanism for simplicity (#944).
- **Each half alone has a known complaint that the other answers.** Overlap alone marks an old block new when one line of it is edited, which SonarQube users complain about. Comparison alone can't tell identical copies apart: with jscpd 5.4.1, adding `aa.py` marked the untouched pair `a.py`/`b.py` as new. That is #95's failure.
- **Tokens replaced lines for identity, not for location.** jscpd 5.4.4 fingerprints tokens to decide whether two clones are the same. To choose among identical ones it still uses changed files. No tool found diffs tokens to locate an addition.
- **We already do more than peers.** The line-diff tools read don't filter comments or blanks, and none strips imports. Handling the remaining mismatches would go further still.

## Token diff, tried locally

A token diff was compared with the line diff on sample edits, one token per line through `git diff --minimal`. It handled both remaining mismatches. But with a decorated function (`@fixture` / `def new():`) added directly above an untouched one (`@fixture` / `def old():`), it marked the first two lines of the untouched function as added, because the diff lined up the repeated short tokens. The line diff marked none. Python's `difflib` got that one case right; it wasn't tried more widely.

## Recommendation

Keep the line diff for location and apply the two small fixes. Accept and document the rewrapped-copy and string-whitespace limits, since the line-diff tools read share the first and SonarQube's diff settings imply the second. Don't build a token diff to locate additions.

Separately, consider moving the jscpd pin from 5.4.1 to 5.4.4. It fixes an unrelated file shifting where an unchanged clone starts (#1320) and `--min-lines N` dropping clones of exactly N lines (#1375). Both can change which copies HSL104 reports.

## Short answers

1. Four mechanisms exist: (a) fingerprint multiset/set difference between base and head (jscpd baseline, dupdelta, duplicate-code-cross-check, GitLab Code Quality); (b) head-only detection filtered by changed lines (SonarQube, jscpd-scoped, dry-ts, golangci-lint, reviewdog, diff-cover); (c) head-only detection filtered to changed files (jscpd --changed on top of (a); qlty CLI); (d) percentage delta (cross-check's gate, Sonar's new_duplicated_lines_density gate).
2. Varies, see table below.
3. jscpd 5.4.4 is the only one found that makes "new" immune to comments and re-indentation (token fingerprint). Line-diff tools mostly accept or ignore the failure modes.
4. No tool found combines a base/head fingerprint difference with a changed-LINE filter for duplicates. The nearest are listed under pattern 5.

| Tool | 2 copies -> 3, what is reported |
|---|---|
| jscpd 5.4.1 baseline / from-ref | one pair marked new (two pairs, same fingerprint, base allows one). The "new" pair is the last in scan order and can be the two OLD files |
| jscpd --changed | the pair in a changed file is preferred; only changed-file pairs shown |
| SonarQube | only duplicated lines that are changed lines, i.e. the added copy |
| jscpd-scoped, dry-ts | every finding with any location on changed lines; the finding names both sides / the whole cluster |
| golangci-lint dupl | the fragment whose FIRST line is added (the new copy); its message names one old copy |
| dupdelta | an exact third copy is silent (set of hash pairs, no count; inferred from code, not run) |
| qlty CLI smells | every occurrence located in a changed file |

## Experiments with the pinned binary (.venv/bin/jscpd 5.4.1)

Run with throwaway scripts in a scratch repo; the scripts were not kept. Base: identical 12-line function in a.py and b.py. All with `--min-tokens 30 --min-lines 5 --format python`.

| Change | Flag | Result |
|---|---|---|
| add c.py | --baseline-from-ref HEAD | a-b known, a-c NEW |
| add c.py | --changed | only a-c, NEW |
| add 0.py (sorts first) | --baseline-from-ref | 0-a known, 0-b NEW |
| add aa.py (sorts between) | --baseline-from-ref | a-aa known, **a-b NEW** (two untouched files blamed) |
| add aa.py | --changed | a-aa NEW |
| add aa.py + append an unrelated line to b.py | --changed | a-aa known, **a-b NEW** (both pairs touch a changed file, scan order decides) |
| comment line inserted in a.py's copy (mild and weak) | from-ref | NEW |
| blank line inserted in a.py's copy | from-ref | NEW |
| trailing whitespace on one line | from-ref | NEW |
| same edit in both copies | from-ref | NEW (one pair) |
| unrelated line appended to a.py | --changed | reported, not new, exit 0 |

## Sources Found

| URL | Type | Opened | Key takeaway | Relevance |
|---|---|---|---|---|
| J/cpd-reporter/src/baseline.rs, J/cpd-core/src/hash.rs, J/cpd-reporter/src/shared.rs | source | yes | 5.4.1 fingerprint = xxh3 of the two fragments' WHOLE LINES (CR stripped, order-independent), counted multiset | highest |
| J/cpd/src/changed.rs, baseline_ref.rs, main.rs | source | yes | --changed = changed files from git status + HEAD baseline; from-ref = temp worktree scan | highest |
| JM/crates/cpd-reporter/src/{baseline,shared}.rs, JM/CHANGELOG.md | source | yes | 5.4.4 fingerprints code tokens only; several 5.4.1 bugs fixed | highest |
| https://github.com/kucherenko/jscpd/issues/1358, /1339, /1319, /944, /879, /1000, /1009 ; PRs /pull/1387, /1375, /1320 | issues/PRs | yes (1009, 1000 partly) | real complaints and maintainer reasoning | highest |
| SQ/step/NewSizeMeasuresStep.java, SQ/source/NewLinesRepository.java, SQ/issue/PullRequestTrackerExecution.java | source | yes | new duplicated lines = block lines ∩ changed lines | high |
| https://github.com/SonarSource/sonarqube/blob/10.7.0.96327/sonar-scanner-engine/src/main/java/org/sonar/scm/git/GitScmProvider.java | source (older tag; scanner since moved out) | yes | jgit merge-base diff with WS_IGNORE_ALL | high |
| https://github.com/SonarSource/sonar-python/blob/master/python-commons/src/main/java/org/sonar/plugins/python/cpd/PythonCpdAnalyzer.java | source | yes | CPD tokens: newline/indent/dedent handled specially, comments absent from token list | medium |
| https://community.sonarsource.com/t/adding-one-line-to-an-old-duplicated-block-marks-it-new/25897 | forum, staff answer | yes | whole-block "that's just how it works" | high |
| https://community.sonarsource.com/t/how-duplications-metrics-works-on-new-code-in-sonarqube/76576 | forum, staff answer | yes | detect on whole codebase, report what is on new code | medium |
| https://github.com/zero-stroke/jscpd-scoped/blob/d1cff8ea9770e643d7364208485eab96cea68124/bin/jscpd-scoped.js | source | yes | line-overlap gate over jscpd | high |
| https://github.com/Dominik-O22/dry-ts/blob/318415b3a006ff52201b114dbd4f1a973dbe1415/src/ChangedRegions.ts (and README) | source | yes | cluster is new if any location intersects changed lines | high |
| https://github.com/elecnix/dupdelta/blob/6632ff9aedb0b2a221b92d2df40e67ff8befb0aa/src/delta.rs (and report.rs, README) | source | yes | two-tree hash delta, explicit rejection of touched-file filter | high |
| https://github.com/astubbs/duplicate-code-cross-check/blob/b462149cbfcdc7585c851e3109763c72787699a7/report.js | source | yes | fragment md5 set difference | medium |
| https://github.com/golangci/golangci-lint/blob/4f15f790196e0ed2f78472432fa04f92f60b74f5/pkg/golinters/dupl/dupl.go, pkg/result/processors/diff.go ; https://github.com/golangci/revgrep/blob/9c0507b9e81a006bb7f5c4a311c9e4e317ece771/revgrep.go ; https://github.com/golangci/dupl/blob/master/printer/issuer.go | source | yes | one issue per fragment in a ring; new = issue start line added | high |
| https://github.com/reviewdog/reviewdog/blob/a9a4739508e0ecd361d14f3e9a1c46e9d7291681/filter/filter.go | source | yes | multi-line result kept if any line is added | medium |
| https://github.com/Bachmann1234/diff_cover/blob/37eafc056a8bce9e1db614add9cc33ed80cc99fa/diff_cover/violationsreporters/violations_reporter.py | source | yes | pylint R0801 split into one violation per file at its start line | medium |
| https://github.com/qltysh/qlty/blob/a673d13d0acb827c859b959b919e18751c06c377/qlty-cli/src/commands/smells.rs, qlty-smells/src/duplication/planner.rs | source | yes | scan all files, keep issues in changed files | medium |
| https://github.com/qltysh-archive/codeclimate-duplication/blob/bc2c85cd3c10c2c4b99b186e5a5a4ad53ce840e9/lib/cc/engine/analyzers/violation.rb | source | yes | per-location fingerprint = md5(file, mass, check name) | medium |
| https://docs.gitlab.com/user/project/merge_requests/reports/ | docs | search excerpt only | new = violation in source report, absent from target report | low |
| https://github.com/pmd/pmd/discussions/5002 | discussion | search excerpt only | PMD (rules, not CPD) has no new-only mode | low |

## Patterns Found

### 1. Base/head fingerprint difference with multiplicity (jscpd)
- **Used by**: jscpd --baseline, --baseline-from-ref, --changed.
- **How it works**: a clone is a PAIR. Detection pairs each later copy with a first-seen copy (star), so N copies give N-1 pairs (maintainer, #1000). The fingerprint hashes the two fragments only, order-independent, no paths or line numbers. N identical copies therefore give N-1 pairs with ONE fingerprint; the baseline stores a count, and the excess is marked new, last in scan order first (`mark_new_first` walks in reverse). A third copy does NOT produce a new fingerprint, only a higher count. Under --changed, pairs with a fragment in a changed file take the new marks first (changed.rs `touching`), then the report is cut to changed-file pairs. So "which pair is new" is an allocation, not an observation.
- **5.4.1 hash input**: `extract_lines(start.line..end.line)` of both fragments: whole lines including comments, indentation, and unrelated code sharing the first/last line. #1358: that "is the main reason why people switch the new-clones gate off".
- **5.4.4 hash input**: `token_pair_hash` of weak-mode tokens inside the fragment's byte span, so no whitespace, comments, or neighbouring code (PR #1387). Embedded formats are tokenized inside the host file. Baseline file version 2; SARIF/CodeClimate fingerprints unchanged. Residual: in mild mode a comment inserted in ONE copy cuts the clone and the shorter clone reads as new (maintainer, #1339).
- **5.4.1 bugs that change what is reported, fixed by 5.4.4** (CHANGELOG, PRs): another file in the scan could move where an unchanged pair starts (#1319/#1320); `--min-lines N` dropped clones of exactly N lines, which let a third copy take a cut clone's place and pass the gate (#1339/#1375); edits outside a clone on its boundary lines marked it new (#1358/#1387).
- **Strengths**: line-shift, rename and move proof; no diff mapping or column arithmetic for the decision.
- **Weaknesses**: pair identity, not occurrence identity; with identical copies the tool cannot know which one is the new one (table above: aa.py cases). Editing all copies identically reads as new. Cost: second scan.
- **Example**: J/cpd-reporter/src/baseline.rs ; JM/crates/cpd-reporter/src/shared.rs
- **Read**: files above plus experiments.

### 2. Head-only detection, changed-line overlap
- **Used by**: SonarQube, jscpd-scoped, dry-ts, golangci-lint (dupl), reviewdog, diff-cover.
- **How it works**: duplicates are found on the head tree only; "new" comes from `git diff` of merge-base against head.
  - SonarQube: `DuplicationCounters.addBlock` counts only the lines of each duplicate block that are in the file's changed-line set; untouched copies contribute 0, so a third copy counts only the added one. The gate is a density (new duplicated lines / new lines). Changed lines come from the scanner's jgit diff with `WS_IGNORE_ALL` (re-indent ignored; whitespace inside string literals also ignored, by the same comparator, inferred). Comment or blank lines added inside a duplicated block are changed lines inside the block and would count (inferred from the code; no comment/blank filtering in the step). The UI marks the whole block, and editing one line of an old duplicate draws complaints (staff: "that's just how it works").
  - jscpd-scoped: `git diff -U0 --find-renames base...HEAD`; a pair fails if either endpoint overlaps a hunk; output lists both ends and which was touched. No whitespace or comment handling; requires a clean worktree.
  - dry-ts: same overlap rule over a whole cluster (all copies), status new/known; untracked files count as wholly changed; fails loudly on unparsable diff.
  - golangci-lint: dupl emits one issue per fragment ("X-Y lines are duplicate of Z", ring order); the diff processor calls `checker.IsNew(path, issue.Line())` and Line is the fragment's FIRST line. So a clone created by editing its middle is dropped, and old copies are dropped unless their first line was added. `--whole-files` widens to any changed file.
  - reviewdog: keeps a multi-line result if ANY line in its range is added; related locations are not consulted.
  - diff-cover (diff-quality, pylint): each file in R0801 becomes a violation at its start line only.
- **Strengths**: blames only what the author touched; answers 3rd-copy correctly without any baseline.
- **Weaknesses**: an old duplicate is "new" as soon as any line in it is edited, wrapped, or gains a comment. Deletion-only edits that create a clone have no added line (follows from the rule; no tool found discussing it). Start-line variants miss most real edits.
- **Read**: SQ/step/NewSizeMeasuresStep.java; GitScmProvider.java @10.7; jscpd-scoped.js; ChangedRegions.ts; dupl.go, diff.go, revgrep.go, issuer.go; filter.go, diff_filter.go; violations_reporter.py.

### 3. Changed-FILE filter
- **Used by**: qlty CLI (`smells --upstream`), jscpd --changed (on top of fingerprints), cross-check (inline comments only, its gate is pattern 4).
- **How it works**: scan everything, keep findings located in a changed file.
- **Strengths**: no line mapping. **Weaknesses**: touching a file re-surfaces its old duplication; dupdelta rejects it for that reason ("re-nags about the same untouched fragment forever once you do touch the file").
- **Read**: smells.rs, planner.rs:187 (InclusionPathMatcher); changed.rs; report.js. Qlty CLI has no base comparison in the duplication path read; Qlty Cloud is closed (see Gaps).

### 4. Set difference of content hashes, no counts
- **Used by**: dupdelta (hash pair of normalized function bodies; block key = hash + two files), duplicate-code-cross-check (md5 of jscpd's raw `fragment` text).
- **How it works**: scan both trees, report head findings whose key is absent from base. dupdelta warns only and never fails the build.
- **Weaknesses**: an exact third copy adds no new key (dupdelta ClonePair key = the two body hashes; cross-check = fragment text), so it is silent. Inferred from code, not run. dupdelta's block key includes file names, so a third BLOCK copy in a new file does surface there.
- **Read**: delta.rs:218-249, report.rs:66-167; report.js:45, 163-181.
- **Related**: cross-check also gates on duplication-percentage increase vs base (`jscpd-max-increase`), which blames no location.

### 5. Combining two-tree comparison with a changed-line filter
- **Used by**: no duplicate detector found.
- **Nearest**:
  - SonarQube PR ISSUE tracking: keep issues with a location on changed lines, then remove those matching issues RESOLVED on the target branch, then track against earlier analyses of the PR. Changed lines AND a target comparison, but the target step only honours resolutions, and duplication metrics use the measures step, not this. SQ/issue/PullRequestTrackerExecution.java.
  - jscpd --changed: fingerprint counts AND changed files (filter plus tie-break).
- **Stated reasons for not combining**:
  - jscpd: an earlier draft had a git-diff mode and a baseline mode; reduced to one mechanism because diff-vs-ref "is expressible as an ephemeral baseline built from the base ref" (#944). On #879, which proposed changed-line overlap, the maintainer answered with --baseline-from-ref. No statement about combining the two was found.
  - dupdelta: with content-hash identity "the delta is exact and no such filter is needed" (it argues against a touched-FILE filter).
- **What that reason assumes**: that each finding has an identity that tells occurrences apart. With identical copies a content hash does not, which is why jscpd needs the changed-file tie-break.

### 6. Per-location fingerprint compared by the platform
- **Used by**: codeclimate-duplication (md5 of file, AST mass, check name), jscpd's codeclimate reporter (clone hash + path + START LINE), consumed by GitLab Code Quality.
- **How it works**: one issue per location; the platform diffs fingerprint sets between target and source reports.
- **Strengths**: codeclimate-duplication's form is per-occurrence and ignores the count, so adding a third copy leaves the old two "known" and only the new file's issue new (inferred from the fingerprint inputs).
- **Weaknesses**: its mass changes on any structural edit and two equal-mass clones in one file collide; jscpd's includes the start line, so a line shift above an old clone would read as one resolved plus one new (inferred; GitLab behaviour not tested).
- **Read**: violation.rb; J/cpd-reporter/src/codeclimate.rs `fingerprint`; GitLab docs (excerpt).

## Failure modes named in the brief: who guards

| Failure mode | Finding |
|---|---|
| line replaced by blank/comment counts as added | token fingerprint (jscpd 5.4.4) is immune when the clone is not cut; line-diff tools found do not filter it |
| old copy's call re-wrapped counts as touched | jscpd 5.4.4 immune (same tokens); every line-diff tool counts it. SonarQube accepts block-level version of this |
| whitespace inside string literal missed | SonarQube's WS_IGNORE_ALL shares it (inferred); jscpd hashes the string token's text, so it sees it |
| char/byte column mix-ups | jscpd 5.4.4 `fragment_byte_span` checks byte offsets against (line, column) and char boundaries, falls back to whole lines |
| imports ignored when deciding new | no tool found strips imports; jscpd issue #1003 (skip import blocks by default) is open |

## Anti-Patterns
- Scanning only changed files: misses changed-to-unchanged clones (#879; jscpd documents the same blind spot for --changed-only).
- Hashing whole source lines as identity (jscpd <=5.4.3, #1358).
- Deciding by the finding's first line (golangci-lint, diff-quality).
- Assuming a pair-level "new" flag identifies the new occurrence (aa.py experiments).

## Emerging Trends
- Several 2026 tools exist only to add "new in this PR" over jscpd or AI-era duplication (jscpd-scoped, dry-ts, dupdelta, cross-check); jscpd moved from raw-line to token fingerprints on 2026-12-17.

## Gaps
- Qlty Cloud and Code Climate SaaS new-issue matching: closed source; searched docs.qlty.sh, got only "identify newly introduced issues".
- SonarQube scanner after the move out of the sonarqube repo: tried gh api for SonarSource/sonar-scanner-engine (404) and code search; diff code read at tag 10.7.0.96327.

Permalink bases used above:
- J  = https://github.com/kucherenko/jscpd/blob/v5.4.1/rust/crates   (pinned release, commit 095d6ca)
- JM = https://github.com/kucherenko/jscpd/blob/bc8f3cbc3c523ebf6ef8225ad4b4c3b77d06917b/rust   (default branch, includes 5.4.4)
- SQ = https://github.com/SonarSource/sonarqube/blob/bc044f6db48d72f80fae931cd6d6671f09f71be0/server/sonar-ce-task-projectanalysis/src/main/java/org/sonar/ce/task/projectanalysis

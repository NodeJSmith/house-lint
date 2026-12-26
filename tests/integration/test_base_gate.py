"""`house-lint check --base`: only the findings `HEAD` introduced since its merge-base."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from house_lint import cli
from house_lint.new_code import extract

LAZY_JSON = "def load():\n    import json\n    return json\n"
LAZY_OS = "def where():\n    import os\n    return os\n"
BLOCK = """\
    total = value + other + third
    if total > 10:
        result = total * 2
    else:
        result = total - 1
    items = [result, value, other, third]
    return sorted(items, key=lambda x: -x)
"""
HSL104_CONFIG = '[tool.house-lint]\nselect = ["HSL104"]\n'


def git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=False, timeout=30
    )
    if completed.returncode != 0:
        pytest.fail(f"git {' '.join(args)} failed: {completed.stderr}")
    return completed.stdout.strip()


def commit(repo: Path, files: dict[str, str | None], message: str = "change") -> str:
    """Write (or, for None, delete) each file, then commit everything."""
    for name, content in files.items():
        path = repo / name
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "commit.gpgsign", "false")
    return root


def branch(repo: Path, name: str = "feature") -> None:
    git(repo, "switch", "-q", "-c", name)


def gate(
    capsys: pytest.CaptureFixture[str], root: Path, ref: str = "main", **kwargs: Any
) -> tuple[int, dict[str, Any]]:
    code = cli.check(base=ref, root=root, format="json", **kwargs)
    return code, json.loads(capsys.readouterr().out)


def reported(result: dict[str, Any]) -> list[tuple[str, str]]:
    return [(finding["rule_id"], finding["path"]) for finding in result["findings"]]


def test_only_a_finding_the_branch_added_is_reported(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base_commit = commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    head_commit = commit(repo, {"old.py": LAZY_JSON + LAZY_OS, "clean.py": "x = 1\n"})

    code, result = gate(capsys, repo)

    assert code == 1
    assert [(f["path"], f["line"]) for f in result["findings"]] == [("old.py", 5)]
    assert result["base"] == {
        "ref": "main",
        "base_commit": base_commit,
        "head_commit": head_commit,
        "preexisting_count": 1,
    }
    assert result["root"] == str(repo)
    assert result["files_scanned"] == 2


def test_a_branch_with_only_old_findings_passes_and_says_what_it_left_out(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"other.py": "x = 1\n"})

    code = cli.check(base="main", root=repo)
    output = capsys.readouterr().out

    assert code == 0
    assert "base: main (merge-base " in output
    assert "1 pre-existing finding not reported" in output
    assert output.rstrip().endswith("summary: 0 findings, 0 errors, 0 suppressed")


def test_the_working_tree_is_never_read(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"new.py": LAZY_OS})
    # Uncommitted: fixing the new finding, and adding another.
    (repo / "new.py").write_text("x = 1\n")
    (repo / "untracked.py").write_text(LAZY_JSON.replace("load", "other"))

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL002", "new.py")]


def test_a_fix_on_main_after_the_fork_leaves_the_branch_debt_old(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"other.py": "x = 1\n"})
    git(repo, "switch", "-q", "main")
    commit(repo, {"old.py": "import json\n"})
    git(repo, "switch", "-q", "feature")

    code, result = gate(capsys, repo)

    assert code == 0
    assert result["base"]["preexisting_count"] == 1


def test_moving_old_findings_into_a_new_module_passes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"big.py": LAZY_JSON + LAZY_OS})
    branch(repo)
    # Blank lines first, so the moved finding's line number changes too.
    commit(repo, {"big.py": LAZY_JSON, "split.py": "\n\n" + LAZY_OS})

    code, result = gate(capsys, repo)

    assert code == 0
    assert result["findings"] == []


def test_a_finding_added_beside_identical_old_ones_counts_once(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"m.py": LAZY_OS + LAZY_OS.replace("where", "there")})
    branch(repo)
    added = LAZY_OS.replace("where", "first")
    commit(repo, {"m.py": added + LAZY_OS + LAZY_OS.replace("where", "there")})

    code, result = gate(capsys, repo)

    # Exactly one is new. Which identical one is reported is first-come, not the added line.
    assert code == 1
    assert reported(result) == [("HSL002", "m.py")]
    assert result["base"]["preexisting_count"] == 2


def test_editing_inside_a_flagged_span_reports_it_again(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"old.py": LAZY_JSON.replace("import json", "import json as j")})

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL002", "old.py")]


def test_a_file_is_new_under_hsl102_only_when_it_grew(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = (
        '[tool.house-lint]\nselect = ["HSL102"]\n[tool.house-lint.rules.HSL102]\nmax_lines = 3\n'
    )
    commit(repo, {"pyproject.toml": config, "grows.py": "x = 1\n" * 5, "same.py": "y = 1\n" * 5})
    branch(repo)
    commit(
        repo,
        {
            "grows.py": "x = 1\n" * 6,
            "same.py": None,
            "moved/same.py": "y = 1\n" * 5,
            "added.py": "z = 1\n" * 4,
        },
    )

    code, result = gate(capsys, repo)

    assert code == 1
    assert sorted(reported(result)) == [("HSL102", "added.py"), ("HSL102", "grows.py")]


def test_the_config_committed_at_head_governs_both_scans(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"pyproject.toml": "[tool.house-lint]\nselect = []\n", "old.py": LAZY_JSON})
    branch(repo)
    # Adopting a rule with a backlog doesn't fail on the backlog.
    commit(repo, {"pyproject.toml": '[tool.house-lint]\nselect = ["HSL002"]\n'})
    # An uncommitted config edit is ignored.
    (repo / "pyproject.toml").write_text("[tool.house-lint]\nselect = []\n")

    code, result = gate(capsys, repo)

    assert code == 0
    assert result["enabled_rules"] == ["HSL002", "HSL900"]
    assert result["config"] == str(repo / "pyproject.toml")
    assert result["base"]["preexisting_count"] == 1


@pytest.mark.parametrize("explicit_root", [True, False])
def test_an_unparsable_working_tree_config_is_ignored(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    explicit_root: bool,
) -> None:
    config = '[tool.house-lint]\nselect = ["HSL002"]\n'
    commit(repo, {"pkg/pyproject.toml": config, "pkg/a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"pkg/b.py": LAZY_OS})
    (repo / "pkg" / "pyproject.toml").write_text("[tool.house-lint\nselect = [\n")
    monkeypatch.chdir(repo / "pkg")

    code = cli.check(base="main", root=repo / "pkg" if explicit_root else None, format="json")
    result = json.loads(capsys.readouterr().out)

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]
    assert result["root"] == str(repo / "pkg")
    assert result["config"] == str(repo / "pkg" / "pyproject.toml")


def test_an_unparsable_unrelated_pyproject_does_not_claim_the_root(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = '[house-lint]\nselect = ["HSL002"]\n'
    commit(repo, {"house-lint.toml": config, "pkg/a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"pkg/b.py": LAZY_OS})
    (repo / "pkg" / "pyproject.toml").write_text("[project\n")
    monkeypatch.chdir(repo / "pkg")

    code = cli.check(base="main", format="json")
    result = json.loads(capsys.readouterr().out)

    assert code == 1
    assert result["root"] == str(repo)
    assert result["config"] == str(repo / "house-lint.toml")


def test_an_uncommitted_standalone_config_is_neither_used_nor_reported_as_shadowing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"pyproject.toml": '[tool.house-lint]\nselect = ["HSL002"]\n', "a.py": "x=1\n"})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "house-lint.toml").write_text("[house-lint\n")

    code, result = gate(capsys, repo)

    assert code == 1
    assert result["config"] == str(repo / "pyproject.toml")
    assert "shadowed_config" not in result


def test_a_project_below_the_repository_top_level_is_gated_from_its_own_root(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = '[tool.house-lint]\nselect = ["HSL002"]\n'
    commit(repo, {"pkg/pyproject.toml": config, "pkg/a.py": LAZY_JSON, "outside.py": LAZY_OS})
    branch(repo)
    commit(repo, {"pkg/a.py": None, "pkg/sub/a.py": LAZY_JSON, "pkg/b.py": LAZY_OS})

    code, result = gate(capsys, repo / "pkg")

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]
    assert result["root"] == str(repo / "pkg")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"paths": [Path("a.py")]}, "takes no paths"),
        ({"no_git": True}, "--no-git"),
    ],
)
def test_paths_and_no_git_are_usage_errors(
    repo: Path, capsys: pytest.CaptureFixture[str], kwargs: dict[str, Any], message: str
) -> None:
    commit(repo, {"a.py": "x = 1\n"})

    code, result = gate(capsys, repo, **kwargs)

    assert code == 2
    assert result["errors"][0]["kind"] == "config"
    assert message in result["errors"][0]["message"]


@pytest.mark.parametrize("ref", ["no-such-branch", "--output=/tmp/x"])
def test_a_ref_that_names_no_commit_fails_the_run(
    repo: Path, capsys: pytest.CaptureFixture[str], ref: str
) -> None:
    commit(repo, {"a.py": "x = 1\n"})

    code, result = gate(capsys, repo, ref)

    assert code == 3
    assert result["errors"][0]["kind"] == "git"
    assert result["errors"][0]["message"].startswith(f"--base {ref!r} does not name a commit; ")
    assert "fetch full history" in result["errors"][0]["message"]


def test_no_merge_base_fails_the_run(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    git(repo, "switch", "-q", "--orphan", "unrelated")
    commit(repo, {"b.py": "x = 1\n"})

    code, result = gate(capsys, repo)

    assert code == 3
    assert result["errors"][0]["kind"] == "git"
    assert "have no merge-base" in result["errors"][0]["message"]


def test_outside_a_repository_fails_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.py").write_text("x = 1\n")

    code, result = gate(capsys, tmp_path)

    assert code == 3
    assert result["errors"][0]["kind"] == "git"
    assert "needs a git repository" in result["errors"][0]["message"]


def test_an_error_from_the_base_scan_fails_the_gate_and_says_where_it_came_from(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"broken.py": "def (:\n"})
    branch(repo)
    commit(repo, {"broken.py": "x = 1\n"})

    code, result = gate(capsys, repo)

    assert code == 3
    [err] = result["errors"]
    assert err["path"] == "broken.py"
    assert err["message"].startswith("base run: ")


def test_both_scans_share_the_project_cache_and_leave_no_extraction_behind(
    repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary))
    monkeypatch.setattr("tempfile.tempdir", None)
    commit(repo, {".gitignore": ".house-lint-cache/\n", "old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"new.py": LAZY_OS})

    first = gate(capsys, repo)
    second = gate(capsys, repo)

    assert first == second
    # old.py is identical at both commits, so one entry serves both scans, plus new.py's.
    assert len(list((repo / ".house-lint-cache").rglob("*.json"))) == 2
    assert list(temporary.iterdir()) == []


def test_hsl104_reports_only_the_copy_the_branch_added(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copies = {f"{name}.py": f"def handle_{name}(value, other, third):\n{BLOCK}" for name in "abc"}
    commit(repo, {"pyproject.toml": HSL104_CONFIG, **copies})
    branch(repo)
    commit(repo, {"d.py": f"def handle_d(value, other, third):\n{BLOCK}"})

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL104", "d.py")]
    assert result["base"]["preexisting_count"] == 3


def copy_of_block(name: str, *, extra: str = "") -> str:
    """A file holding BLOCK, with `extra` in its middle, so neither half is long enough to match."""
    first, rest = BLOCK.split("    else:", 1)
    return f"def handle_{name}(value, other, third):\n{first}{extra}    else:{rest}"


@pytest.mark.parametrize("old", ["ab", "a"])
def test_copies_untouched_by_the_branch_stay_old_when_it_completes_a_group(
    repo: Path, capsys: pytest.CaptureFixture[str], old: str
) -> None:
    # Below min_occurrences at the merge-base, so the base scan has no finding for them.
    commit(
        repo,
        {"pyproject.toml": HSL104_CONFIG, **{f"{name}.py": copy_of_block(name) for name in old}},
    )
    branch(repo)
    added = [name for name in "abc" if name not in old]
    commit(repo, {f"{name}.py": copy_of_block(name) for name in added})

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL104", f"{name}.py") for name in added]
    assert {related["path"] for related in result["findings"][0]["related"]} >= {
        f"{name}.py" for name in old
    }


def test_a_copy_made_only_by_deleting_lines_is_old(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = "        print(total, value, other, third, result)\n"
    commit(
        repo,
        {
            "pyproject.toml": HSL104_CONFIG,
            "a.py": copy_of_block("a"),
            "b.py": copy_of_block("b"),
            "c.py": copy_of_block("c", extra=extra),
        },
    )
    branch(repo)
    commit(repo, {"c.py": copy_of_block("c")})

    code, result = gate(capsys, repo)

    assert (code, reported(result)) == (0, [])
    assert result["base"]["preexisting_count"] == 3


@pytest.mark.parametrize(
    "replacement", ["\n", "        # print(total)\n"], ids=["blanked", "commented_out"]
)
def test_a_copy_made_only_by_removing_a_statement_in_place_is_old(
    repo: Path, capsys: pytest.CaptureFixture[str], replacement: str
) -> None:
    extra = "        print(total, value, other, third, result)\n"
    commit(
        repo,
        {
            "pyproject.toml": HSL104_CONFIG,
            "a.py": copy_of_block("a"),
            "b.py": copy_of_block("b"),
            "c.py": copy_of_block("c", extra=extra),
        },
    )
    branch(repo)
    commit(repo, {"c.py": copy_of_block("c", extra=replacement)})

    code, result = gate(capsys, repo)

    assert (code, reported(result)) == (0, [])
    assert result["base"]["preexisting_count"] == 3


def test_a_copy_made_by_editing_a_line_is_new(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {
            "pyproject.toml": HSL104_CONFIG,
            "a.py": copy_of_block("a"),
            "b.py": copy_of_block("b"),
            "c.py": copy_of_block("c").replace("total * 2", "total * 5"),
        },
    )
    branch(repo)
    commit(repo, {"c.py": copy_of_block("c")})

    _, result = gate(capsys, repo)

    assert reported(result) == [("HSL104", "c.py")]


def test_an_edit_after_a_non_ascii_import_on_its_line_makes_a_copy_new(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The blanked import is longer in characters than the original, so cutting the comment at its
    # original character column would cut the edited code too.
    def copy(name: str) -> str:
        line = "import 模模块; result = total * 2  # comment"
        return copy_of_block(name).replace("result = total * 2", line)

    commit(
        repo,
        {
            "pyproject.toml": HSL104_CONFIG,
            "a.py": copy("a"),
            "b.py": copy("b"),
            "c.py": copy("c").replace("total * 2", "total * 5"),
        },
    )
    branch(repo)
    commit(repo, {"c.py": copy("c")})

    _, result = gate(capsys, repo)

    assert reported(result) == [("HSL104", "c.py")]


def test_a_second_copy_pasted_above_an_old_one_in_its_file_is_the_one_reported(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {"pyproject.toml": HSL104_CONFIG, **{f"{n}.py": copy_of_block(n) for n in "abc"}},
    )
    branch(repo)
    commit(repo, {"a.py": f"{copy_of_block('new')}\n\n{copy_of_block('a')}"})

    _, result = gate(capsys, repo)

    assert [(finding["path"], finding["line"]) for finding in result["findings"]] == [("a.py", 1)]


@pytest.mark.parametrize("old", ["abc", "ab"])
@pytest.mark.parametrize("before", ["", "        from pkg.old import helper\n"])
def test_editing_only_an_import_inside_an_old_copy_leaves_it_old(
    repo: Path, capsys: pytest.CaptureFixture[str], old: str, before: str
) -> None:
    # HSL104 never matches on imports, so its copies aren't compared on them either.
    files = {f"{name}.py": copy_of_block(name, extra=before) for name in old}
    commit(repo, {"pyproject.toml": HSL104_CONFIG, **files})
    branch(repo)
    commit(
        repo,
        {
            "a.py": copy_of_block("a", extra="        from pkg.new_home import helper\n"),
            "d.py": copy_of_block("d", extra=before),
        },
    )

    _, result = gate(capsys, repo)

    assert reported(result) == [("HSL104", "d.py")]


@pytest.mark.parametrize("name", ["value", "é"])
def test_editing_only_comments_inside_an_old_copy_leaves_it_old(
    repo: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    def copy(owner: str, trailing: str = "", line: str = "") -> str:
        text = copy_of_block(owner, extra=line).replace("value", name)
        return text.replace("total * 2\n", f"total * 2{trailing}\n")

    commit(repo, {"pyproject.toml": HSL104_CONFIG, **{f"{n}.py": copy(n) for n in "abc"}})
    branch(repo)
    commit(repo, {"a.py": copy("a", "  # noqa: é", "        # explained here\n")})

    code, result = gate(capsys, repo)

    assert (code, reported(result)) == (0, [])


def test_autocrlf_does_not_fail_the_gate(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(
        repo,
        {"pyproject.toml": HSL104_CONFIG, **{f"{n}.py": copy_of_block(n) for n in "ab"}},
    )
    branch(repo)
    commit(repo, {"b.py": f"x = 1\n{copy_of_block('b')}", "c.py": copy_of_block("c")})
    git(repo, "config", "core.autocrlf", "true")

    code, result = gate(capsys, repo)

    assert (code, reported(result)) == (1, [("HSL104", "c.py")])


def test_a_copy_pasted_into_a_file_with_bare_carriage_returns_is_new(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {"pyproject.toml": HSL104_CONFIG, **{f"{n}.py": copy_of_block(n) for n in "ab"}},
    )
    (repo / "c.py").write_bytes(b"x = 1\ry = 2\r")
    commit(repo, {})
    branch(repo)
    (repo / "c.py").write_bytes(
        b"x = 1\ry = 2\r" + copy_of_block("c").encode().replace(b"\n", b"\r")
    )
    commit(repo, {})

    _, result = gate(capsys, repo)

    assert reported(result) == [("HSL104", "c.py")]


def test_a_symlink_replaced_by_a_copy_of_its_target_is_new(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {"pyproject.toml": HSL104_CONFIG, **{f"{n}.py": copy_of_block(n) for n in "ab"}},
    )
    (repo / "c.py").symlink_to("a.py")
    commit(repo, {})
    branch(repo)
    (repo / "c.py").unlink()
    commit(repo, {"c.py": copy_of_block("a")})

    _, result = gate(capsys, repo)

    assert reported(result) == [("HSL104", "c.py")]


def test_renaming_a_file_with_a_copy_passes_hsl104(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copies = {f"{name}.py": f"def handle_{name}(value, other, third):\n{BLOCK}" for name in "abc"}
    commit(repo, {"pyproject.toml": HSL104_CONFIG, **copies})
    branch(repo)
    git(repo, "mv", "a.py", "z.py")
    commit(repo, {})

    code, result = gate(capsys, repo)

    assert code == 0
    assert result["base"]["preexisting_count"] == 3


def test_an_explicit_config_is_read_from_the_head_commit_at_the_same_path(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = '[tool.house-lint]\nselect = ["HSL002"]\n'
    commit(repo, {"lint/custom.toml": config, "a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "lint" / "custom.toml").write_text("[tool.house-lint]\nselect = []\n")

    code, result = gate(capsys, repo, config=repo / "lint" / "custom.toml")

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]
    assert result["config"] == str(repo / "lint" / "custom.toml")


def test_an_explicit_config_deleted_from_the_working_tree_still_governs(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = '[tool.house-lint]\nselect = ["HSL002"]\n'
    commit(repo, {"lint/custom.toml": config, "a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "lint" / "custom.toml").unlink()

    code, result = gate(capsys, repo, config=repo / "lint" / "custom.toml")

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]


def use_hiding_filter(repo: Path) -> None:
    """An untracked `.gitattributes` and a smudge filter that rewrites `import os` to `pass`."""
    git(repo, "config", "filter.hide.smudge", "sed 's/import os/pass/'")
    git(repo, "config", "filter.hide.clean", "cat")
    (repo / ".gitattributes").write_text("*.py filter=hide\n")


def test_checkout_filters_never_change_the_scanned_bytes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    use_hiding_filter(repo)

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]


def test_extraction_writes_committed_bytes_and_symlinks(repo: Path, tmp_path: Path) -> None:
    commit(repo, {"pkg/b.py": LAZY_OS})
    (repo / "pkg" / "c.py").symlink_to("b.py")
    head = commit(repo, {})  # commits everything, including the new symlink
    use_hiding_filter(repo)

    tree = extract(repo, head, tmp_path / "out", Path("pkg"))

    assert (tree.root / "b.py").read_text() == LAZY_OS
    assert (tree.root / "c.py").is_symlink()
    assert os.readlink(tree.root / "c.py") == "b.py"


def test_an_explicit_config_symlink_is_followed_at_head_not_in_the_working_tree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {
            "enabled.toml": '[tool.house-lint]\nselect = ["HSL002"]\n',
            "disabled.toml": "[tool.house-lint]\nselect = []\n",
            "a.py": "x = 1\n",
        },
    )
    (repo / "lint.toml").symlink_to("enabled.toml")
    commit(repo, {})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "lint.toml").unlink()
    (repo / "lint.toml").symlink_to("disabled.toml")

    code, result = gate(capsys, repo, config=repo / "lint.toml")

    assert code == 1
    assert reported(result) == [("HSL002", "b.py")]
    assert result["config"] == str(repo / "lint.toml")


def test_a_committed_config_symlinked_outside_the_commit_is_a_usage_error(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"actual.toml": '[house-lint]\nselect = ["HSL002"]\n', "a.py": "x = 1\n"})
    (repo / "house-lint.toml").symlink_to(repo / "actual.toml")
    commit(repo, {})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "actual.toml").write_text("[house-lint]\nselect = []\n")

    code, result = gate(capsys, repo)

    assert code == 2
    assert result["errors"][0]["kind"] == "config"
    assert "symlink to a file outside the commit" in result["errors"][0]["message"]


def test_an_explicit_config_not_committed_at_head_is_a_usage_error(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"b.py": LAZY_OS})
    (repo / "house-lint.toml").write_text("[house-lint]\nselect = []\n")

    code, result = gate(capsys, repo, config=repo / "house-lint.toml")

    assert code == 2
    assert result["errors"][0]["kind"] == "config"
    assert result["errors"][0]["message"] == (
        "--config house-lint.toml is not committed at HEAD; --base reads the config from the commit"
    )


def test_a_config_outside_the_repository_is_a_usage_error(
    repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    outside = tmp_path / "elsewhere" / "house-lint.toml"
    outside.parent.mkdir()
    outside.write_text("[house-lint]\n")
    monkeypatch.chdir(repo)

    # No --root: the config's directory becomes the root, as in a normal run.
    code = cli.check(base="main", config=outside, format="json")
    result = json.loads(capsys.readouterr().out)

    assert code == 2
    assert result["errors"][0]["kind"] == "config"
    assert "--config to be inside the git repository" in result["errors"][0]["message"]


def test_fail_on_empty_judges_the_head_scan(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"a.py": None, "notes.txt": "no python here\n"})

    code, result = gate(capsys, repo, fail_on_empty=True)

    assert code == 1
    assert result["files_scanned"] == 0


def test_span_text_is_decoded_as_the_python_layer_decodes_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    latin = "# -*- coding: latin-1 -*-\n# \xe9t\xe9\n" + LAZY_JSON
    bom = "\ufeff" + LAZY_OS
    (repo / "latin.py").write_bytes(latin.encode("latin-1"))
    (repo / "bom.py").write_bytes(bom.encode("utf-8"))
    commit(repo, {})
    branch(repo)
    # Moved down a line each: the findings pair on their decoded text, not their position.
    (repo / "latin.py").write_bytes(latin.replace("def load", "\ndef load").encode("latin-1"))
    (repo / "bom.py").write_bytes(("\ufeff\n" + LAZY_OS).encode("utf-8"))
    commit(repo, {})

    code, result = gate(capsys, repo)

    assert code == 0
    assert result["base"]["preexisting_count"] == 2


def test_command_line_selection_reaches_both_scans(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"old.py": LAZY_JSON})
    branch(repo)
    commit(repo, {"new.py": "def where():\n    import os\n    return os\nLIMIT = 3\n"})

    code, result = gate(capsys, repo, ignore=["HSL002"])

    assert code == 1
    assert reported(result) == [("HSL004", "new.py")]
    assert result["base"]["preexisting_count"] == 0


def test_an_hsl900_finding_pairs_like_any_other(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    malformed = "x = 1  # house-lint: ignore[HSL002]\n"
    commit(repo, {"old.py": malformed})
    branch(repo)
    commit(repo, {"old.py": "\n" + malformed, "new.py": "y = 2  # house-lint: ignore[HSL004]\n"})

    code, result = gate(capsys, repo)

    assert code == 1
    assert reported(result) == [("HSL900", "new.py")]


def test_an_error_from_the_head_scan_says_so(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"a.py": "x = 1\n"})
    branch(repo)
    commit(repo, {"a.py": "def (:\n"})

    code, result = gate(capsys, repo)

    assert code == 3
    [err] = result["errors"]
    assert err["path"] == "a.py"
    assert err["message"].startswith("head run: ")


def test_a_line_finding_on_a_non_ascii_line_keys_on_its_whole_line(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The em dash in place of ` - ` makes the pragma malformed, an HSL900 finding.
    config = '[tool.house-lint]\nselect = ["HSL003"]\n'
    old = "x = 1  # house-lint: ignore[HSL002] \u2014 \u00e9t\u00e9 one\n"
    commit(repo, {"pyproject.toml": config, "a.py": old})
    branch(repo)
    # The same pragma and message, differing only in the line's last characters.
    commit(repo, {"a.py": old + old.replace("one", "two")})

    code, result = gate(capsys, repo)

    assert code == 1
    assert [(f["path"], f["line"]) for f in result["findings"]] == [("a.py", 2)]


@pytest.mark.parametrize(
    ("include", "expected_code"), [('["src", "added"]', 0), ('["src", "tets"]', 3)]
)
def test_an_include_path_must_exist_at_head_but_not_at_the_merge_base(
    repo: Path, capsys: pytest.CaptureFixture[str], include: str, expected_code: int
) -> None:
    commit(repo, {"src/a.py": "x = 1\n"})
    branch(repo)
    commit(
        repo,
        {"house-lint.toml": f"[house-lint]\ninclude = {include}\n", "added/b.py": "y = 1\n"},
    )

    code, result = gate(capsys, repo)

    assert code == expected_code
    assert [(err["kind"], err["message"].split(":")[0]) for err in result["errors"]] == (
        [("path", "head run")] if expected_code else []
    )


def test_a_submodule_named_in_include_exists_at_head(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"house-lint.toml": '[house-lint]\ninclude = ["vendor"]\n'})
    branch(repo)
    gitlink = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{gitlink},vendor")
    git(repo, "commit", "-q", "-m", "add submodule")

    code, result = gate(capsys, repo)

    assert result["errors"] == []
    assert code == 0

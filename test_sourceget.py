"""Tests for the registry layer.

Each test says why the rule exists, not just what it does. The Registry is the
sole source of truth for Lookup (docs/adr/0001), so any rule that silently
drops or merges an entry turns every later question into a confident wrong
answer. That is the failure mode these tests defend against.

Everything here builds its own registry in a tmp_path. Nothing reads the real
one at ~/.sourceget/repos.json.
"""

import json
from pathlib import Path

import pytest

import sourceget


def write(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "repos.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def write_raw(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "repos.json"
    path.write_text(text, encoding="utf-8")
    return path


def refuses(path: Path) -> str:
    """Assert load_registry exits 2, and hand back the message it printed."""
    with pytest.raises(SystemExit) as exc:
        sourceget.load_registry(path)
    assert exc.value.code == 2
    return ""


# --------------------------------------------------------------------------
# what a registry is
# --------------------------------------------------------------------------


def test_the_three_classes_stay_apart(tmp_path):
    """Tracked, Untracked and Ignored answer different questions (sync? find?),
    so they stay three structures rather than one flat list with a flag."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path / "code"),
        "tracked_repos": {"a": "git@example.com:a.git", "sub/b": ""},
        "untracked_repos": {"c": "git@example.com:c.git"},
        "ignored_repos": ["scratch"],
    })
    reg = sourceget.load_registry(path)
    assert reg.tracked == {"a": "git@example.com:a.git", "sub/b": ""}
    assert reg.untracked == {"c": "git@example.com:c.git"}
    assert reg.ignored == ["scratch"]


def test_declaration_order_is_preserved(tmp_path):
    """sync reports in registry order, so load must not reorder the entries."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "tracked_repos": {"z": "", "a": "", "m": ""},
    })
    assert list(sourceget.load_registry(path).tracked) == ["z", "a", "m"]


def test_base_dir_is_expanded_and_absolute(tmp_path):
    """Every Repository identity is relative to Base Dir; find returns absolute
    paths, so Base Dir has to be absolute before anything is joined to it."""
    path = write(tmp_path, {"base_dir": "~/code", "tracked_repos": {}})
    base = sourceget.load_registry(path).base_dir
    assert base.is_absolute()
    assert base == Path.home().resolve() / "code"


def test_absent_classes_default_to_empty(tmp_path):
    """A freshly initialised registry names only base_dir. That is a valid
    empty registry, not a broken file."""
    path = write(tmp_path, {"base_dir": str(tmp_path)})
    reg = sourceget.load_registry(path)
    assert (reg.tracked, reg.untracked, reg.ignored) == ({}, {}, [])


def test_null_remote_becomes_empty_string(tmp_path):
    """An entry whose URL is not known yet is written as null or ""; both mean
    the same thing to sync, which fills it in from the checkout's origin."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "tracked_repos": {"a": None, "b": "  git@example.com:b.git  "},
    })
    reg = sourceget.load_registry(path)
    assert reg.tracked == {"a": "", "b": "git@example.com:b.git"}


# --------------------------------------------------------------------------
# what a registry is not
# --------------------------------------------------------------------------


def test_a_missing_registry_says_how_to_create_one(tmp_path, capsys):
    """Exit 2 is the config-error code, kept distinct from find's exit 1 (no
    match). The message has to carry a copy-pasteable init, because the whole
    point of the fixed home path is that an agent can hit it from anywhere."""
    with pytest.raises(SystemExit) as exc:
        sourceget.load_registry(tmp_path / "nope.json")
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "nope.json" in err
    assert "base_dir" in err  # the init snippet, not just a bare complaint


def test_the_old_single_list_schema_is_refused(tmp_path, capsys):
    """The old key was 'repos'. Reading such a file under the new schema would
    yield an empty registry that answers every Lookup 'not found' — the exact
    confident-wrong-answer this tool exists to prevent. Refuse it loudly."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "repos": {"a": "git@example.com:a.git"},
    })
    refuses(path)
    assert "tracked_repos" in capsys.readouterr().err


def test_duplicate_directory_in_one_class_is_refused(tmp_path):
    """json keeps the last duplicate key silently, which would drop a repo out
    of the sync with no trace. Only raw text can express this."""
    path = write_raw(tmp_path, """
    {
      "base_dir": "%s",
      "tracked_repos": {"a": "git@example.com:one.git", "a": "git@example.com:two.git"}
    }
    """ % tmp_path)
    refuses(path)


def test_duplicate_directory_in_the_ignored_list_is_refused(tmp_path):
    """ignored_repos is a list, so the duplicate-key hook does not see it."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "ignored_repos": ["temp", "temp"],
    })
    refuses(path)


@pytest.mark.parametrize("payload", [
    {"tracked_repos": {"a": ""}, "untracked_repos": {"a": ""}},
    {"tracked_repos": {"a": ""}, "ignored_repos": ["a"]},
    {"untracked_repos": {"a": ""}, "ignored_repos": ["a"]},
])
def test_one_directory_in_two_classes_is_refused(tmp_path, payload, capsys):
    """Two classes give contradictory answers to "sync it?" and "find it?".
    Picking one silently is worse than refusing the file."""
    payload = dict(payload, base_dir=str(tmp_path))
    refuses(write(tmp_path, payload))
    assert "'a'" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["/etc", "../outside", "sub/../../outside", ""])
def test_a_directory_outside_base_dir_is_refused(tmp_path, bad):
    """Identities are relative to Base Dir. An absolute or escaping key would
    make find hand out a path the owner never vetted."""
    refuses(write(tmp_path, {"base_dir": str(tmp_path), "tracked_repos": {bad: ""}}))


@pytest.mark.parametrize("payload", [
    {"base_dir": 42},
    {"base_dir": "  "},
    {"tracked_repos": ["a", "b"]},
    {"untracked_repos": "a"},
    {"ignored_repos": {"a": ""}},
    {"ignored_repos": [1]},
    {"tracked_repos": {"a": 42}},
])
def test_wrong_types_are_refused(tmp_path, payload):
    """Every one of these parses as JSON and would otherwise fail much later,
    inside a git call, with an unrecognisable message."""
    payload = dict({"base_dir": str(tmp_path)}, **payload)
    refuses(write(tmp_path, payload))


def test_a_non_object_top_level_is_refused(tmp_path):
    refuses(write_raw(tmp_path, "[]"))


def test_invalid_json_is_refused(tmp_path):
    refuses(write_raw(tmp_path, "{"))


# --------------------------------------------------------------------------
# where the registry is
# --------------------------------------------------------------------------


def test_explicit_config_wins_over_everything(tmp_path, monkeypatch):
    monkeypatch.setenv("SOURCEGET_CONFIG", str(tmp_path / "env.json"))
    monkeypatch.setattr(sourceget, "DEFAULT_CONFIG", tmp_path / "default.json")
    assert sourceget.resolve_config_path(Path("~/explicit.json")) == (
        Path.home() / "explicit.json"
    )


def test_environment_wins_over_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("SOURCEGET_CONFIG", "~/env.json")
    monkeypatch.setattr(sourceget, "DEFAULT_CONFIG", tmp_path / "default.json")
    assert sourceget.resolve_config_path(None) == Path.home() / "env.json"


def test_an_empty_environment_variable_is_not_a_path(tmp_path, monkeypatch):
    """Exported-but-empty is how a shell profile leaves an unset variable."""
    monkeypatch.setenv("SOURCEGET_CONFIG", "")
    monkeypatch.setattr(sourceget, "DEFAULT_CONFIG", tmp_path / "default.json")
    assert sourceget.resolve_config_path(None) == tmp_path / "default.json"


def test_there_is_no_fallback_next_to_the_script(monkeypatch):
    """ADR-0002: two registries silently coexisting would answer Lookups from
    the wrong one. The default is the home path and nothing else."""
    monkeypatch.delenv("SOURCEGET_CONFIG", raising=False)
    assert sourceget.resolve_config_path(None) == (
        Path.home() / ".sourceget" / "repos.json"
    )
    assert Path(sourceget.__file__).resolve().parent not in (
        sourceget.DEFAULT_CONFIG.parents
    )

"""Tests for the registry layer.

Each test says why the rule exists, not just what it does. The Registry is the
sole source of truth for Lookup (docs/adr/0001), so any rule that silently
drops or merges an entry turns every later question into a confident wrong
answer. That is the failure mode these tests defend against.

Everything here builds its own registry in a tmp_path. Nothing reads the real
one at ~/.sourceget/repos.json.
"""

import io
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


def load_one(path: Path) -> "sourceget.Collection":
    """The only Collection of a Registry that declares one."""
    registry = sourceget.load_registry(path)
    assert len(registry.collections) == 1
    return registry.collections[0]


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
    reg = load_one(path)
    assert reg.tracked == {"a": "git@example.com:a.git", "sub/b": ""}
    assert reg.untracked == {"c": "git@example.com:c.git"}
    assert reg.ignored == ["scratch"]


def test_a_hand_edited_unsorted_registry_is_normalised(tmp_path):
    """Sorting on load as well as on write is what makes registry order a
    property of the tool rather than of whoever last edited the file. sync
    still reports in registry order; that order is now always alphabetical."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "tracked_repos": {"z": "", "a": "", "m": ""},
        "untracked_repos": {"y": "", "b": ""},
        "ignored_repos": ["scratch", "aaa"],
    })
    registry = load_one(path)
    assert list(registry.tracked) == ["a", "m", "z"]
    assert list(registry.untracked) == ["b", "y"]
    assert registry.ignored == ["aaa", "scratch"]


def test_sorting_ignores_case(tmp_path):
    """Eight entries in the real registry carry capitals. Codepoint order would
    strand them all above the lowercase ones, away from their alphabetical
    neighbours, in a file whose whole job is to be read by its owner."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "tracked_repos": {"Zed": "", "ast-grep": "", "ECC": ""},
    })
    assert list(load_one(path).tracked) == [
        "ast-grep", "ECC", "Zed"]


def test_base_dir_is_expanded_and_absolute(tmp_path):
    """Every Repository identity is relative to Base Dir; find returns absolute
    paths, so Base Dir has to be absolute before anything is joined to it."""
    path = write(tmp_path, {"base_dir": "~/code", "tracked_repos": {}})
    base = load_one(path).base_dir
    assert base.is_absolute()
    assert base == Path.home().resolve() / "code"


def test_absent_classes_default_to_empty(tmp_path):
    """A freshly initialised registry names only base_dir. That is a valid
    empty registry, not a broken file."""
    path = write(tmp_path, {"base_dir": str(tmp_path)})
    reg = load_one(path)
    assert (reg.tracked, reg.untracked, reg.ignored) == ({}, {}, [])


def test_null_remote_becomes_empty_string(tmp_path):
    """An entry whose URL is not known yet is written as null or ""; both mean
    the same thing to sync, which fills it in from the checkout's origin."""
    path = write(tmp_path, {
        "base_dir": str(tmp_path),
        "tracked_repos": {"a": None, "b": "  git@example.com:b.git  "},
    })
    reg = load_one(path)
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
    assert "collections" in err  # the init snippet, not just a bare complaint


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


# --------------------------------------------------------------------------
# writing the registry back
# --------------------------------------------------------------------------


def make_registry(tmp_path, **overrides) -> sourceget.Registry:
    fields = dict(
        base_dir=Path(tmp_path),
        base_dir_raw=str(tmp_path),
        tracked={"a": "git@example.com:a.git", "sub/b": ""},
        untracked={"c": "git@example.com:c.git"},
        ignored=["scratch"],
    )
    fields.update(overrides)
    return sourceget.Registry(collections=[sourceget.Collection(**fields)])


def value_columns(text: str, class_key: str) -> list[int]:
    """Column at which each value starts inside one class block."""
    lines = text.splitlines()
    start = lines.index(f'      "{class_key}": {{') + 1
    end = next(i for i in range(start, len(lines))
               if lines[i].startswith("      }"))
    return [line.index('"', line.index(":") + 1) for line in lines[start:end]]


def test_a_registry_survives_a_write_and_a_read(tmp_path):
    """One write path serves all three mutations (fill a blank URL, add an
    entry, drop one), so the only thing worth asserting is that whatever the
    Registry holds is what comes back off disk."""
    path = tmp_path / "repos.json"
    written = make_registry(tmp_path)
    sourceget.write_registry(path, written)
    assert sourceget.load_registry(path) == written


def test_an_empty_registry_survives_a_write_and_a_read(tmp_path):
    """The shape a fresh init produces, before scan has classified anything."""
    path = tmp_path / "repos.json"
    written = make_registry(tmp_path, tracked={}, untracked={}, ignored=[])
    sourceget.write_registry(path, written)
    assert sourceget.load_registry(path) == written


def test_non_ascii_directories_stay_readable(tmp_path):
    """The registry is a file its owner reads. \\u6587\\u6863 helps nobody."""
    path = tmp_path / "repos.json"
    written = make_registry(tmp_path, tracked={"文档/笔记": "git@example.com:n.git"})
    sourceget.write_registry(path, written)
    assert "文档/笔记" in path.read_text(encoding="utf-8")
    assert sourceget.load_registry(path) == written


def test_base_dir_is_written_as_authored(tmp_path):
    """Expanding ~ on the first rewrite would pin the registry to one machine,
    which is the opposite of what the fixed home path buys."""
    path = tmp_path / "repos.json"
    sourceget.write_registry(path, make_registry(
        tmp_path, base_dir=Path.home() / "code", base_dir_raw="~/code"))
    assert '"~/code": {' in path.read_text(encoding="utf-8")


def test_every_class_is_written_alphabetically(tmp_path):
    """scan appends the answers it collects; without a sort on the way out, a
    classification made today lands at the bottom of the file forever."""
    path = tmp_path / "repos.json"
    sourceget.write_registry(path, make_registry(
        tmp_path,
        tracked={"z": "", "a": "", "m": ""},
        untracked={"y": "", "b": ""},
        ignored=["scratch", "aaa"]))
    text = path.read_text(encoding="utf-8")
    assert text.index('"a"') < text.index('"m"') < text.index('"z"')
    assert text.index('"b"') < text.index('"y"')
    assert text.index('"aaa"') < text.index('"scratch"')


def test_a_writer_that_lost_the_sort_is_refused(tmp_path):
    """The sort is now a guarantee the registry makes, so the write path has to
    prove its own output holds it — the same standard the round-trip check
    already applies to the JSON itself."""
    path = tmp_path / "repos.json"
    original = '{"base_dir": "/old"}'
    path.write_text(original, encoding="utf-8")
    monkeypatch_text = json.dumps({"collections": {str(tmp_path): {
        "tracked_repos": {"z": "", "a": ""},
        "untracked_repos": {},
        "ignored_repos": [],
    }}})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sourceget, "dump_registry", lambda reg: monkeypatch_text)
        with pytest.raises(ValueError):
            sourceget.write_registry(path, make_registry(
                tmp_path, tracked={"z": "", "a": ""}, untracked={}, ignored=[]))
    assert path.read_text(encoding="utf-8") == original


def test_alignment_is_regenerated_not_preserved(tmp_path):
    """The hand-maintained alignment this replaces had already drifted in
    several entries. Regenerating it is what lets one writer handle inserts."""
    text = sourceget.dump_registry(make_registry(tmp_path, tracked={
        "a": "git@example.com:a.git",
        "a-much-longer-directory": "git@example.com:b.git",
        "mid": "git@example.com:c.git",
    }))
    columns = value_columns(text, "tracked_repos")
    assert len(set(columns)) == 1, text


def test_the_generated_text_is_json_with_a_trailing_newline(tmp_path):
    text = sourceget.dump_registry(make_registry(tmp_path))
    assert text.endswith("}\n")
    json.loads(text)  # raises if the hand-built commas are wrong


def test_the_previous_registry_is_backed_up(tmp_path):
    """The registry has no version history (docs/adr/0002), so the one
    backup is the only undo scan offers."""
    path = tmp_path / "repos.json"
    path.write_text('{"base_dir": "/old"}', encoding="utf-8")
    sourceget.write_registry(path, make_registry(tmp_path))
    assert (tmp_path / "repos.json.bak").read_text(encoding="utf-8") == (
        '{"base_dir": "/old"}'
    )


def test_a_formatter_bug_leaves_the_registry_untouched(tmp_path, monkeypatch):
    """The round-trip check already caught a real formatter bug during the
    migration. Half a registry is worse than a failed write."""
    path = tmp_path / "repos.json"
    original = '{"base_dir": "/old", "tracked_repos": {"keep": ""}}'
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(sourceget, "dump_registry", lambda reg: '{"base_dir": "/old"}')
    with pytest.raises(ValueError):
        sourceget.write_registry(path, make_registry(tmp_path))
    assert path.read_text(encoding="utf-8") == original


def test_unparseable_output_leaves_the_registry_untouched(tmp_path, monkeypatch):
    """A missing comma is the formatter bug that is easiest to write."""
    path = tmp_path / "repos.json"
    original = '{"base_dir": "/old"}'
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(sourceget, "dump_registry", lambda reg: "{oops")
    with pytest.raises(ValueError):
        sourceget.write_registry(path, make_registry(tmp_path))
    assert path.read_text(encoding="utf-8") == original


# --------------------------------------------------------------------------
# matching and ranking
# --------------------------------------------------------------------------


@pytest.mark.parametrize("query, identity", [
    ("ccloop", "ccloop"),          # the whole identity
    ("ccloop", "loop/ccloop"),     # the last segment
    ("loop/ccloop", "loop/ccloop"),  # what find --json reports as `name`
])
def test_exact_matches_an_identity_or_its_last_segments(query, identity):
    """`loop/ccloop` is the project ccloop, so its last segment has to answer.
    The whole identity has to answer too: that string is what find --json
    prints as `name`, and a name the tool emits must be a name it accepts."""
    assert sourceget.match(query, identity)


@pytest.mark.parametrize("query, identity", [
    ("oop", "loop/ccloop"),      # a suffix, but not a segment
    ("loop", "loop/ccloop"),     # a leading segment, not a trailing one
    ("cc", "loop/ccloop"),       # a prefix of the last segment
    ("ccloop-extra", "ccloop"),  # the other direction
    ("cc*", "loop/ccloop"),      # a glob is a fuzzy query, not an exact one
])
def test_exact_stops_at_a_segment_boundary(query, identity):
    """Exact means the directory name, whole. Everything looser is what the
    fuzzy stage is for, and reaching it should be a visible event."""
    assert not sourceget.match(query, identity)
    assert sourceget.rank(query, identity) is None


@pytest.mark.parametrize("query, identity", [
    ("ecc", "ECC"),
    ("ECC", "ecc"),
    ("Loop/CCloop", "loop/ccloop"),
])
def test_exact_ignores_case_by_default(query, identity):
    """Eight directories in this tree carry capitals and an agent will type
    them lowercase. Before this, `sync ecc` matched nothing while ECC existed
    on disk — an inconsistency an agent cannot debug."""
    assert sourceget.match(query, identity)


def test_case_sensitive_makes_the_match_literal():
    """The one flag that says "I mean these bytes". Two checkouts differing
    only in case are the case it exists for."""
    assert not sourceget.match("ecc", "ECC", case_sensitive=True)
    assert sourceget.match("ECC", "ECC", case_sensitive=True)
    assert not sourceget.match("ecc", "ECC", fuzzy=True, case_sensitive=True)
    assert sourceget.match("EC", "ECC", fuzzy=True, case_sensitive=True)


def test_the_whole_identity_outranks_a_segment_suffix():
    """Asking for `loop/ccloop` when both it and `x/loop/ccloop` exist is a
    query that named one of them exactly; that one goes first."""
    identities = ["x/loop/ccloop", "loop/ccloop"]
    assert sorted(identities, key=lambda i: sourceget.rank("loop/ccloop", i)) == [
        "loop/ccloop", "x/loop/ccloop"]
    assert sourceget.RANK_IDENTITY < sourceget.RANK_SEGMENT


@pytest.mark.parametrize("query, identity", [
    ("ecc", "ECC"),
    ("Loop/CC", "loop/ccloop"),
    ("sk*", "SKILLS"),
    ("*CC*", "loop/ccloop"),
])
def test_fuzzy_matching_ignores_case(query, identity):
    assert sourceget.match(query, identity, fuzzy=True)


@pytest.mark.parametrize("query, identity", [
    ("nope", "loop/ccloop"),
    ("ccloop/", "loop/ccloop"),
    ("cc*", "loop/ccloop"),  # glob anchors on the whole identity, as sync always did
])
def test_what_does_not_match_even_fuzzily(query, identity):
    assert not sourceget.match(query, identity, fuzzy=True)
    assert sourceget.rank(query, identity, fuzzy=True) is None


@pytest.mark.parametrize("query, identity, level", [
    ("ccloop", "ccloop", sourceget.RANK_EXACT),
    ("ccloop", "ccloop-extra", sourceget.RANK_PREFIX),
    ("ccloop", "my-ccloop", sourceget.RANK_SUBSTRING),
    ("ccloop", "ccloop-tools/notes", sourceget.RANK_PATH),
    ("cc?oop", "ccloop", sourceget.RANK_GLOB),
])
def test_the_basename_outranks_the_path(query, identity, level):
    """An agent asking for "ccloop" wants the project called ccloop, not the
    unrelated one that merely lives under a directory of that name. A glob
    ranks last: it is the deliberate query, so it needs no help winning."""
    assert sourceget.rank(query, identity, fuzzy=True)[0] == level


def test_a_nested_identity_ranks_on_its_last_segment(tmp_path):
    """loop/ccloop is the project ccloop; the leading segment is where it
    happens to sit."""
    assert sourceget.rank("ccloop", "loop/ccloop",
                          fuzzy=True)[0] == sourceget.RANK_EXACT


def test_ranking_order_is_the_documented_one():
    """A literal query cannot reach the glob level, so the four literal levels
    are ordered here and the glob level is pinned by the constants below."""
    identities = ["z/ccloop", "my-ccloop", "ccloop-extra", "ccloop-tools/notes"]
    ordered = sorted(identities,
                     key=lambda i: sourceget.rank("ccloop", i, fuzzy=True))
    assert ordered == ["z/ccloop", "ccloop-extra", "my-ccloop",
                       "ccloop-tools/notes"]
    assert (sourceget.RANK_EXACT < sourceget.RANK_PREFIX
            < sourceget.RANK_SUBSTRING < sourceget.RANK_PATH
            < sourceget.RANK_GLOB)


def test_ties_are_alphabetical():
    """Two projects of the same name under different parents have no reason to
    prefer one; a stable order beats dictionary order."""
    identities = ["z/ccloop", "a/ccloop", "m/ccloop"]
    assert sorted(identities,
                  key=lambda i: sourceget.rank("ccloop", i, fuzzy=True)) == [
        "a/ccloop", "m/ccloop", "z/ccloop"
    ]


@pytest.mark.parametrize("fuzzy", [False, True])
@pytest.mark.parametrize("case_sensitive", [False, True])
def test_match_and_rank_cannot_drift(fuzzy, case_sensitive):
    """find ranks and sync only filters, but both ask the same question. One
    implementation is the point — two would diverge the way they already had.
    Adding two modes doubles the ways they could, so both are pinned here."""
    identities = ["ccloop", "loop/ccloop", "ECC", "unrelated", "cc?oop"]
    for query in ["ccloop", "ECC", "cc*", "*cc*", "", "nope", "loop/ccloop"]:
        for identity in identities:
            assert sourceget.match(
                query, identity, fuzzy=fuzzy, case_sensitive=case_sensitive
            ) == (
                sourceget.rank(query, identity, fuzzy=fuzzy,
                               case_sensitive=case_sensitive) is not None
            ), (query, identity)


def test_sync_selection_is_case_insensitive():
    """The behavioural half of the rename: `sync ecc` starts matching ECC."""
    repos = [sourceget.Repo(index=0, dir="ECC", remote="", base_dir=Path()),
             sourceget.Repo(index=1, dir="other", remote="", base_dir=Path())]
    assert [r.dir for r in sourceget.select(repos, ["ecc"])[0]] == ["ECC"]


def test_sync_with_no_pattern_selects_everything():
    repos = [sourceget.Repo(index=0, dir="a", remote="", base_dir=Path()),
             sourceget.Repo(index=1, dir="b", remote="", base_dir=Path())]
    assert sourceget.select(repos, [])[0] == repos


def test_sync_selects_exactly_before_falling_back():
    """`sync ccloop` with both ccloop and ccloop-extra present used to pull
    both. Naming one repository should sync that one."""
    repos = [sourceget.Repo(index=0, dir="ccloop", remote="", base_dir=Path()),
             sourceget.Repo(index=1, dir="ccloop-extra", remote="", base_dir=Path())]
    chosen, unmatched, fell_back = sourceget.select(repos, ["ccloop"])
    assert ([r.dir for r in chosen], unmatched, fell_back) == (
        ["ccloop"], [], [])


def test_sync_still_selects_a_whole_subtree_by_falling_back():
    """`sync loop` matches no repository exactly, so it falls back — which is
    what keeps the habit of pulling everything under loop/ working."""
    repos = [sourceget.Repo(index=0, dir="loop/a", remote="", base_dir=Path()),
             sourceget.Repo(index=1, dir="loop/b", remote="", base_dir=Path()),
             sourceget.Repo(index=2, dir="other", remote="", base_dir=Path())]
    chosen, unmatched, fell_back = sourceget.select(repos, ["loop"])
    assert ([r.dir for r in chosen], unmatched, fell_back) == (
        ["loop/a", "loop/b"], [], ["loop"])


# --------------------------------------------------------------------------
# the command surface
# --------------------------------------------------------------------------


def parse(argv):
    parser, _ = sourceget.build_parser()
    return parser.parse_args(argv)


def exits(argv, code):
    """Run main() and assert the exit code, whether it returned or raised."""
    try:
        assert sourceget.main(argv) == code
    except SystemExit as exc:
        assert exc.code == code


def test_a_bare_invocation_asks_for_a_command():
    """No implicit default. The cost of guessing is a directory named `find`
    that could never be synced again."""
    exits([], 2)


def test_a_directory_named_find_stays_syncable():
    args = parse(["sync", "find"])
    assert (args.command, args.patterns) == ("sync", ["find"])


def test_an_unknown_command_exits_2():
    exits(["nonsense"], 2)


def test_help_lists_the_commands(capsys):
    exits(["help"], 0)
    out = capsys.readouterr().out
    for command in ["sync", "help"]:
        assert command in out


def test_help_for_a_command_states_its_exit_codes(capsys):
    """The exit codes and the stdout/stderr split are the part of the help an
    agent needs and a human mostly does not. If they are not here, an agent
    has to discover them by trial."""
    exits(["help", "sync"], 0)
    out = capsys.readouterr().out
    assert "exit" in out
    assert "stdout" in out and "stderr" in out


def test_help_for_an_unknown_command_exits_2():
    exits(["help", "nonsense"], 2)


def test_help_has_no_json(capsys):
    """Help is prose for a reader; the machine-readable surface is find --json
    and scan --json."""
    exits(["help", "--json"], 2)


def test_the_config_option_is_available_per_command(tmp_path):
    assert parse(["sync", "-c", str(tmp_path)]).config == tmp_path


# --------------------------------------------------------------------------
# find
# --------------------------------------------------------------------------


def registry_on_disk(tmp_path, tracked=(), untracked=(), ignored=(), missing=(),
                     as_repos=False):
    """A registry whose entries also exist as directories, except `missing`."""
    base = tmp_path / "base"
    for identity in list(tracked) + list(untracked) + list(ignored):
        if identity in missing:
            continue
        if as_repos:
            make_repo(base, identity)
        else:
            (base / identity).mkdir(parents=True)
    path = tmp_path / "repos.json"
    path.write_text(json.dumps({
        "base_dir": str(base),
        "tracked_repos": {i: f"git@example.com:{i}.git" for i in tracked},
        "untracked_repos": {i: f"git@example.com:{i}.git" for i in untracked},
        "ignored_repos": list(ignored),
    }), encoding="utf-8")
    return path


def find(capsys, config, *argv):
    """Run find and hand back (exit code, stdout lines, stderr)."""
    code = sourceget.main(["find", *argv, "-c", str(config)])
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err


def test_find_prints_absolute_paths_that_exist(tmp_path, capsys):
    """An agent pastes this path into a command. A relative one, or one to
    something absent, is worse than no answer at all."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    code, out, _ = find(capsys, config, "ccloop")
    assert code == 0
    assert [Path(line) for line in out] == [(tmp_path / "base" / "ccloop")]
    assert Path(out[0]).is_dir()


def test_stdout_carries_nothing_but_paths(tmp_path, capsys):
    """Everything on stdout is consumed as a path. A count, a header or a
    "did you mean" line there would be read as one."""
    config = registry_on_disk(tmp_path, tracked=["ccloop", "ccloop-extra"])
    code, out, err = find(capsys, config, "-f", "ccloop")
    assert code == 0
    assert len(out) == 2 and all(Path(line).is_dir() for line in out)
    # Not even on stderr: the line count says it, and an agent reading both
    # streams as one had to grep the paths out from under a count line.
    assert err == ""


def test_paths_come_first_when_both_streams_are_read_as_one(tmp_path):
    """An agent's shell reads stdout and stderr as one stream, and a pipe
    buffers stdout but not stderr - so without a flush the notes arrived
    first, on the line a caller takes as the answer."""
    import subprocess
    import sys
    config = registry_on_disk(tmp_path, tracked=["ccloop", "ccloop-extra"])
    out = subprocess.run(
        [sys.executable, sourceget.__file__, "find", "cclo", "absent",
         "-c", str(config)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
    lines = out.splitlines()
    assert [Path(line).is_dir() for line in lines] == [True, True, False, False]
    assert lines[2:] == ["no exact match for 'cclo', fell back to fuzzy",
                         "no match for 'absent'"]


def test_a_single_hit_needs_no_commentary(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    assert find(capsys, config, "ccloop")[2] == ""


def test_untracked_is_findable(tmp_path, capsys):
    """Findability is not about "do we sync it" but "has a human said this is
    a project worth pointing an agent at"."""
    config = registry_on_disk(tmp_path, untracked=["mine"])
    code, out, _ = find(capsys, config, "mine")
    assert (code, len(out)) == (0, 1)


def test_ignored_is_never_findable(tmp_path, capsys):
    """Ignored is the one class that means "must not appear in any result"."""
    config = registry_on_disk(tmp_path, ignored=["scratch"])
    code, out, _ = find(capsys, config, "scratch")
    assert (code, out) == (1, [])


def test_an_entry_that_is_not_on_disk_is_not_returned(tmp_path, capsys):
    """The Registry can go stale. Checking each hit means it can only ever
    cost an answer, never produce a path to something absent (ADR-0001)."""
    config = registry_on_disk(tmp_path, tracked=["gone", "here"],
                              missing=["gone"])
    code, out, _ = find(capsys, config, "*")
    assert (code, [Path(p).name for p in out]) == (0, ["here"])


def test_nothing_found_exits_1(tmp_path, capsys):
    """Distinct from exit 2: the registry was fine, the answer is just no."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    code, out, err = find(capsys, config, "nonsense")
    assert (code, out, err) == (1, [], "")


def test_hits_come_back_ranked(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=[
        "ccloop-tools/notes", "my-ccloop", "ccloop-extra", "z/ccloop"])
    code, out, _ = find(capsys, config, "-f", "ccloop")
    assert [Path(p).name for p in out] == [
        "ccloop", "ccloop-extra", "my-ccloop", "notes"]


def test_an_exact_hit_suppresses_the_merely_similar(tmp_path, capsys):
    """The point of the whole change. `find ccloop` used to hand back
    ccloop-extra and my-ccloop alongside the answer, and an agent taking the
    first line got lucky rather than got it right."""
    config = registry_on_disk(tmp_path, tracked=[
        "ccloop", "ccloop-extra", "my-ccloop", "ccloop-tools/notes"])
    code, out, err = find(capsys, config, "ccloop")
    assert (code, [Path(p).name for p in out]) == (0, ["ccloop"])
    assert err == ""


def test_no_exact_hit_falls_back_and_says_so(tmp_path, capsys):
    """Falling back silently would make the default mode fuzzy in disguise.
    The note is what lets a reader tell "this is it" from "this is like it"."""
    config = registry_on_disk(tmp_path, tracked=["ccloop-extra"])
    code, out, err = find(capsys, config, "ccloop")
    assert (code, [Path(p).name for p in out]) == (0, ["ccloop-extra"])
    assert "fell back to fuzzy" in err


def test_a_query_matching_nothing_at_all_says_nothing(tmp_path, capsys):
    """No hit is not a fallback. exit 1 with a clean stderr keeps
    `sourceget find X || handle-not-found` readable."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    assert find(capsys, config, "nonsense") == (1, [], "")


def test_star_still_lists_everything_through_the_fallback(tmp_path, capsys):
    """`find '*'` is a documented contract for agents. No directory is named
    `*`, so it survives as a fallback rather than as a special case."""
    config = registry_on_disk(tmp_path, tracked=["a"], untracked=["b"])
    code, out, err = find(capsys, config, "*")
    assert (code, sorted(Path(p).name for p in out)) == (0, ["a", "b"])
    assert "fell back to fuzzy" in err


def test_json_reports_whether_the_hit_was_exact(tmp_path, capsys):
    """--json is silent on stderr by design, so the fallback has to be visible
    inside the object or an agent cannot see it at all."""
    config = registry_on_disk(tmp_path, tracked=["ccloop", "ccloop-extra"])
    exact = json.loads("\n".join(find(capsys, config, "ccloop", "--json")[1]))
    assert (exact["exact"], exact["count"]) == (True, 1)
    loose = json.loads("\n".join(find(capsys, config, "cclo", "--json")[1]))
    assert (loose["exact"], loose["count"]) == (False, 2)


def test_fuzzy_never_claims_to_be_exact(tmp_path, capsys):
    """Under -f the exact stage never runs, so no result set is the exact one
    even when a query happens to name a repository."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    payload = json.loads("\n".join(find(capsys, config, "-f", "ccloop", "--json")[1]))
    assert (payload["exact"], payload["count"]) == (False, 1)


def test_case_sensitive_can_miss_what_the_default_finds(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["ECC"])
    assert find(capsys, config, "ecc")[0] == 0
    assert find(capsys, config, "--case-sensitive", "ecc")[0] == 1
    assert find(capsys, config, "--case-sensitive", "ECC")[0] == 0


def test_an_empty_query_is_refused(tmp_path, capsys):
    """An agent interpolating an unset variable would otherwise be handed
    every path in the tree and a success code."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    with pytest.raises(SystemExit) as exc:
        sourceget.main(["find", "", "-c", str(config)])
    assert exc.value.code == 2


def test_json_reports_the_consequence_not_the_class(tmp_path, capsys):
    """`synced` rather than a class name: what an agent needs to know is that
    sync pulls over this checkout, so work left there is lost."""
    config = registry_on_disk(tmp_path, tracked=["theirs"], untracked=["mine"])
    code, out, err = find(capsys, config, "*", "--json")
    payload = json.loads("\n".join(out))
    assert code == 0
    assert payload["query"] == ["*"]
    assert payload["count"] == 2
    assert {m["name"]: m["synced"] for m in payload["matches"]} == {
        "theirs": True, "mine": False}
    assert all(Path(m["path"]).is_dir() for m in payload["matches"])
    assert payload["matches"][0]["remote"] == "git@example.com:mine.git"


def test_json_is_silent_on_stderr(tmp_path, capsys):
    """The count line would land in the middle of a parsed stream for anyone
    redirecting stderr into stdout."""
    config = registry_on_disk(tmp_path, tracked=["ccloop", "ccloop-extra"])
    assert find(capsys, config, "ccloop", "--json")[2] == ""


def test_json_still_exits_1_when_nothing_matched(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    code, out, _ = find(capsys, config, "nonsense", "--json")
    assert code == 1
    assert json.loads("\n".join(out))["count"] == 0


# --------------------------------------------------------------------------
# walking the tree, and the drift it exposes
# --------------------------------------------------------------------------


def make_repo(base: Path, identity: str) -> Path:
    path = base / identity
    (path / ".git").mkdir(parents=True)
    return path


def test_a_directory_with_a_git_is_a_repository(tmp_path):
    make_repo(tmp_path, "ccloop")
    (tmp_path / "notes").mkdir()  # a plain directory is not one
    assert sourceget.walk_repositories(tmp_path) == ["ccloop"]


def test_a_repository_is_identified_by_its_path_below_base_dir(tmp_path):
    make_repo(tmp_path, "loop/ccloop")
    assert sourceget.walk_repositories(tmp_path) == ["loop/ccloop"]


def test_walking_stops_at_a_repository(tmp_path):
    """Submodules, git worktrees and vendored clones are all excluded by this
    one rule, without telling them apart: their content duplicates something
    already reachable at the top level."""
    make_repo(tmp_path, "ccloop")
    make_repo(tmp_path, "ccloop/vendor/inner")
    assert sourceget.walk_repositories(tmp_path) == ["ccloop"]


def test_a_git_file_counts_too(tmp_path):
    """A git worktree has a .git file, not a directory."""
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    assert sourceget.walk_repositories(tmp_path) == ["wt"]


def test_the_result_is_ordered(tmp_path):
    """scan asks about these one at a time; a stable order means an
    interrupted run asks the same questions in the same sequence."""
    for identity in ["z", "a/inner", "m"]:
        make_repo(tmp_path, identity)
    assert sourceget.walk_repositories(tmp_path) == ["a/inner", "m", "z"]


def test_a_symlinked_repository_is_not_a_second_copy(tmp_path):
    """Following links would report the same checkout twice, under two
    identities, and could loop."""
    make_repo(tmp_path, "ccloop")
    (tmp_path / "alias").symlink_to(tmp_path / "ccloop")
    assert sourceget.walk_repositories(tmp_path) == ["ccloop"]


def test_a_directory_that_cannot_be_read_is_reported(tmp_path, capsys):
    """An unreadable directory must not look like an empty one: that would
    silently drop repositories out of the drift report."""
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        sourceget.walk_repositories(tmp_path)
        assert "locked" in capsys.readouterr().err
    finally:
        locked.chmod(0o755)


def test_a_registry_that_matches_the_disk_has_no_drift(tmp_path):
    registry = make_registry(tmp_path, tracked={"a": ""}, untracked={"b": ""},
                             ignored=["c"])
    assert sourceget.find_drift(registry.collections[0], ["a", "b", "c"]) == sourceget.Drift([], [])


def test_a_repository_in_no_class_is_unclassified(tmp_path):
    """Drift in the disk-has-it direction. find cannot answer for it, so it
    has to be surfaced by every command that walks the tree."""
    registry = make_registry(tmp_path, tracked={"a": ""}, untracked={}, ignored=[])
    assert sourceget.find_drift(registry.collections[0], ["a", "new"]).unclassified == ["new"]


def test_an_ignored_repository_is_classified(tmp_path):
    """Ignored means "never findable", not "not yet decided". Asking about it
    again on every run would make the class useless."""
    registry = make_registry(tmp_path, tracked={}, untracked={}, ignored=["scratch"])
    assert sourceget.find_drift(registry.collections[0], ["scratch"]).unclassified == []


def test_an_entry_with_nothing_on_disk_is_stale(tmp_path):
    """Drift in the registry-has-it direction: normal for a tracked entry not
    yet cloned, a dead entry for an untracked or ignored one."""
    registry = make_registry(tmp_path, tracked={"cloned": "", "not-yet": ""},
                             untracked={"gone": ""}, ignored=[])
    assert sourceget.find_drift(registry.collections[0], ["cloned"]).stale == ["not-yet", "gone"]


# --------------------------------------------------------------------------
# sync, on top of the registry
# --------------------------------------------------------------------------


def sync_run(capsys, config, *argv):
    """A dry run, so nothing on the network or on disk is touched."""
    code = sourceget.main(["sync", "-n", *argv, "-c", str(config)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_sync_reports_unclassified_repositories_in_one_line(tmp_path, capsys):
    """A repository nobody has classified is invisible to find. Every command
    that walks the tree has to say so, or the registry goes stale in silence."""
    config = registry_on_disk(tmp_path, tracked=["known"], as_repos=True)
    make_repo(tmp_path / "base", "stranger")
    code, out, _ = sync_run(capsys, config)
    noted = [line for line in out.splitlines() if line.startswith("drift:")]
    assert code == 0
    assert len(noted) == 1
    assert "1 unclassified" in noted[0]


def test_sync_reports_stale_entries_without_removing_them(tmp_path, capsys):
    """A tracked entry with nothing on disk is perfectly normal — it is a
    repository not cloned yet — so this is a note, never a repair."""
    config = registry_on_disk(tmp_path, tracked=["cloned", "not-yet"],
                              missing=["not-yet"], as_repos=True)
    before = (tmp_path / "repos.json").read_text(encoding="utf-8")
    code, out, _ = sync_run(capsys, config)
    assert "1 stale" in out
    assert (tmp_path / "repos.json").read_text(encoding="utf-8") == before


def test_sync_never_prompts_about_drift(tmp_path, capsys, monkeypatch):
    """sync runs unattended in a loop. Only scan asks questions."""
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted"))
    config = registry_on_disk(tmp_path, tracked=["known"], as_repos=True)
    make_repo(tmp_path / "base", "stranger")
    assert sync_run(capsys, config)[0] == 0


def test_a_tree_that_matches_the_registry_says_nothing(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["a"], as_repos=True)
    assert "drift" not in sync_run(capsys, config)[1]


# --------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------


@pytest.fixture
def no_git_calls(monkeypatch):
    """scan reads each checkout's origin; the tmp trees here have no remotes."""
    monkeypatch.setattr(sourceget, "read_origin",
                        lambda path, timeout: f"git@example.com:{path.name}.git")


def replies(monkeypatch, *answers):
    """Feed scan's prompts. Running out of answers is a test failure, not a
    hang: it means scan asked more questions than the test expected."""
    remaining = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(remaining))


def scan_run(capsys, config, *argv):
    code = sourceget.main(["scan", *argv, "-c", str(config)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_scan_json_reports_what_nobody_has_classified(tmp_path, capsys):
    """Exit 1 so a check in a loop notices without parsing anything."""
    config = registry_on_disk(tmp_path, tracked=["known"], as_repos=True)
    make_repo(tmp_path / "base", "stranger")
    code, out, _ = scan_run(capsys, config, "--json")
    assert code == 1
    assert json.loads(out)["collections"][0]["unclassified"] == ["stranger"]


def test_scan_json_exits_0_on_a_clean_tree(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["known"], as_repos=True)
    code, out, _ = scan_run(capsys, config, "--json")
    assert code == 0
    assert json.loads(out)["collections"][0]["unclassified"] == []


def test_scan_json_says_which_class_a_stale_entry_was_in(tmp_path, capsys):
    """A tracked entry with nothing on disk is one not cloned yet; an
    untracked or ignored one is a dead entry. Same drift, different verdict."""
    config = registry_on_disk(tmp_path, tracked=["not-yet"], untracked=["dead"],
                              missing=["not-yet", "dead"], as_repos=True)
    code, out, _ = scan_run(capsys, config, "--json")
    assert json.loads(out)["collections"][0]["stale"] == [
        {"name": "not-yet", "class": "tracked"},
        {"name": "dead", "class": "untracked"},
    ]


def test_scan_names_each_stale_entry_and_its_class(tmp_path, capsys, monkeypatch):
    """A count alone sends the owner to the JSON to find out which entries,
    and the class is the verdict: tracked is not cloned yet, untracked is dead."""
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted"))
    config = registry_on_disk(tmp_path, tracked=["not-yet"], untracked=["dead"],
                              missing=["not-yet", "dead"], as_repos=True)
    _, out, _ = scan_run(capsys, config)
    assert "  not-yet (tracked)" in out.splitlines()
    assert "  dead (untracked)" in out.splitlines()


def test_scan_json_never_asks(tmp_path, capsys, monkeypatch):
    """A prompt would hang an agent on stdin, which is the whole reason this
    mode exists."""
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted"))
    config = registry_on_disk(tmp_path, tracked=["known"], as_repos=True)
    make_repo(tmp_path / "base", "stranger")
    assert scan_run(capsys, config, "--json")[0] == 1


def test_each_answer_lands_in_its_class(tmp_path, capsys, monkeypatch, no_git_calls):
    config = registry_on_disk(tmp_path, as_repos=True)
    for name in ["theirs", "mine", "junk"]:
        make_repo(tmp_path / "base", name)
    replies(monkeypatch, "u", "t", "i")  # asked in disk order: junk, mine, theirs
    code, _, _ = scan_run(capsys, config)
    registry = load_one(config)
    assert code == 0
    assert registry.untracked == {"junk": "git@example.com:junk.git"}
    assert registry.tracked == {"mine": "git@example.com:mine.git"}
    assert registry.ignored == ["theirs"]


def test_ignored_is_recorded_without_a_url(tmp_path, capsys, monkeypatch, no_git_calls):
    """A remote for something never synced and never findable is noise."""
    config = registry_on_disk(tmp_path, as_repos=True)
    make_repo(tmp_path / "base", "scratch")
    replies(monkeypatch, "i")
    scan_run(capsys, config)
    assert load_one(config).ignored == ["scratch"]


def test_skip_leaves_the_question_open(tmp_path, capsys, monkeypatch, no_git_calls):
    """Skip means "ask again next time"; the other three are permanent."""
    config = registry_on_disk(tmp_path, as_repos=True)
    make_repo(tmp_path / "base", "undecided")
    replies(monkeypatch, "s")
    code, _, _ = scan_run(capsys, config)
    registry = load_one(config)
    assert code == 1  # still unclassified
    assert (registry.tracked, registry.untracked, registry.ignored) == ({}, {}, [])


def test_an_unreadable_answer_is_asked_again(tmp_path, capsys, monkeypatch, no_git_calls):
    config = registry_on_disk(tmp_path, as_repos=True)
    make_repo(tmp_path / "base", "one")
    replies(monkeypatch, "yes please", "", "t")
    scan_run(capsys, config)
    assert list(load_one(config).tracked) == ["one"]


def test_an_interrupted_scan_writes_nothing(tmp_path, capsys, monkeypatch, no_git_calls):
    """Half a classified registry is worse than none: the owner would have no
    way to tell which answers had been recorded."""
    config = registry_on_disk(tmp_path, as_repos=True)
    for name in ["one", "two"]:
        make_repo(tmp_path / "base", name)
    before = config.read_text(encoding="utf-8")

    def interrupt(prompt=""):
        if interrupt.asked:
            raise KeyboardInterrupt
        interrupt.asked = True
        return "t"
    interrupt.asked = False
    monkeypatch.setattr("builtins.input", interrupt)

    with pytest.raises(KeyboardInterrupt):
        sourceget.main(["scan", "-c", str(config)])
    assert config.read_text(encoding="utf-8") == before


def test_sourceget_itself_is_never_asked_about(tmp_path, capsys, monkeypatch, no_git_calls):
    """The answer is always the same, and asking again on every machine is
    noise. It is Untracked: its owner drives its git on their own schedule."""
    config = registry_on_disk(tmp_path, as_repos=True)
    make_repo(tmp_path / "base", "sourceget")
    monkeypatch.setattr(sourceget, "self_identity", lambda base, script=None: "sourceget")
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted"))
    code, out, _ = scan_run(capsys, config)
    assert code == 0
    assert list(load_one(config).untracked) == ["sourceget"]
    assert "sourceget" in out  # a notice, not a silent decision


def test_self_identity_follows_the_bin_symlink(tmp_path):
    """Installed as ~/.local/bin/sourceget, __file__ is the symlink; resolving
    it lands on the real file inside base_dir."""
    base = tmp_path / "base"
    script = make_repo(base, "tool") / "sourceget.py"
    script.write_text("", encoding="utf-8")
    link = tmp_path / "bin-sourceget"
    link.symlink_to(script)
    assert sourceget.self_identity(base, script=link) == "tool"


def test_a_script_outside_base_dir_is_nobody(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    elsewhere = tmp_path / "elsewhere" / "sourceget.py"
    elsewhere.parent.mkdir()
    elsewhere.write_text("", encoding="utf-8")
    assert sourceget.self_identity(base, script=elsewhere) is None


# --------------------------------------------------------------------------
# the live region
# --------------------------------------------------------------------------


class FakeTTY(io.StringIO):
    """A stream that claims to be a terminal, so the region draws."""

    def isatty(self) -> bool:
        return True


def test_the_region_stays_silent_when_the_stream_is_not_a_terminal():
    """Redirected output is archived or read by a program. Overwriting in
    place means nothing there, and the escapes that do the overwriting are
    corruption in a log file, so a non-terminal gets nothing at all."""
    stream = io.StringIO()  # a plain StringIO is not a tty
    live = sourceget.Live(total=3, stream=stream)
    live.start("slow", at=0.0)
    live.draw(now=90.0, columns=80)
    live.clear()
    assert stream.getvalue() == ""


def test_the_longest_running_repository_comes_first():
    """The whole point of the region is to name what is stuck, and the one
    running longest is that answer. Sorting it to the front is what makes it
    the last thing truncation would ever drop."""
    live = sourceget.Live(total=9, stream=FakeTTY())
    live.start("quick", at=50.0)
    live.start("stuck", at=0.0)
    live.start("middling", at=20.0)
    assert [name for name, _ in live.snapshot(now=60.0)] == [
        "stuck", "middling", "quick"]


def test_a_finished_repository_leaves_the_region():
    """A region still naming work that is already done is the same confident
    wrong answer a stale Registry gives, just faster."""
    live = sourceget.Live(total=2, stream=FakeTTY())
    live.start("a", at=0.0)
    live.start("b", at=0.0)
    live.finish("a")
    assert [name for name, _ in live.snapshot(now=1.0)] == ["b"]


def test_the_line_never_outgrows_the_terminal():
    """A line wider than the terminal wraps, and a wrapped line cannot be
    erased by the single-line escape that redraws it: the region would smear
    down the screen instead of staying in one place."""
    live = sourceget.Live(total=40, stream=FakeTTY())
    for i in range(12):
        live.start(f"repo-{i:02d}", at=float(i))
    line = live.render(now=100.0, columns=80)
    assert len(line) <= 80
    assert line.endswith("more")
    assert "repo-00" in line  # the slowest, and never the one dropped


def test_seconds_are_written_for_a_glance():
    """The region is one line read at a glance while something else has your
    attention. Past a minute the bare second count stops being readable, and
    the zero padding keeps the column from jittering as the number rolls."""
    assert sourceget.human_seconds(0) == "0s"
    assert sourceget.human_seconds(45.9) == "45s"
    assert sourceget.human_seconds(60) == "1m00s"
    assert sourceget.human_seconds(62) == "1m02s"


def test_a_redraw_erases_the_one_before_it():
    """Without the erase, every tick would leave its predecessor behind and a
    one-second cadence would fill the screen inside a minute."""
    stream = FakeTTY()
    live = sourceget.Live(total=2, stream=stream)
    live.start("a", at=0.0)
    live.draw(now=1.0, columns=80)
    first = stream.getvalue()
    live.draw(now=2.0, columns=80)
    assert stream.getvalue()[len(first):].startswith("\r\x1b[2K")


def test_the_region_is_gone_once_nothing_is_running():
    """sync ends by printing a summary. A leftover status line stranded above
    it would claim work is still in flight after the run has finished."""
    stream = FakeTTY()
    live = sourceget.Live(total=1, stream=stream)
    live.start("a", at=0.0)
    live.draw(now=1.0, columns=80)
    live.finish("a")
    live.clear()
    assert stream.getvalue().endswith("\r\x1b[2K")


# --------------------------------------------------------------------------
# several queries at once
# --------------------------------------------------------------------------


def test_each_query_falls_back_on_its_own(tmp_path, capsys):
    """Asking for two repositories is two questions that happen to share a
    command line. Resolved together, one exact hit answers for all of them and
    the queries that needed the fallback vanish from the result without a
    word - which is exactly what `sync ccloop widget` used to do."""
    config = registry_on_disk(tmp_path, tracked=["ccloop", "widget-extra"])
    code, out, err = find(capsys, config, "ccloop", "widget")
    assert code == 0
    assert sorted(Path(p).name for p in out) == ["ccloop", "widget-extra"]
    assert "no exact match for 'widget'" in err
    assert "no exact match for 'ccloop'" not in err


def test_one_query_matching_nothing_fails_the_whole_find(tmp_path, capsys):
    """Two paths handed back for three questions and reported as success is
    how a caller ends up acting on a repository it never asked about while the
    one it needed is quietly missing."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"])
    code, out, err = find(capsys, config, "ccloop", "nonsense")
    assert code == 1
    assert [Path(p).name for p in out] == ["ccloop"]  # the hit is still given
    assert "no match for 'nonsense'" in err


def test_a_repository_named_twice_is_printed_once(tmp_path, capsys):
    """stdout is consumed as a list of paths, so a repeat is a second unit of
    work for whatever reads it."""
    config = registry_on_disk(tmp_path, tracked=["loop/ccloop"])
    code, out, _ = find(capsys, config, "ccloop", "loop/ccloop")
    assert (code, len(out)) == (0, 1)


def test_json_credits_each_hit_to_the_query_that_found_it(tmp_path, capsys):
    """One overall `exact` cannot say which of several queries was answered
    loosely, and --json is silent on stderr, so an agent would be left unable
    to tell the repository it named from one that merely resembles it."""
    config = registry_on_disk(tmp_path, tracked=["ccloop", "widget-extra"])
    code, out, _ = find(capsys, config, "ccloop", "widget", "absent", "--json")
    payload = json.loads("\n".join(out))
    assert code == 1  # `absent` went unanswered
    assert payload["query"] == ["ccloop", "widget", "absent"]
    assert payload["exact"] is False
    assert payload["unmatched"] == ["absent"]
    assert {m["query"]: m["exact"] for m in payload["matches"]} == {
        "ccloop": True, "widget": False}


def test_json_stays_exact_only_when_every_query_was(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["a", "b"])
    code, out, _ = find(capsys, config, "a", "b", "--json")
    payload = json.loads("\n".join(out))
    assert (code, payload["exact"], payload["unmatched"]) == (0, True, [])


def test_sync_refuses_before_touching_anything_when_a_pattern_misses(
        tmp_path, capsys):
    """It used to sync the patterns that did match and say nothing about the
    rest, so a typo in one of five was invisible. Being asked to sync
    something that is not there is a broken command line, not a partial job -
    and saying so has to happen before the first clone, not after."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], as_repos=True)
    exits(["sync", "ccloop", "nonsense", "-c", str(config)], 2)
    captured = capsys.readouterr()
    assert "nonsense" in captured.err
    assert "Syncing" not in captured.out  # it never started


def test_sync_falls_back_per_pattern():
    """`sync ccloop loop` has to sync ccloop exactly and still pull all of
    loop/. One pattern naming a repository cannot cancel another's fallback."""
    repos = [sourceget.Repo(index=0, dir="ccloop", remote="", base_dir=Path()),
             sourceget.Repo(index=1, dir="loop/a", remote="", base_dir=Path()),
             sourceget.Repo(index=2, dir="loop/b", remote="", base_dir=Path())]
    chosen, unmatched, fell_back = sourceget.select(repos, ["ccloop", "loop"])
    assert [r.dir for r in chosen] == ["ccloop", "loop/a", "loop/b"]
    assert (unmatched, fell_back) == ([], ["loop"])


# --------------------------------------------------------------------------
# relocations
# --------------------------------------------------------------------------


def drift_of(config):
    registry = load_one(config)
    on_disk = sourceget.walk_repositories(registry.base_dir)
    return [(registry, sourceget.find_drift(registry, on_disk))]


def origin_is(monkeypatch, url):
    monkeypatch.setattr(sourceget, "read_origin", lambda path, timeout: url)


def bare_registry(tmp_path, **classes):
    path = tmp_path / "repos.json"
    path.write_text(json.dumps({
        "base_dir": str(tmp_path / "base"),
        "tracked_repos": classes.get("tracked", {}),
        "untracked_repos": classes.get("untracked", {}),
        "ignored_repos": classes.get("ignored", []),
    }), encoding="utf-8")
    return path


def test_a_moved_repository_is_recognised_by_its_origin(tmp_path, monkeypatch):
    """A move leaves both halves of the drift at once: the old path stale, the
    new one unclassified. Left unpaired, scan records a second entry and sync
    clones the old path back, and the tree ends up carrying two checkouts of
    one project - which is the whole reason for looking."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], missing=["ccloop"],
                              as_repos=True)
    make_repo(tmp_path / "base", "tools/ccloop")
    origin_is(monkeypatch, "git@example.com:ccloop.git")
    drifts = drift_of(config)
    assert [(m.old, m.new, m.cls)
            for m in sourceget.find_relocations(drifts)] == [
        ("ccloop", "tools/ccloop", "tracked")]


def test_a_move_that_also_renames_is_still_a_move(tmp_path, monkeypatch):
    """Moving and renaming in one breath is one action. The origin is what
    proves identity, so the directory name is free to change."""
    config = registry_on_disk(tmp_path, tracked=["loop/ccloop"],
                              missing=["loop/ccloop"], as_repos=True)
    make_repo(tmp_path / "base", "tools/renamed")
    origin_is(monkeypatch, "git@example.com:loop/ccloop.git")
    drifts = drift_of(config)
    assert [(m.old, m.new)
            for m in sourceget.find_relocations(drifts)] == [
        ("loop/ccloop", "tools/renamed")]


def test_two_entries_sharing_an_origin_are_left_alone(tmp_path, monkeypatch):
    """The reward for guessing here is a rewritten path in a file with no
    version history. Ambiguity has to produce silence, not a best effort."""
    config = bare_registry(tmp_path, tracked={
        "a": "git@example.com:same.git", "b": "git@example.com:same.git"})
    make_repo(tmp_path / "base", "new-home")
    origin_is(monkeypatch, "git@example.com:same.git")
    drifts = drift_of(config)
    assert sourceget.find_relocations(drifts) == []


def test_an_ignored_entry_is_never_a_relocation(tmp_path, monkeypatch):
    """Ignored is a bare list because a URL for something never synced and
    never findable is noise. With no URL there is no evidence, and a matching
    name alone was rejected as evidence - it is how unrelated repositories
    called docs or examples would get paired."""
    config = registry_on_disk(tmp_path, ignored=["scratch"],
                              missing=["scratch"], as_repos=True)
    make_repo(tmp_path / "base", "moved-scratch")
    origin_is(monkeypatch, "git@example.com:scratch.git")
    drifts = drift_of(config)
    assert sourceget.find_relocations(drifts) == []


def test_an_entry_with_no_url_is_no_evidence(tmp_path, monkeypatch):
    config = bare_registry(tmp_path, tracked={"gone": ""})
    make_repo(tmp_path / "base", "arrived")
    origin_is(monkeypatch, "git@example.com:gone.git")
    drifts = drift_of(config)
    assert sourceget.find_relocations(drifts) == []


def test_confirming_a_move_rewrites_the_path_and_keeps_the_class(
        tmp_path, capsys, monkeypatch):
    """The class and the URL travel with the repository: it is the same
    project at a new address, not a new one to classify from scratch. Only one
    question is asked, so replies running dry would fail this test."""
    config = registry_on_disk(tmp_path, untracked=["mine"], missing=["mine"],
                              as_repos=True)
    make_repo(tmp_path / "base", "projects/mine")
    origin_is(monkeypatch, "git@example.com:mine.git")
    replies(monkeypatch, "y")
    code, _, _ = scan_run(capsys, config)
    registry = load_one(config)
    assert code == 0  # both halves of the drift resolved at once
    assert registry.untracked == {"projects/mine": "git@example.com:mine.git"}
    assert registry.tracked == {}


def test_declining_a_move_leaves_both_sides_alone(tmp_path, capsys,
                                                  monkeypatch):
    """Answering no means these are two repositories that happen to share an
    origin. The new one is then classified like any other, and the old entry
    stays exactly where it was - scan repairs nothing it was not told to."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], missing=["ccloop"],
                              as_repos=True)
    make_repo(tmp_path / "base", "tools/ccloop")
    origin_is(monkeypatch, "git@example.com:ccloop.git")
    replies(monkeypatch, "n", "t")
    code, _, _ = scan_run(capsys, config)
    assert code == 0
    assert set(load_one(config).tracked) == {
        "ccloop", "tools/ccloop"}


def test_only_y_or_n_answers_the_move_question(tmp_path, capsys, monkeypatch):
    """Same rule as the classification prompt: a permanent decision must not
    be read out of the first letter of free text."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], missing=["ccloop"],
                              as_repos=True)
    make_repo(tmp_path / "base", "tools/ccloop")
    origin_is(monkeypatch, "git@example.com:ccloop.git")
    replies(monkeypatch, "yeah, probably", "yes")
    code, _, _ = scan_run(capsys, config)
    assert code == 0
    assert set(load_one(config).tracked) == {"tools/ccloop"}


def test_nothing_is_written_when_the_move_question_is_interrupted(
        tmp_path, monkeypatch):
    """The move round is part of the same all-or-nothing pass: a registry
    holding some answers and not others gives no way to tell which."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], missing=["ccloop"],
                              as_repos=True)
    make_repo(tmp_path / "base", "tools/ccloop")
    origin_is(monkeypatch, "git@example.com:ccloop.git")
    before = config.read_text(encoding="utf-8")

    def closed(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    with pytest.raises(KeyboardInterrupt):
        sourceget.main(["scan", "-c", str(config)])
    assert config.read_text(encoding="utf-8") == before


def test_scan_json_reports_a_move_without_calling_the_tree_clean(
        tmp_path, capsys, monkeypatch):
    """An unconfirmed candidate is still unclassified: the repository on disk
    is one the Registry does not know, and sync would still clone the old path
    back. Dropping it from the other two lists would exit 0 and tell an agent
    the drift was gone."""
    config = registry_on_disk(tmp_path, tracked=["ccloop"], missing=["ccloop"],
                              as_repos=True)
    make_repo(tmp_path / "base", "tools/ccloop")
    origin_is(monkeypatch, "git@example.com:ccloop.git")
    code, out, _ = scan_run(capsys, config, "--json")
    payload = json.loads(out)["collections"][0]
    assert code == 1
    assert payload["moved"] == [
        {"from": "ccloop", "to": "tools/ccloop", "class": "tracked",
         "to_base_dir": str(tmp_path / "base")}]
    assert payload["unclassified"] == ["tools/ccloop"]
    assert payload["stale"] == [{"name": "ccloop", "class": "tracked"}]


def test_sync_will_not_clone_a_repository_that_moved(tmp_path):
    """Cloning the old path back recreates it, the entry stops being stale,
    and the evidence of the move is gone for good - leaving two checkouts of
    one project, which is exactly what the detection exists to prevent. It
    refuses to act rather than repairing anything: the Registry is untouched."""
    opts = sourceget.Options(prefer=None, timeout=5, dry_run=False,
                             moved={tmp_path / "old": "new"})
    repo = sourceget.Repo(index=0, dir="old", remote="git@example.com:x.git",
                          base_dir=tmp_path)
    res = sourceget.sync_repo(repo, opts)
    assert res.status == sourceget.SKIPPED
    assert "new" in res.detail


# --------------------------------------------------------------------------
# collections
# --------------------------------------------------------------------------


def two_collections(tmp_path, code=None, work=None):
    """A Registry in the Collections form, over tmp/code and tmp/work.

    Each argument maps a class key to its entries; every Tracked and Untracked
    entry also exists on disk as a repository, so find can answer for it.
    """
    body = {}
    for name, classes in (("code", code or {}), ("work", work or {})):
        base = tmp_path / name
        base.mkdir(exist_ok=True)
        for key in ("tracked_repos", "untracked_repos"):
            for identity in classes.get(key, {}):
                make_repo(base, identity)
        body[str(base)] = classes
    return write(tmp_path, {"collections": body})


def test_a_registry_can_hold_several_collections(tmp_path):
    """Checkouts living under two roots used to need two Registries, and two
    Registries silently coexisting is what ADR-0002 refuses. One Registry
    holding both keeps every answer coming from one file."""
    config = two_collections(
        tmp_path,
        code={"tracked_repos": {"a": "git@example.com:a.git"}},
        work={"untracked_repos": {"b": "git@example.com:b.git"}})
    registry = sourceget.load_registry(config)
    assert [(c.base_dir, list(c.tracked), list(c.untracked))
            for c in registry.collections] == [
        (tmp_path / "code", ["a"], []), (tmp_path / "work", [], ["b"])]


def test_the_single_base_dir_form_is_read_and_rewritten_as_collections(tmp_path):
    """Every Registry in existence is in the old form, so refusing it would
    break every install. It is read as one Collection, and the next write that
    has a reason to happen replaces it - the backup keeping what was read."""
    original = json.dumps({"base_dir": "~/code",
                           "tracked_repos": {"a": "git@example.com:a.git"}})
    path = write_raw(tmp_path, original)
    registry = sourceget.load_registry(path)
    sourceget.write_registry(path, registry)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written == {"collections": {"~/code": {
        "tracked_repos": {"a": "git@example.com:a.git"},
        "untracked_repos": {}, "ignored_repos": [], "ignored_dirs": []}}}
    assert (tmp_path / "repos.json.bak").read_text(encoding="utf-8") == original
    assert sourceget.load_registry(path) == registry


def test_two_collections_survive_a_write_and_a_read(tmp_path):
    config = two_collections(
        tmp_path,
        work={"tracked_repos": {"z": "", "b": ""}},
        code={"ignored_repos": ["tmp"]})
    registry = sourceget.load_registry(config)
    sourceget.write_registry(config, registry)
    assert sourceget.load_registry(config) == registry
    text = config.read_text(encoding="utf-8")
    # Registry Order applies to the Base Dirs too.
    assert text.index(str(tmp_path / "code")) < text.index(str(tmp_path / "work"))


@pytest.mark.parametrize("inner", ["code/skills", "code"])
def test_overlapping_base_dirs_are_refused(tmp_path, inner):
    """One directory under two Base Dirs would have two identities and be
    walked twice - the same contradiction as a directory in two classes, and
    refused for the same reason rather than resolved."""
    refuses(write(tmp_path, {"collections": {
        str(tmp_path / "code"): {},
        str(tmp_path / inner) + "/": {},
    }}))


@pytest.mark.parametrize("stray", ["base_dir", "tracked_repos", "ignored_repos"])
def test_entries_beside_collections_are_refused(tmp_path, stray):
    """Two places to put an entry would mean two answers to where it is."""
    refuses(write(tmp_path, {"collections": {str(tmp_path): {}},
                             stray: [] if stray == "ignored_repos" else
                             ({} if stray == "tracked_repos" else "~/x")}))


@pytest.mark.parametrize("collections", [{}, [], "~/code"])
def test_collections_must_name_at_least_one_base_dir(tmp_path, collections):
    refuses(write(tmp_path, {"collections": collections}))


def test_the_old_single_list_schema_is_refused_inside_a_collection(tmp_path):
    refuses(write(tmp_path, {"collections": {str(tmp_path): {"repos": {}}}}))


def test_one_identity_in_two_collections_is_two_repositories(tmp_path):
    """Identity is a Collection and a path. Rejecting the pair as a duplicate
    would forbid the very layout several Collections exist for."""
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"ripgrep": ""}},
                             work={"untracked_repos": {"ripgrep": ""}})
    registry = sourceget.load_registry(config)
    assert len(registry.collections) == 2


def test_find_answers_from_every_collection(tmp_path, capsys):
    """Two exact hits are two answers. Printing one would hand an agent half
    of what is there and call it the whole."""
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"ripgrep": ""}},
                             work={"untracked_repos": {"tools/ripgrep": ""}})
    code, out, _ = find(capsys, config, "ripgrep")
    assert code == 0
    assert out == [str(tmp_path / "code" / "ripgrep"),
                   str(tmp_path / "work" / "tools" / "ripgrep")]


def test_find_json_says_which_base_dir_a_name_is_relative_to(tmp_path, capsys):
    """`name` stays relative, as every existing caller reads it; `base_dir`
    beside it is what tells two hits of one name apart."""
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"ripgrep": ""}},
                             work={"tracked_repos": {"ripgrep": ""}})
    _, out, _ = find(capsys, config, "ripgrep", "--json")
    payload = json.loads("\n".join(out))
    assert [(m["name"], m["base_dir"]) for m in payload["matches"]] == [
        ("ripgrep", str(tmp_path / "code")), ("ripgrep", str(tmp_path / "work"))]


def test_sync_covers_every_collection_without_prefixing_names(tmp_path, capsys):
    """sync's progress lines stay bare names, by the owner's decision, while
    the header says which Base Dirs the run covers."""
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"a": ""}},
                             work={"tracked_repos": {"b": ""}})
    code, out, _ = sync_run(capsys, config)
    assert code == 0
    assert f"into {tmp_path / 'code'}, {tmp_path / 'work'} " in out
    progress = [line for line in out.splitlines() if line.startswith("[")]
    assert len(progress) == 2
    assert all(str(tmp_path) not in line for line in progress)


def test_scan_names_the_base_dir_when_there_are_several(
        tmp_path, capsys, monkeypatch, no_git_calls):
    """With two Collections, `stranger` alone does not say which one is being
    asked about, and the answer is recorded in exactly one of them."""
    config = two_collections(tmp_path, code={}, work={})
    make_repo(tmp_path / "work", "stranger")
    prompts = []

    def answer(prompt=""):
        prompts.append(prompt)
        return "u"
    monkeypatch.setattr("builtins.input", answer)
    scan_run(capsys, config)
    assert prompts[0].startswith(f"{tmp_path / 'work'}/stranger  ")
    registry = sourceget.load_registry(config)
    assert [list(c.untracked) for c in registry.collections] == [[], ["stranger"]]


def test_a_move_between_collections_is_offered_and_carries_the_entry(
        tmp_path, capsys, monkeypatch):
    """The origin does not care which Base Dir a checkout sits under. Left
    unpaired, sync would clone the old path back - the duplicate ADR-0004
    exists to prevent - so the move is offered like any other, and a yes
    carries class and URL into the other Collection."""
    config = two_collections(tmp_path, work={})
    write(tmp_path, {"collections": {
        str(tmp_path / "code"): {"tracked_repos": {"x": "git@example.com:x.git"}},
        str(tmp_path / "work"): {},
    }})
    make_repo(tmp_path / "work", "x")
    origin_is(monkeypatch, "git@example.com:x.git")

    code, out, _ = scan_run(capsys, config, "--json")
    payload = json.loads(out)["collections"]
    assert payload[0]["moved"] == [{"from": "x", "to": "x", "class": "tracked",
                                    "to_base_dir": str(tmp_path / "work")}]
    assert payload[1]["moved"] == []

    replies(monkeypatch, "y")
    scan_run(capsys, config)
    registry = sourceget.load_registry(config)
    assert [c.tracked for c in registry.collections] == [
        {}, {"x": "git@example.com:x.git"}]


# --------------------------------------------------------------------------
# ignored dirs
# --------------------------------------------------------------------------


def with_ignored_dirs(tmp_path, ignored_dirs, **classes):
    base = tmp_path / "base"
    base.mkdir(exist_ok=True)
    return write(tmp_path, {"collections": {str(base): {
        "tracked_repos": classes.get("tracked", {}),
        "untracked_repos": classes.get("untracked", {}),
        "ignored_dirs": ignored_dirs,
    }}})


def test_the_walk_does_not_descend_into_an_ignored_dir(tmp_path):
    """A scratch area fills up with checkouts nobody will classify. Ignored
    names them one at a time, so each new one came back as unclassified."""
    make_repo(tmp_path, "scratch/a")
    make_repo(tmp_path, "scratch/deep/b")
    make_repo(tmp_path, "kept")
    assert sourceget.walk_repositories(tmp_path, ["scratch"]) == ["kept"]


def test_an_ignored_dir_that_is_a_repository_is_not_reported_either(tmp_path):
    """It says "do not ask me about anything here", which includes here."""
    make_repo(tmp_path, "mirror")
    assert sourceget.walk_repositories(tmp_path, ["mirror"]) == []


def test_scan_does_not_ask_about_anything_in_an_ignored_dir(
        tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("prompted"))
    config = with_ignored_dirs(tmp_path, ["scratch"])
    make_repo(tmp_path / "base", "scratch/spike")
    code, out, _ = scan_run(capsys, config)
    assert (code, out.strip()) == (0, "nothing to classify")


def test_sync_drift_line_is_quiet_about_an_ignored_dir_too(tmp_path, capsys):
    """sync's drift line shares scan's walk. Silencing scan alone would leave
    sync nagging about the very checkouts the owner asked not to hear about."""
    config = with_ignored_dirs(tmp_path, ["scratch"],
                               tracked={"known": "git@example.com:k.git"})
    make_repo(tmp_path / "base", "known")
    make_repo(tmp_path / "base", "scratch/spike")
    out = sync_run(capsys, config)[1]
    assert not [line for line in out.splitlines() if line.startswith("drift:")]


def test_a_classified_entry_in_an_ignored_dir_still_works(tmp_path, capsys):
    """The owner chose this over refusing such an entry: the point is to stop
    the questions, not to reach into decisions already made. It is still
    found, and not stale - stale asks whether the directory exists, never
    whether the walk reached it."""
    config = with_ignored_dirs(tmp_path, ["vendor"],
                               untracked={"vendor/lib": "git@example.com:l.git"})
    make_repo(tmp_path / "base", "vendor/lib")
    code, out, _ = find(capsys, config, "lib")
    assert (code, out) == (0, [str(tmp_path / "base" / "vendor" / "lib")])
    code, out, _ = scan_run(capsys, config, "--json")
    assert json.loads(out)["collections"][0]["stale"] == []


def test_an_entry_gone_from_an_ignored_dir_is_still_stale(tmp_path, capsys):
    """Not being walked is no excuse in the other direction either: an entry
    whose checkout is really gone is stale wherever it was."""
    config = with_ignored_dirs(tmp_path, ["vendor"],
                               untracked={"vendor/lib": "git@example.com:l.git"})
    _, out, _ = scan_run(capsys, config, "--json")
    assert json.loads(out)["collections"][0]["stale"] == [
        {"name": "vendor/lib", "class": "untracked"}]


def test_an_ignored_dir_missing_from_disk_is_not_an_error(tmp_path, capsys):
    config = with_ignored_dirs(tmp_path, ["gone"])
    assert scan_run(capsys, config, "--json")[0] == 0


def test_ignored_dirs_survive_a_rewrite_in_registry_order(tmp_path):
    path = with_ignored_dirs(tmp_path, ["z", "B", "a"])
    registry = sourceget.load_registry(path)
    assert registry.collections[0].ignored_dirs == ["a", "B", "z"]
    sourceget.write_registry(path, registry)
    assert sourceget.load_registry(path) == registry


@pytest.mark.parametrize("bad", [["x", "x"], ["/abs"], ["../out"], "x"])
def test_a_malformed_ignored_dirs_is_refused(tmp_path, bad):
    refuses(with_ignored_dirs(tmp_path, bad))


# --------------------------------------------------------------------------
# list
# --------------------------------------------------------------------------


def list_run(capsys, config, *argv, command="list"):
    code = sourceget.main([command, *argv, "-c", str(config)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_list_shows_every_findable_entry_and_its_path(tmp_path, capsys):
    """The inventory answers "what do I have and where", so both findable
    classes appear, each with the absolute path find would hand out."""
    config = registry_on_disk(tmp_path, tracked=["a"], untracked=["b"])
    code, out, _ = list_run(capsys, config)
    base = tmp_path / "base"
    assert code == 0
    assert out.splitlines() == [
        str(base),
        f"  tracked    a  {base / 'a'}",
        f"  untracked  b  {base / 'b'}",
    ]


def test_list_never_shows_ignored(tmp_path, capsys):
    """Never appearing in any result is what Ignored means; an inventory is a
    result."""
    config = registry_on_disk(tmp_path, tracked=["a"], ignored=["scratch"])
    assert "scratch" not in list_run(capsys, config)[1]


def test_list_shows_a_missing_entry_and_says_so(tmp_path, capsys):
    """Unlike find, which must never hand out a path to nothing, an inventory
    exists to show the gaps - and a missing entry is not a failure."""
    config = registry_on_disk(tmp_path, tracked=["here", "not-yet"],
                              missing=["not-yet"])
    code, out, _ = list_run(capsys, config)
    base = tmp_path / "base"
    assert code == 0
    assert out.splitlines()[1:] == [
        f"  tracked    here     {base / 'here'}",
        f"  tracked    not-yet  {base / 'not-yet'}  missing",
    ]


def test_ls_is_list(tmp_path, capsys):
    config = registry_on_disk(tmp_path, tracked=["a"], untracked=["b"])
    assert list_run(capsys, config, command="ls") == list_run(capsys, config)


def test_list_runs_no_git(tmp_path, capsys, monkeypatch):
    """Plain list must stay instant; only --heat may pay for git."""
    monkeypatch.setattr(sourceget, "run_git",
                        lambda *a, **k: pytest.fail("ran git"))
    config = registry_on_disk(tmp_path, tracked=["a"], as_repos=True)
    assert list_run(capsys, config)[0] == 0


def test_list_groups_by_collection(tmp_path, capsys):
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"x": ""}},
                             work={"untracked_repos": {"x": ""}})
    out = list_run(capsys, config)[1].splitlines()
    assert out == [
        str(tmp_path / "code"), f"  tracked    x  {tmp_path / 'code' / 'x'}",
        "",
        str(tmp_path / "work"), f"  untracked  x  {tmp_path / 'work' / 'x'}",
    ]


def test_list_json_is_flat_and_says_where_each_name_is_relative_to(
        tmp_path, capsys):
    config = two_collections(tmp_path, code={"tracked_repos": {"x": ""}},
                             work={})
    write(tmp_path, {"collections": {
        str(tmp_path / "code"): {"tracked_repos": {"x": ""}},
        str(tmp_path / "work"): {"untracked_repos": {"gone": ""}},
    }})
    code, out, _ = list_run(capsys, config, "--json")
    assert code == 0
    assert json.loads(out) == {"repos": [
        {"name": "x", "path": str(tmp_path / "code" / "x"),
         "base_dir": str(tmp_path / "code"), "class": "tracked",
         "present": True},
        {"name": "gone", "path": str(tmp_path / "work" / "gone"),
         "base_dir": str(tmp_path / "work"), "class": "untracked",
         "present": False},
    ]}


# --------------------------------------------------------------------------
# heat
# --------------------------------------------------------------------------


def history(monkeypatch, by_name, now=None):
    """Stub git log: each repository's commits, as ages in days.

    A name mapped to None is one git cannot read. Every git call is recorded,
    so a test can check what was asked of it.
    """
    now = now or __import__("time").time()
    calls = []

    def run_git(args, cwd, timeout):
        calls.append(args)
        ages = by_name[Path(args[1]).name]
        if ages is None:
            return 128, "fatal: your current branch 'main' does not have any commits yet\n"
        return 0, "".join(f"{int(now - age * 86400)}\n" for age in ages)
    monkeypatch.setattr(sourceget, "run_git", run_git)
    return calls


def test_heat_counts_rolling_windows_and_weights_recent_work(tmp_path, monkeypatch):
    """Rolling 7 and 30 days, not calendar ones that reset every Monday. The
    index halves a commit's weight every 14 days, so a commit today counts
    twice what one a fortnight old does."""
    history(monkeypatch, {"r": [0.5, 3, 15, 40, 100]})
    now = __import__("time").time()
    heat, why = sourceget.heat_of(make_repo(tmp_path, "r"), now, 5)
    assert why == ""
    assert (heat.commits_7d, heat.commits_30d) == (2, 3)
    expected = sum(0.5 ** (age / 14) for age in [0.5, 3, 15, 40])
    assert heat.heat == round(expected)
    # Oldest week first; the 100-day commit is past the 12-week map.
    assert heat.weekly == [0] * 6 + [1] + [0] * 2 + [1] + [0] + [2]


def test_a_git_warning_beside_the_timestamps_is_not_a_crash(tmp_path, monkeypatch):
    """run_git folds stderr into the output, so a warning can arrive with exit
    0. Parsing it as a timestamp used to take the whole list down."""
    now = __import__("time").time()
    monkeypatch.setattr(sourceget, "run_git", lambda args, cwd, timeout: (
        0, f"warning: refname 'HEAD' is ambiguous.\n{int(now - 86400)}\n"))
    heat, _ = sourceget.heat_of(make_repo(tmp_path, "r"), now, 5)
    assert heat.commits_7d == 1


def test_a_directory_without_git_has_no_heat_of_its_own(tmp_path, monkeypatch):
    """git would walk up to an enclosing repository and report its history as
    this directory's - a confident wrong answer. It is unreadable instead."""
    monkeypatch.setattr(sourceget, "run_git",
                        lambda *a, **k: pytest.fail("ran git"))
    (tmp_path / "plain").mkdir()
    heat, why = sourceget.heat_of(tmp_path / "plain", 0.0, 5)
    assert (heat, why) == (None, "not a git repository")


def test_two_same_named_repositories_both_show_as_running():
    """Two Collections may sync a repository of the same name at once; keyed
    by name alone, the first to finish erased the other from the line."""
    live = sourceget.Live(2, stream=io.StringIO())
    live.start("x", at=0.0, key="/code/x")
    live.start("x", at=0.0, key="/work/x")
    live.finish("x", key="/code/x")
    assert live.snapshot(now=1.0) == [("x", 1.0)]


def test_heat_reads_the_current_branch_only(tmp_path, monkeypatch):
    """--all would count a followed upstream's feature branches, inflating
    exactly the repositories with the most open work, not the most merged."""
    calls = history(monkeypatch, {"r": [1]})
    sourceget.heat_of(make_repo(tmp_path, "r"), __import__("time").time(), 5)
    assert calls[0][-1] == "HEAD" and "--all" not in calls[0]


def heat_row_name(line: str) -> str:
    """The name column of a list --heat row, read from the right: the heatmap
    may hold spaces, the name and path in these tests never do."""
    fields = line.split()
    return fields[-3] if fields[-1] == "missing" else fields[-2]


def test_recent_work_outranks_old_volume(tmp_path, capsys, monkeypatch):
    """The point is "being developed fast right now": a burst three months
    ago must not outrank a steady trickle this week."""
    config = registry_on_disk(tmp_path, tracked=["burst", "steady"],
                              as_repos=True)
    history(monkeypatch, {"burst": [80] * 30, "steady": [1, 2, 3, 4]})
    out = list_run(capsys, config, "--heat")[1].splitlines()
    assert [heat_row_name(line) for line in out[1:]] == ["steady", "burst"]


def test_list_heat_ranks_unreadable_then_missing_last(tmp_path, capsys, monkeypatch):
    """A repository whose history could not be read is not a cold one; showing
    0 would be a confident wrong answer. It says ? and why, on stderr."""
    config = registry_on_disk(tmp_path, tracked=["cold", "empty", "gone", "hot"],
                              missing=["gone"], as_repos=True)
    history(monkeypatch, {"cold": [], "empty": None, "hot": [1]})
    code, out, err = list_run(capsys, config, "--heat")
    lines = out.splitlines()[1:]
    assert code == 0
    assert [(line.split()[0], heat_row_name(line)) for line in lines] == [
        ("1", "hot"), ("0", "cold"), ("?", "empty"), ("-", "gone")]
    assert out.splitlines()[-1].endswith("missing")
    # The frame means "history was read"; ? and - stand alone.
    assert ["│" in line for line in lines] == [True, True, False, False]
    assert "empty" in err and "does not have any commits" in err


def test_list_heat_header_names_the_window_over_its_column(tmp_path, capsys,
                                                          monkeypatch):
    """"12 weeks" said neither which way time runs nor what a character is;
    the header must also sit over the frame, or the column reads as shifted."""
    config = registry_on_disk(tmp_path, tracked=["a"], as_repos=True)
    history(monkeypatch, {"a": [1]})
    header, row = list_run(capsys, config, "--heat")[1].splitlines()
    assert header.index("last 12 weeks") == row.index("│")
    assert header.index("class") == row.index("tracked")


def test_the_heatmap_tells_a_quiet_week_from_a_light_one(monkeypatch):
    """A week with nothing is blank, by the owner's choice, and the frame is
    what keeps quiet weeks at the end of a row countable; any commit at all
    is at least the lowest bar, so "nothing" never reads as "a little"."""
    assert sourceget.heatmap([0, 1, 8], 8) == "│ ▃█│"
    assert sourceget.heatmap([1, 0, 0], 1) == "│█  │"
    assert sourceget.heatmap([0, 0], 0) == "│  │"


def test_the_heatmap_is_logarithmic_so_small_projects_have_a_shape(monkeypatch):
    """One busy upstream sets the peak for every row. Scaled linearly, a
    personal project's 1 and 10 commits a week would both be the lowest bar;
    on a log scale they differ, the peak is still the top, and there is no
    fixed ceiling for an agent-driven repository to pin at."""
    row = sourceget.heatmap([1, 10, 100, 3000], 3000)
    assert row == "│▁▃▅█│"
    assert sourceget.heatmap([5000], 5000) == "│█│"


def test_list_json_carries_heat_only_under_heat(tmp_path, capsys, monkeypatch):
    """Plain --json stays the cheap inventory, by the owner's decision; the
    fields appear only when --heat paid for them, null where unread."""
    config = registry_on_disk(tmp_path, tracked=["a", "gone"], missing=["gone"],
                              as_repos=True)
    plain = json.loads(list_run(capsys, config, "--json")[1])["repos"]
    assert all("heat" not in r for r in plain)
    history(monkeypatch, {"a": [1, 2]})
    rich = json.loads(list_run(capsys, config, "--json", "--heat")[1])["repos"]
    assert [(r["name"], r["commits_7d"], r["heat"]) for r in rich] == [
        ("a", 2, 2), ("gone", None, None)]
    assert len(rich[0]["weekly"]) == 12 and rich[1]["weekly"] is None


def test_list_heat_ranks_across_collections(tmp_path, capsys, monkeypatch):
    """"Which projects are moving" is one question about all of them, so the
    ranking is not split by base dir."""
    config = two_collections(tmp_path,
                             code={"tracked_repos": {"slow": ""}},
                             work={"tracked_repos": {"fast": ""}})
    history(monkeypatch, {"slow": [60], "fast": [1, 1, 1]})
    rows = json.loads(list_run(capsys, config, "--heat", "--json")[1])["repos"]
    assert [r["name"] for r in rows] == ["fast", "slow"]

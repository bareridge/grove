"""The contract's own rule (shapes.py), checked: a pin that cannot fail
guards nothing."""
from __future__ import annotations

from shapes import broken, merge, shape


def test_added_fields_and_rows_are_fine():
    pinned = shape({"rows": [{"a": "x", "n": 1}], "v": 1})
    assert broken(pinned, shape({"rows": [{"a": "y", "n": 2, "new": True}], "v": 1, "extra": {}})) == []
    assert broken(pinned, shape({"rows": [], "v": 1})) == []  # no rows today: nothing to break


def test_removed_or_retyped_fields_break():
    pinned = shape({"rows": [{"a": "x", "n": 1}], "v": 1})
    assert broken(pinned, shape({"rows": [{"a": "x"}], "v": 1})) == ["$.rows[].n: gone"]
    assert broken(pinned, shape({"rows": [{"a": "x", "n": "1"}], "v": 1})) == ["$.rows[].n: string, pinned as number"]
    assert broken(pinned, shape({"rows": [{"a": None, "n": 1}], "v": 1})) == ["$.rows[].a: null, pinned as string"]
    assert broken(pinned, shape({"rows": {"a": "x"}, "v": 1})) == ["$.rows: object, pinned as array"]


def test_merged_documents():
    """A field null in one document and a string in another is pinned as both;
    one missing from some rows is optional, and may stay missing."""
    pinned = merge(shape({"m": None, "rows": [{"a": 1}, {"a": 2, "b": "x"}]}), shape({"m": "sonnet", "rows": []}))
    assert pinned == {"object": {"m": ["null", "string"], "rows": {"array": {"object": {"a": "number", "?b": "string"}}}}}
    assert broken(pinned, shape({"m": "opus", "rows": [{"a": 3}]})) == []
    assert broken(pinned, shape({"m": None, "rows": [{"a": 3, "b": 4}]})) == ["$.rows[].b: number, pinned as string"]


def test_a_pin_compared_with_its_next_version():
    """What CI's gate does: an always-there field made optional, or a type
    added to a field, is a userspace change; a new field is not."""
    old = shape({"a": "x", "b": 1})
    assert broken(old, merge(shape({"a": "x", "b": 1}), shape({"a": "y", "b": 2, "c": []}))) == []
    assert broken(old, merge(shape({"a": "x", "b": 1}), shape({"b": 1}))) == ["$.a: sometimes missing, pinned as always there"]
    assert broken(old, merge(shape({"a": "x", "b": 1}), shape({"a": None, "b": 1}))) == ["$.a: null, pinned as string"]


def test_a_new_enum_value_or_list_entry_is_additive():
    """Values are not pinned, only fields and types: a new agent kind (codex)
    passes; a new entry missing an old field does not."""
    pinned = shape({"kinds": [{"kind": "claude", "installed": True}, {"kind": "agy", "installed": False}]})
    assert broken(pinned, shape({"kinds": [{"kind": "claude", "installed": True}, {"kind": "codex", "installed": True}]})) == []
    assert broken(pinned, shape({"kinds": [{"kind": "claude", "installed": True}, {"kind": "codex"}]})) == \
        ["$.kinds[].installed: sometimes missing, pinned as always there"]


def test_a_new_table_column_is_additive():
    """Text tables are read by column name (userspace.table): a column added
    anywhere keeps every pinned cell; a column gone is None, so it fails."""
    from userspace import cells, table
    want = {"REPO": "demo", "TICKET / PR": "In Progress", "SUMMARY": "Login page"}
    today = "REPO  WORKTREE  TICKET / PR  SUMMARY\ndemo  PROJ-1    In Progress  Login page\n"
    added = "REPO  MACHINE  WORKTREE  TICKET / PR  NEW  SUMMARY\ndemo  pi       PROJ-1    In Progress  x    Login page\n"
    gone = "REPO  WORKTREE  SUMMARY\ndemo  PROJ-1    Login page\n"
    assert cells(table(today)[0], want) == want
    assert cells(table(added)[0], want) == want
    assert cells(table(gone)[0], want) != want

from wukala.parse import extract_files, strip_verdict, verdict_passed


def test_extracts_path_blocks():
    text = "intro\n```path:src/main.py\nprint('hi')\n```\noutro\n```path:README.md\n# hi\n```\n"
    files = extract_files(text)
    assert files == [("src/main.py", "print('hi')\n"), ("README.md", "# hi\n")]


def test_accepts_path_equals_and_first_line_marker():
    text = "```path=app.py\nx = 1\n```\n```python\n# path: lib.py\ny = 2\n```\n"
    files = extract_files(text)
    assert ("app.py", "x = 1\n") in files
    assert ("lib.py", "y = 2\n") in files


def test_rejects_unsafe_paths():
    text = "```path:../evil.py\nbad\n```\n```path:/abs/evil.py\nbad\n```\n"
    files = extract_files(text)
    for path, _ in files:
        assert ".." not in path
        assert not path.startswith("/")


def test_no_blocks_returns_empty():
    assert extract_files("just prose") == []


def test_verdict_parsing():
    assert strip_verdict("blah\nVerdict: PASS") == "PASS"
    assert verdict_passed("APPROVED", "approved")
    assert not verdict_passed("CHANGES REQUESTED: fix bug", "APPROVED")
    assert strip_verdict("no verdict here") == ""


def test_annotations_are_introspectable():
    # M141: Optional was used in a signature without being imported;
    # deferred annotations hid it until anything called get_type_hints.
    import typing

    from wukala import parse

    hints = typing.get_type_hints(parse.parse_guided_critique)
    assert "return" in hints

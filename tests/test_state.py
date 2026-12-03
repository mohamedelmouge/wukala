"""RunState durability: saves must never leave a truncated state.json."""

from pathlib import Path

import pytest

from wukala.state import RunState


def test_save_crash_before_rename_keeps_old_state(tmp_path, monkeypatch):
    # M140: a crash mid-save must leave the previous complete state.json
    # untouched - readers (resume, web list, cleanup) crash on a truncated one.
    state = RunState.new("القديمة", runs_root=tmp_path)
    state.save()
    before = (state.dir / "state.json").read_text(encoding="utf-8")

    state.idea = "الجديدة"

    def boom(self, *a, **k):
        raise OSError("simulated crash before rename")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError):
        state.save()
    assert (state.dir / "state.json").read_text(encoding="utf-8") == before


def test_save_leaves_no_tmp_file(tmp_path):
    state = RunState.new("تجربة", runs_root=tmp_path)
    state.save()
    assert not (state.dir / "state.json.tmp").exists()
    assert RunState.load(state.dir).idea == "تجربة"


def test_ops_sidecar_write_is_atomic(tmp_path, monkeypatch):
    # M142: queue/pins/archives/etc. use write+rename like state.json.
    from wukala.ops import _atomic_write

    f = tmp_path / "wukala.pins.json"
    f.write_text("[\"a\"]", encoding="utf-8")

    def boom(self, *a, **k):
        raise OSError("crash before rename")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError):
        _atomic_write(f, "[\"a\", \"b\"")
    assert f.read_text(encoding="utf-8") == "[\"a\"]"
    monkeypatch.undo()
    _atomic_write(f, "[\"a\", \"b\"]")
    assert f.read_text(encoding="utf-8") == "[\"a\", \"b\"]"
    assert not (tmp_path / "wukala.pins.json.tmp").exists()

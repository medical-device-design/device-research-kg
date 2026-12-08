import pytest

from common import fuseki


def test_check_name():
    assert fuseki.check_name("open_payments") == "open_payments"
    for bad in ("Open", "a", "x-y", "../etc", ""):
        with pytest.raises(ValueError):
            fuseki.check_name(bad)


def test_swap_and_prune(tmp_path):
    db = tmp_path / "databases"
    db.mkdir()
    old, mid, new = (db / f"hub.2026120{i}T000000Z" for i in (1, 2, 3))
    for d in (old, mid, new):
        d.mkdir()
    link = db / "hub"
    assert fuseki.swap_symlink(link, mid) is None
    assert link.resolve() == mid.resolve()
    prev = fuseki.swap_symlink(link, new)
    assert prev == mid.resolve() and link.resolve() == new.resolve()
    removed = fuseki.prune_old(db, "hub", {new, prev})
    assert removed == [old] and not old.exists() and mid.exists() and link.is_symlink()


def test_lock_is_exclusive(tmp_path):
    with fuseki.load_lock(tmp_path), pytest.raises(TimeoutError):
        with fuseki.load_lock(tmp_path, timeout=0):
            pass


def test_dry_run(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "a-00001.nt").write_text("")
    r = fuseki.load("hub", tmp_path / "out", "20261208T000000Z", fuseki_root=tmp_path / "f", dry_run=True)
    assert r["files"] == 1 and r["loc"].endswith("databases/hub.20261208T000000Z")
    assert "-Xmx" in fuseki.JVM_ARGS
    with pytest.raises(FileNotFoundError):
        fuseki.nt_files(tmp_path / "f")

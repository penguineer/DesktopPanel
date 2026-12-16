"""Generic file observer failure, recovery, deletion and atomic moves."""

from watchdog.events import FileDeletedEvent, FileMovedEvent

from reloadable_file import FileObserver


def test_failure_clears_on_repaired_file(tmp_path):
    path = tmp_path / "source.txt"
    path.write_text("bad")
    updates, states = [], []

    def loader(stream):
        content = stream.read()
        if content == "bad":
            raise ValueError("bad input")
        return content

    observer = FileObserver(str(path), loader, updates.append, states.append)
    assert not observer.reload()
    assert updates == []
    assert isinstance(states[-1], ValueError)
    path.write_text("good")
    assert observer.reload()
    assert updates == ["good"]
    assert states[-1] is None


def test_deletion_is_reported_as_error(tmp_path):
    path = tmp_path / "source.txt"
    path.write_text("yes")
    updates, states = [], []
    observer = FileObserver(str(path), lambda f: f.read(), updates.append, states.append)
    observer.reload()
    path.unlink()
    observer.on_deleted(FileDeletedEvent(str(path)))
    assert isinstance(states[-1], FileNotFoundError)


def test_atomic_replacement_is_loaded(tmp_path):
    path = tmp_path / "source.txt"
    other = tmp_path / "source.tmp"
    path.write_text("old")
    other.write_text("new")
    updates = []
    observer = FileObserver(str(path), lambda f: f.read(), updates.append)
    other.replace(path)
    observer.on_moved(FileMovedEvent(str(other), str(path)))
    assert updates == ["new"]

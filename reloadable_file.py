"""Poll a file's parent directory and publish parsed contents or read errors.

Watching the directory, rather than the file inode, detects atomic replacements
on NFS as well as ordinary modifications and deletion.
"""

import os

from kivy import Logger
from watchdog.events import FileSystemEventHandler
from watchdog.observers.polling import PollingObserver


class FileObserver(FileSystemEventHandler):
    def __init__(self, path, loader, update_callback, failed_callback=None):
        if not path:
            raise ValueError("File path must be provided")
        if not callable(loader) or not callable(update_callback):
            raise ValueError("A loader and update callback must be provided")

        self._file_path = os.path.abspath(path)
        self._watch_path = os.path.dirname(self._file_path)
        self._loader = loader
        self._update_callback = update_callback
        self._failed_callback = failed_callback
        self._observer = None

    def setup(self):
        if self._observer is not None:
            return

        observer = PollingObserver()
        observer.schedule(self, self._watch_path, recursive=False)
        observer.start()
        self._observer = observer

    def teardown(self):
        observer = self._observer
        self._observer = None
        if observer is not None and observer.is_alive():
            observer.stop()
            observer.join()

    def reload(self):
        try:
            with open(self._file_path, "r", encoding="utf-8") as stream:
                contents = self._loader(stream)
            self._update_callback(contents)
        except Exception as exc:
            Logger.warning("FileObserver: Unable to load %s: %s", self._file_path, exc)
            if self._failed_callback is not None:
                self._failed_callback(exc)
            return False

        if self._failed_callback is not None:
            self._failed_callback(None)
        return True

    def _reload_if_target(self, path):
        if os.path.abspath(path) == self._file_path:
            self.reload()

    def on_modified(self, event):
        self._reload_if_target(event.src_path)

    def on_created(self, event):
        self._reload_if_target(event.src_path)

    def on_moved(self, event):
        self._reload_if_target(event.dest_path)

    def on_deleted(self, event):
        self._reload_if_target(event.src_path)

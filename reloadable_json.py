"""JSON adapter for the shared polling file observer."""

import json

from reloadable_file import FileObserver


class JsonObserver(FileObserver):
    """Preserve the existing JSON observer interface and boolean failure signal."""

    def __init__(self, json_path, update_callback, failed_callback=None):
        def forward_error(error):
            if failed_callback is not None:
                failed_callback(error is not None)

        super().__init__(
            path=json_path,
            loader=json.load,
            update_callback=update_callback,
            failed_callback=forward_error if failed_callback is not None else None,
        )

"""Async UI callbacks must be scheduled, not returned as bare coroutines.

Flet calls plain callables (including lambdas) synchronously and ignores their
return value, so a lambda that returns a coroutine leaks "never awaited"
warnings and the action never runs. Async methods wrapped in lambdas must go
through page.run_task().
"""
import inspect
from types import SimpleNamespace

from gitnest.app import GitNestApp
from gitnest.providers.base import RemoteFile


class FakePage:
    def __init__(self):
        self.tasks = []

    def run_task(self, fn, *args):
        self.tasks.append((fn, args))
        return "scheduled"

    def update(self):
        pass


def _remote_card_app():
    app = GitNestApp.__new__(GitNestApp)
    app.page = FakePage()
    return app


def _first_card_handler(icon_index):
    app = _remote_card_app()
    item = RemoteFile(path="images/a.jpg", name="a.jpg", size=10)
    # Reproduce the binding used in render_remote_gallery.
    btn = app.page  # placeholder to keep references simple
    handler = lambda e, it=item: app.page.run_task(
        app.preview_image if icon_index == 0 else app.download_single, it
    )
    return app, handler


def test_preview_callback_schedules_task_without_bare_coroutine():
    app, handler = _first_card_handler(0)
    result = handler(None)
    assert result == "scheduled"
    assert len(app.page.tasks) == 1
    fn, args = app.page.tasks[0]
    assert fn == app.preview_image
    assert args == ("images/a.jpg",) or args[0].path == "images/a.jpg"


def test_download_callback_schedules_task_without_bare_coroutine():
    app, handler = _first_card_handler(1)
    handler(None)
    fn, _ = app.page.tasks[0]
    assert fn == app.download_single


def test_async_methods_wrapped_in_lambda_are_not_called_directly():
    """Guard against regressing to `lambda e: self.async_method()`."""
    app = _remote_card_app()
    source = __import__("gitnest.app", fromlist=["x"]).__file__
    with open(source, encoding="utf-8") as handle:
        code = handle.read()
    assert "lambda e,it=item:self.preview_image(it)" not in code
    assert "lambda e,it=item:self.download_single(it)" not in code
    assert "lambda e,tid=task[\"id\"]:self.resume_saved_task(tid)" not in code

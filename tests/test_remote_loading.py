import asyncio
from types import SimpleNamespace

import gitnest.app as app_module
from gitnest.app import GitNestApp
from gitnest.providers.base import RemoteFile


def _app():
    app = GitNestApp.__new__(GitNestApp)
    updates = []
    app.page = SimpleNamespace(update=lambda: updates.append(1))
    app.status = SimpleNamespace(value="")
    app.remote_loading = SimpleNamespace(visible=False)
    app.remote_loading_text = SimpleNamespace(value="")
    app.remote_load_button = SimpleNamespace(disabled=False)
    app.remote_gallery_host = SimpleNamespace(visible=False, content=None)
    app.remote_empty = SimpleNamespace(value="")
    app.remote_gallery_loaded = False
    app.remote_cache = {}
    app.remote_card_images = {}
    app.remote_card_states = {}
    app.remote_page_size = 2
    app.remote_shown = 0
    app.remote_load_more = SimpleNamespace(visible=False, text="")
    app.gallery = SimpleNamespace(controls=[])
    app.remote_items = []
    app.remote_search = SimpleNamespace(value="")
    app.remote_type = SimpleNamespace(value="all")
    app.remote_sort = SimpleNamespace(value="name_asc")
    app.remote_count = SimpleNamespace(value="")
    app.updates = updates
    return app


def test_loading_shown_then_hidden_on_success(monkeypatch):
    app = _app()
    items = [
        RemoteFile(path=f"images/{index}.jpg", name=f"{index}.jpg", size=10)
        for index in range(3)
    ]

    async def fake_run_background(fn, *args, **kwargs):
        if fn is app_module.remote_images:
            return items
        if fn is app_module.cache_remote_thumbnails:
            for item in items:
                kwargs["progress_callback"](item.path, {"thumbnail": f"{item.path}.jpg"})
            # Let queued call_soon_threadsafe callbacks run before returning,
            # matching how to_thread callbacks are processed in the real app.
            await asyncio.sleep(0)
            return {item.path: {"thumbnail": f"{item.path}.jpg"} for item in items}
        raise AssertionError("unexpected background call")

    monkeypatch.setattr(app, "run_background", fake_run_background)
    monkeypatch.setattr(app, "current_repo", lambda: {"id": 1})
    monkeypatch.setattr(app, "token_for", lambda repo: "token")

    asyncio.run(app.load_remote(None))

    assert app.remote_loading.visible is False
    assert app.remote_load_button.disabled is False
    assert "读取" in app.remote_loading_text.value or "缩略图" in app.remote_loading_text.value
    assert len(app.gallery.controls) == 2  # first page only
    assert "完成" in app.status.value


def test_loading_hidden_when_listing_fails(monkeypatch):
    app = _app()

    async def fake_run_background(fn, *args, **kwargs):
        return None  # listing failed

    monkeypatch.setattr(app, "run_background", fake_run_background)
    monkeypatch.setattr(app, "current_repo", lambda: {"id": 1})
    monkeypatch.setattr(app, "token_for", lambda repo: "token")

    asyncio.run(app.load_remote(None))

    assert app.remote_loading.visible is False
    assert app.remote_load_button.disabled is False


def test_loading_hidden_on_exception(monkeypatch):
    app = _app()

    def fail_repo():
        raise ValueError("no repository")

    monkeypatch.setattr(app, "current_repo", fail_repo)

    asyncio.run(app.load_remote(None))

    assert app.remote_loading.visible is False
    assert app.remote_load_button.disabled is False
    assert "读取失败" in app.status.value

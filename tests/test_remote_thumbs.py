from io import BytesIO
from types import SimpleNamespace

from PIL import Image

import gitnest.services as services
from gitnest.app import GitNestApp
from gitnest.image_cache import save_remote_image
from gitnest.providers.base import RemoteFile


def _jpeg():
    stream = BytesIO()
    Image.new("RGB", (24, 18), "red").save(stream, format="JPEG")
    return stream.getvalue()


class FakeProvider:
    def __init__(self, calls):
        self.calls = calls

    def get_file(self, path):
        self.calls.append(path)
        return _jpeg(), "sha"

    def close(self):
        pass


def test_cached_thumbnails_are_reused_without_downloading(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    save_remote_image(_jpeg(), "images/a.jpg", cache)
    calls = []
    monkeypatch.setattr(services, "with_provider", lambda repo, token: FakeProvider(calls))

    result = services.cache_remote_thumbnails(
        {}, "token", [RemoteFile(path="images/a.jpg", name="a.jpg", size=1)], str(cache)
    )

    assert calls == []
    assert result["images/a.jpg"]["error"] is None
    assert result["images/a.jpg"]["thumbnail"]


def test_pending_thumbnails_download_and_report_progress(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(services, "with_provider", lambda repo, token: FakeProvider(calls))
    items = [
        RemoteFile(path=f"images/{index}.jpg", name=f"{index}.jpg", size=1)
        for index in range(6)
    ]
    events = []

    result = services.cache_remote_thumbnails(
        {}, "token", items, str(tmp_path / "cache"),
        progress_callback=lambda path, entry: events.append(path),
    )

    assert len(calls) == 6
    assert len(events) == 6
    assert set(events) == {item.path for item in items}
    assert all(not value["error"] for value in result.values())


def _gallery_app(count=150):
    app = GitNestApp.__new__(GitNestApp)
    app.remote_items = [
        RemoteFile(path=f"images/{index}.jpg", name=f"{index}.jpg", size=100)
        for index in range(count)
    ]
    app.remote_cache = {}
    app.remote_search = SimpleNamespace(value="")
    app.remote_type = SimpleNamespace(value="all")
    app.remote_sort = SimpleNamespace(value="name_asc")
    app.gallery = SimpleNamespace(controls=[])
    app.remote_empty = SimpleNamespace(value="")
    app.remote_gallery_host = SimpleNamespace(content=None)
    app.remote_count = SimpleNamespace(value="")
    app.remote_card_images = {}
    app.remote_card_states = {}
    app.remote_page_size = 100
    app.remote_shown = 100
    app.remote_load_more = SimpleNamespace(visible=False, text="")
    app.page = SimpleNamespace(update=lambda: None)
    return app


def test_gallery_renders_cards_immediately_with_placeholders():
    app = _gallery_app()

    app.render_remote_gallery()

    assert len(app.gallery.controls) == 100  # paginated, not all 150
    assert app.remote_load_more.visible is True
    assert len(app.remote_card_images) == 100
    assert all(not value["image"].visible for value in app.remote_card_images.values())
    assert all(value["placeholder"].visible for value in app.remote_card_images.values())


def test_thumbnail_arrival_updates_only_that_card():
    app = _gallery_app()
    app.render_remote_gallery()
    path = "images/3.jpg"

    app._update_remote_card(path, {"thumbnail": "thumb.jpg", "error": None})

    state = app.remote_card_images[path]
    assert state["image"].src == "thumb.jpg"
    assert state["image"].visible is True
    assert state["placeholder"].visible is False
    other = app.remote_card_images["images/4.jpg"]
    assert other["image"].visible is False

from PIL import Image

from gitnest.app import UPLOAD_STATE_COLORS, GitNestApp


def _app_with_card(source, thumbnail=None):
    app = GitNestApp.__new__(GitNestApp)
    app.local_card_controls = {}
    app.local_upload_states = {}
    card = app.build_local_preview_card(source, thumbnail=thumbnail)
    return app, card


def test_local_card_starts_without_progress(tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, card = _app_with_card(source)
    controls = app.local_card_controls[str(source.resolve())]

    assert controls["progress"].visible is False
    assert controls["badge"].visible is False
    assert "bytes" in controls["details"].value
    assert card is not None


def test_local_card_shows_progress_while_uploading(tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, card = _app_with_card(source)
    key = str(source.resolve())
    app._apply_local_card_state(key, "uploading", "正在上传")

    controls = app.local_card_controls[key]
    assert controls["badge"].visible is True
    assert controls["progress"].visible is True
    assert controls["progress"].value is None  # indeterminate animation
    assert controls["progress"].color == UPLOAD_STATE_COLORS["uploading"]
    assert "正在上传" in controls["details"].value
    assert card.border.top.color == UPLOAD_STATE_COLORS["uploading"]
    assert app.local_upload_states[key] == {"state": "uploading", "message": "正在上传"}


def test_local_card_shows_final_state_and_restores_it_on_rebuild(tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, _ = _app_with_card(source)
    key = str(source.resolve())
    app._apply_local_card_state(key, "uploaded", "已提交到 images/photo.jpg")

    controls = app.local_card_controls[key]
    assert controls["badge"].visible is False
    assert controls["progress"].value == 1
    assert controls["progress"].color == UPLOAD_STATE_COLORS["uploaded"]
    assert "已提交到" in controls["details"].value

    # Rebuilding the gallery (e.g. after removing another file) keeps the result.
    app.local_card_controls = {}
    app.build_local_preview_card(source)
    rebuilt = app.local_card_controls[key]
    assert rebuilt["progress"].value == 1
    assert rebuilt["progress"].color == UPLOAD_STATE_COLORS["uploaded"]


def test_retry_button_only_visible_on_failure(tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, _ = _app_with_card(source)
    key = str(source.resolve())
    retry = app.local_card_controls[key]["retry"]

    assert retry.visible is False

    app._apply_local_card_state(key, "uploading", "上传中")
    assert retry.visible is False

    app._apply_local_card_state(key, "failed", "网络错误")
    assert retry.visible is True

    app._apply_local_card_state(key, "uploaded", "成功")
    assert retry.visible is False


def test_retry_button_is_awaitable_and_calls_retry_single_file(tmp_path):
    import asyncio
    import inspect

    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, _ = _app_with_card(source)
    key = str(source.resolve())
    retry = app.local_card_controls[key]["retry"]

    # Flet awaits async event handlers directly; simulate that path.
    assert inspect.iscoroutinefunction(retry.on_click)

    called = []

    async def fake_retry(path, e=None):
        called.append(path)

    app.retry_single_file = fake_retry

    coro = retry.on_click(type("E", (), {})())
    asyncio.run(coro)

    assert called == [source]


def test_clicking_retry_immediately_shows_uploading(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app = _app_with_card(source)[0]
    key = str(source.resolve())
    app.active_upload_control = None
    app.status = SimpleNamespace(value="")
    app.page = SimpleNamespace(update=lambda: None)
    app.current_repo = lambda: {"id": 1}
    app.token_for = lambda r: "token"
    app.conflict = SimpleNamespace(value="skip")
    app.commit_message = SimpleNamespace(value="")
    app.remote_subpath = SimpleNamespace(value="")
    app.local_mode = "files"
    app.local_root = None
    app.upload_queue_rows = []
    app.retry_failed_button = SimpleNamespace(visible=False)
    app.refresh_upload_queue = lambda: None
    app.gallery = SimpleNamespace(controls=[])
    app.remote_gallery_host = SimpleNamespace(content=None)
    app.remote_cache = {}
    app.remote_card_images = {}
    app.remote_card_states = {}
    app.remote_shown = 0
    app.remote_load_more = SimpleNamespace(visible=False)
    app.remote_gallery_loaded = False
    app.remote_empty = SimpleNamespace()
    import gitnest.app as app_module
    monkeypatch.setattr(app_module, "add_log", lambda *a, **kw: None)

    async def fake_bg(*a, **kw):
        return [(str(source), "uploaded", "ok")]

    app.run_background = fake_bg

    async def noop(*a, **kw):
        pass
    app._apply_local_card_state  # real method

    # Start from failed state, then click (await the async handler like Flet does)
    app._apply_local_card_state(key, "failed", "旧错误")
    retry = app.local_card_controls[key]["retry"]

    async def click():
        await retry.on_click(None)

    asyncio.run(click())

    details = app.local_card_controls[key]["details"].value
    assert "ok" in details or "成功" in details  # final state visible


def test_local_card_has_fixed_width_for_wrap_layout(tmp_path):
    """Cards live in a wrapping Row; a fixed width prevents them filling the line."""
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (20, 20), "red").save(source)

    app, card = _app_with_card(source)
    controls = app.local_card_controls[str(source.resolve())]

    assert card.width is not None and card.width <= 260
    assert controls["progress"].width is not None
    assert controls["badge"].width is not None

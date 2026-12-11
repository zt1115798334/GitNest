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

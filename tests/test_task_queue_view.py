from types import SimpleNamespace

import gitnest.app as app_module
from gitnest.app import GitNestApp


def _app():
    app = GitNestApp.__new__(GitNestApp)
    app.active_upload_control = None
    app.upload_queue_rows = []
    app.selected_saved_task_id = None
    app.queue_expanded = False
    app.upload_progress = SimpleNamespace(visible=True, value=0.5)
    app.retry_failed_button = SimpleNamespace(visible=True)
    app.pause_upload_button = SimpleNamespace(disabled=False)
    app.resume_upload_button = SimpleNamespace(disabled=False)
    app.cancel_upload_button = SimpleNamespace(disabled=False)
    app.status = SimpleNamespace(value="")
    app.page = SimpleNamespace(update=lambda: None)
    app.refresh_upload_queue = lambda: None
    app.refresh_saved_tasks = lambda: None
    return app


def test_clicking_saved_task_loads_its_files_into_queue(tmp_path, monkeypatch):
    first = tmp_path / "a.jpg"
    second = tmp_path / "b.jpg"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    payload = {
        "paths": [str(first), str(second)],
        "completed": {
            str(first.resolve()): {"state": "uploaded", "message": "已提交到 images/a.jpg"}
        },
    }
    monkeypatch.setattr(
        app_module, "get_upload_task",
        lambda task_id: {"id": task_id, "status": "completed", "payload": payload},
    )
    app = _app()

    app.show_saved_task_in_queue(7)

    assert app.selected_saved_task_id == 7
    assert app.queue_expanded is True
    assert app.upload_progress.visible is False
    assert app.upload_progress.value == 0
    assert app.upload_queue_rows == [
        {"path": str(first), "state": "uploaded", "message": "已提交到 images/a.jpg"},
        {"path": str(second), "state": "queued", "message": "等待上传"},
    ]
    assert "任务 #7" in app.status.value


def test_history_view_is_blocked_while_an_upload_is_running(monkeypatch):
    monkeypatch.setattr(
        app_module, "get_upload_task",
        lambda task_id: {"id": task_id, "status": "completed", "payload": {"paths": ["x"]}},
    )
    app = _app()
    app.active_upload_control = object()

    app.show_saved_task_in_queue(3)

    assert app.upload_queue_rows == []
    assert app.selected_saved_task_id is None
    assert "正在进行" in app.status.value

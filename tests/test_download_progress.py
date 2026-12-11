"""Download progress: service-level callbacks and UI-level indicators."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import gitnest.services as services
from gitnest.app import GitNestApp
from gitnest.providers.base import RemoteFile


def test_download_all_reports_progress_per_file(tmp_path, monkeypatch):
    items = [
        RemoteFile(path=f"images/{i}.jpg", name=f"{i}.jpg", size=10)
        for i in range(4)
    ]
    calls = []

    def fake_download_one(repository, token, remote_path, target_root, conflict):
        return Path(target_root) / Path(remote_path).name

    monkeypatch.setattr(services, "download_one", fake_download_one)
    events = []
    results = services.download_all(
        {}, "token", str(tmp_path), items,
        progress_callback=lambda *args: events.append(args),
        max_workers=2,
    )

    assert len(results) == 4
    assert all(state == "downloaded" for _, state, _ in results)
    assert len(events) == 4
    # Every event carries (path, state, message, done, total)
    assert all(e[1] == "downloaded" and e[4] == 4 for e in events)
    assert sorted(e[3] for e in events) == [1, 2, 3, 4]


def test_download_all_progress_callback_errors_do_not_break_download(tmp_path, monkeypatch):
    items = [RemoteFile(path="images/a.jpg", name="a.jpg", size=10)]

    def fake_download_one(*args):
        return Path(str(tmp_path)) / "a.jpg"

    monkeypatch.setattr(services, "download_one", fake_download_one)

    def bad_callback(*args):
        raise RuntimeError("ui failure")

    results = services.download_all({}, "token", str(tmp_path), items, progress_callback=bad_callback)
    assert results[0][1] == "downloaded"


def _app():
    app = GitNestApp.__new__(GitNestApp)
    app.download_text = SimpleNamespace(value="")
    app.download_bar = SimpleNamespace(value=0)
    app.download_progress = SimpleNamespace(visible=False)
    app.page = SimpleNamespace(update=lambda: None)
    app.remote_card_states = {}
    return app


def test_show_download_progress_sets_text_and_bar():
    app = _app()
    app._show_download_progress("正在下载 a.jpg", 0.5)
    assert app.download_text.value == "正在下载 a.jpg"
    assert app.download_bar.value == 0.5
    assert app.download_progress.visible is True


def test_remote_card_download_state_updates_badge():
    app = _app()
    badge = SimpleNamespace(value="", color="", visible=False)
    app.remote_card_states["images/a.jpg"] = {"badge": badge}

    app._set_remote_download_state("images/a.jpg", "downloading")
    assert badge.value == "下载中……"
    assert badge.visible is True

    app._set_remote_download_state("images/a.jpg", "downloaded")
    assert badge.value == "已下载"

    app._set_remote_download_state("images/a.jpg", "failed")
    assert badge.value == "下载失败"
    assert app.remote_card_states["images/a.jpg"]["state"] == "failed"

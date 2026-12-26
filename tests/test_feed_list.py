"""The live feed never shows its oldest lines while following the newest."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtQuick import QQuickView
from PySide6.QtWidgets import QApplication

COMPONENTS = Path(__file__).resolve().parent.parent / "gui" / "components"
HARNESS = """
import QtQuick
import "%s"
FeedList {
    width: 200; height: 100
    delegate: Text { required property var model; height: 20; text: model.text }
}
"""


def _entries(first: int, last: int) -> list[dict]:
    return [{"time": "t", "glyph": "g", "kind": "roll", "text": f"line {i}"} for i in range(first, last)]


@pytest.fixture
def feed(tmp_path):
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "Harness.qml"
    source.write_text(HARNESS % QUrl.fromLocalFile(str(COMPONENTS)).toString())
    view = QQuickView()
    view.setSource(QUrl.fromLocalFile(str(source)))
    assert view.status() == QQuickView.Status.Ready, view.errors()
    view.show()
    root = view.rootObject()
    root.setProperty("entries", _entries(0, 400))
    app.processEvents()
    yield app, root
    view.close()


def _from_bottom(root) -> float:
    end = root.property("originY") + root.property("contentHeight")
    return end - root.property("contentY") - root.property("height")


def test_following_never_leaves_the_bottom(feed):
    app, root = feed
    assert abs(_from_bottom(root)) < 1
    # The log is full: every new line also drops the oldest.
    worst = []
    root.contentYChanged.connect(lambda: worst.append(_from_bottom(root)))
    for i in range(1, 30):
        root.setProperty("entries", _entries(i, 400 + i))
        assert abs(_from_bottom(root)) < 1  # already there, before any frame is drawn
        app.processEvents()
        assert abs(_from_bottom(root)) < 1
    assert root.property("count") == 400
    assert max(worst, default=0) < 200  # never near the top (8,000 px up)


def test_a_reader_who_scrolled_up_is_left_where_they_were(feed):
    app, root = feed
    root.setProperty("stickToBottom", False)
    root.setProperty("contentY", root.property("originY") + 4000)
    app.processEvents()
    before = root.property("contentY")
    root.setProperty("entries", _entries(0, 405))
    app.processEvents()
    assert root.property("contentY") == before


def test_another_filter_replaces_the_rows(feed):
    app, root = feed
    root.setProperty("entries", _entries(1000, 1010))
    app.processEvents()
    assert root.property("count") == 10
    root.setProperty("entries", [])
    app.processEvents()
    assert root.property("count") == 0

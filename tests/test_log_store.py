"""Tests for the debounced JSON log writer."""

from __future__ import annotations

import json

from mudae.log_store import DebouncedJsonLog


def test_mark_dirty_batches_writes_until_flush(tmp_path):
    path = tmp_path / "log.json"
    events: list[dict] = []
    writer = DebouncedJsonLog(lambda: path, lambda: events, delay_sec=60.0)

    events.append({"amount": 1})
    writer.mark_dirty()
    events.append({"amount": 2})
    writer.mark_dirty()

    # Debounced: nothing on disk yet.
    assert not path.exists()

    writer.flush()
    assert json.loads(path.read_text()) == [{"amount": 1}, {"amount": 2}]

    # Flush without new changes is a no-op (file untouched, no error).
    path.unlink()
    writer.flush()
    assert not path.exists()


def test_timer_writes_after_delay(tmp_path):
    import time

    path = tmp_path / "log.json"
    events = [{"amount": 5}]
    writer = DebouncedJsonLog(lambda: path, lambda: events, delay_sec=0.05)

    writer.mark_dirty()
    deadline = time.monotonic() + 2.0
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert json.loads(path.read_text()) == [{"amount": 5}]


def test_cancel_pending_drops_scheduled_write(tmp_path):
    path = tmp_path / "log.json"
    events = [{"amount": 1}]
    writer = DebouncedJsonLog(lambda: path, lambda: events, delay_sec=60.0)

    writer.mark_dirty()
    writer.cancel_pending()
    writer.flush()

    assert not path.exists()


def test_kakera_log_flush_writes_pending_events(tmp_path):
    import mudae.kakera_log as kakera_log
    from mudae import event_log

    event_log.append("kakera", {"amount": 7})
    kakera_log._bind_events()
    kakera_log.flush_disk_log()

    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert json.loads(lines[0])["amount"] == 7
    assert json.loads(lines[0])["kind"] == "kakera"


def test_jsonl_log_appends_instead_of_rewriting(tmp_path):
    from mudae.log_store import DebouncedJsonlLog

    path = tmp_path / "events.jsonl"
    events = [{"kind": "kakera", "amount": 1}]
    writer = DebouncedJsonlLog(lambda: path, lambda: events, delay_sec=60.0)
    writer.mark_dirty(rewrite=True)
    writer.flush()
    first_inode = path.stat().st_ino

    events.append({"kind": "sphere", "amount": 2})
    writer.mark_dirty()
    writer.flush()

    assert path.stat().st_ino == first_inode
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["amount"] for line in lines] == [1, 2]


def test_jsonl_log_rewrite_replaces_file(tmp_path):
    from mudae.log_store import DebouncedJsonlLog

    path = tmp_path / "events.jsonl"
    events = [{"kind": "kakera", "amount": 1}, {"kind": "kakera", "amount": 2}]
    writer = DebouncedJsonlLog(lambda: path, lambda: events, delay_sec=60.0)
    writer.mark_dirty(rewrite=True)
    writer.flush()

    events[:] = [{"kind": "kakera", "amount": 9}]
    writer.mark_dirty(rewrite=True)
    writer.flush()

    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["amount"] for line in lines] == [9]


def _jsonl(path, rows):
    from mudae.log_store import DebouncedJsonlLog

    log = DebouncedJsonlLog(lambda: path, lambda: rows, delay_sec=999)
    log.mark_dirty()
    log.flush()
    return log


def _on_disk(path):
    import json

    return [json.loads(line) for line in path.read_text().splitlines()]


def test_a_failed_rewrite_is_still_a_rewrite_next_time(tmp_path, monkeypatch):
    path, rows = tmp_path / "e.jsonl", [{"n": 0}, {"n": 1}]
    log = _jsonl(path, rows)
    rows[0] = {"n": "replaced"}

    def disk_full(*_a):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr("mudae.log_store._write_jsonl", disk_full)
        log.mark_dirty(rewrite=True)
        log.flush()
    assert log.is_dirty()
    log.flush()
    assert _on_disk(path) == rows and not log.is_dirty()


def test_overlapping_flushes_write_each_row_once(tmp_path, monkeypatch):
    import threading

    from mudae import log_store

    path, rows = tmp_path / "e.jsonl", [{"n": 0}]
    log = _jsonl(path, rows)
    real, writing, go = log_store._append_jsonl, threading.Event(), threading.Event()

    def slow(*args):
        writing.set()
        go.wait(5)
        real(*args)

    monkeypatch.setattr(log_store, "_append_jsonl", slow)
    rows.append({"n": 1})
    log.mark_dirty()
    first = threading.Thread(target=log.flush)
    first.start()
    assert writing.wait(5)
    rows.append({"n": 2})
    log.mark_dirty()
    second = threading.Thread(target=log.flush)
    second.start()
    go.set()
    first.join(5)
    second.join(5)
    assert _on_disk(path) == rows


def test_half_an_append_is_taken_back(tmp_path, monkeypatch):
    import json

    path, rows = tmp_path / "e.jsonl", [{"n": 0}]
    log = _jsonl(path, rows)
    rows += [{"n": 1}, {"n": 2}]
    real = json.dumps

    def fails_on_2(obj, **kw):
        if obj == {"n": 2}:
            raise OSError("disk full")
        return real(obj, **kw)

    with monkeypatch.context() as m:
        m.setattr("mudae.log_store.json.dumps", fails_on_2)
        log.mark_dirty()
        log.flush()
    assert _on_disk(path) == [{"n": 0}]
    log.flush()
    assert _on_disk(path) == rows

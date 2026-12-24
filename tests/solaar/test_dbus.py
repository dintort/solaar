import logging

from unittest import mock

import pytest

from solaar import dbus

WATCHING_MESSAGE = "watching for suspend/resume events"


@pytest.fixture(autouse=True)
def restore_callbacks(monkeypatch):
    monkeypatch.setattr(dbus, "_resume_callback", None)
    monkeypatch.setattr(dbus, "_suspend_callback", None)


def test_watch_suspend_resume_without_bus(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(dbus, "bus", None)

    dbus.watch_suspend_resume(mock.Mock(), mock.Mock())

    assert WATCHING_MESSAGE not in caplog.text


@pytest.mark.parametrize(
    "on_resume_callback, on_suspend_callback, expected_receiver_count",
    [
        (None, None, 0),
        (mock.Mock(), None, 1),
        (None, mock.Mock(), 1),
        (mock.Mock(), mock.Mock(), 1),
    ],
)
def test_watch_suspend_resume_with_bus(
    monkeypatch, caplog, on_resume_callback, on_suspend_callback, expected_receiver_count
):
    caplog.set_level(logging.INFO)
    bus_mock = mock.Mock()
    monkeypatch.setattr(dbus, "bus", bus_mock)

    dbus.watch_suspend_resume(on_resume_callback, on_suspend_callback)

    assert bus_mock.add_signal_receiver.call_count == expected_receiver_count
    assert caplog.text.count(WATCHING_MESSAGE) == expected_receiver_count

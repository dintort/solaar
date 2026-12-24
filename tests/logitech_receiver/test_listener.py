import threading

from types import SimpleNamespace
from unittest import mock

import pytest

from logitech_receiver import base
from logitech_receiver import centurion
from logitech_receiver import device
from logitech_receiver import exceptions
from logitech_receiver import listener


class HidapiMock:
    def __init__(self):
        self.closed_handles = []
        self.written_handles = []
        self.is_write_failing = False

    def close(self, handle):
        assert handle not in self.closed_handles
        self.closed_handles.append(handle)

    def read(self, handle, _bytes_count, _timeout_milliseconds):
        assert handle not in self.closed_handles
        return b""

    def write(self, handle, _data):
        assert handle not in self.closed_handles
        if self.is_write_failing:
            raise OSError("IOHIDDeviceSetReport failed")
        self.written_handles.append(handle)


def test_threaded_handle_usable_after_failed_write(monkeypatch):
    native_handle = 1000
    hidapi_mock = HidapiMock()
    monkeypatch.setattr(base, "hidapi", hidapi_mock)
    threaded_handle = listener._ThreadedHandle(threading.Thread(), "path", native_handle)

    hidapi_mock.is_write_failing = True
    with pytest.raises(exceptions.NoReceiver):
        base.request(threaded_handle, 1, 0x0100, no_reply=True)

    hidapi_mock.is_write_failing = False
    base.request(threaded_handle, 1, 0x0100, no_reply=True)
    threaded_handle.close()

    assert hidapi_mock.written_handles == [native_handle]
    assert hidapi_mock.closed_handles == [native_handle]


def test_closed_threaded_handle_raises_no_receiver(monkeypatch):
    monkeypatch.setattr(base, "hidapi", HidapiMock())
    threaded_handle = listener._ThreadedHandle(threading.Thread(), "path", 1000)
    threaded_handle.close()

    with pytest.raises(exceptions.NoReceiver):
        int(threaded_handle)
    assert base.request(threaded_handle, 1, 0x0100) is None
    assert base.ping(threaded_handle, 1) is None


class ReceiverMock:
    path = "path"
    name = "receiver"
    isDevice = False

    def __init__(self):
        self.handle = 1000

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            base.close(handle)


class EventsListenerMock(listener.EventsListener):
    def __init__(self, receiver, failed_start_count):
        super().__init__(receiver, lambda _notification: None)
        self.failed_start_count = failed_start_count
        self.start_count = 0
        self.stop_count = 0

    def has_started(self):
        self.start_count += 1
        if self.start_count <= self.failed_start_count:
            raise exceptions.NoReceiver(reason="write failed")
        self.stop()

    def has_stopped(self):
        self.stop_count += 1


@pytest.mark.parametrize(
    "failed_start_count, expected_start_count, is_receiver_closed",
    [
        (0, 1, False),
        (2, 3, False),
        (100, listener._START_ATTEMPT_COUNT, True),
    ],
)
def test_events_listener_retries_start(monkeypatch, failed_start_count, expected_start_count, is_receiver_closed):
    hidapi_mock = HidapiMock()
    monkeypatch.setattr(base, "hidapi", hidapi_mock)
    monkeypatch.setattr(listener, "_START_RETRY_DELAY_SECONDS", 0, raising=False)
    receiver = ReceiverMock()
    events_listener = EventsListenerMock(receiver, failed_start_count)

    events_listener.start()
    events_listener.join(timeout=5)
    is_closed_by_listener = receiver.handle is None
    receiver.close()

    assert not events_listener.is_alive()
    assert events_listener.start_count == expected_start_count
    assert events_listener.stop_count == 1
    assert is_closed_by_listener == is_receiver_closed
    assert hidapi_mock.closed_handles == [1000]


def test_requests_return_none_when_reopen_fails(monkeypatch):
    def raise_open_error(_path):
        raise OSError("Device is gone")

    monkeypatch.setattr(base, "hidapi", HidapiMock())
    monkeypatch.setattr(base, "open_path", raise_open_error)
    threaded_handle = listener._ThreadedHandle(threading.Thread(), "path", 1000)
    replies = []

    def send_requests():
        replies.append(base.request(threaded_handle, 1, 0x0100))
        replies.append(base.ping(threaded_handle, 1))

    other_thread = threading.Thread(target=send_requests)
    other_thread.start()
    other_thread.join()
    threaded_handle.close()

    assert replies == [None, None]


class BusyLockMock:
    def acquire(self, timeout):
        return False


def test_handle_untouched_when_lock_not_acquired(monkeypatch):
    hidapi_mock = HidapiMock()
    monkeypatch.setattr(base, "hidapi", hidapi_mock)
    monkeypatch.setattr(base, "handle_lock", lambda _handle: BusyLockMock())
    monkeypatch.setattr(base, "_PING_TIMEOUT", 0)
    threaded_handle = listener._ThreadedHandle(threading.Thread(), "path", 1000)

    assert base.request(threaded_handle, 1, 0x0100, no_reply=True) is None
    assert base.ping(threaded_handle, 1) is None
    threaded_handle.close()

    assert hidapi_mock.written_handles == []
    assert hidapi_mock.closed_handles == []


def test_centurion_handle_usable_after_failed_write(monkeypatch):
    native_handle = 1000
    hidapi_mock = HidapiMock()
    monkeypatch.setattr(base, "hidapi", hidapi_mock)
    monkeypatch.setitem(base._centurion_handles, native_handle, base.CenturionHandleState())

    hidapi_mock.is_write_failing = True
    with pytest.raises(exceptions.NoReceiver):
        base.write_centurion_cpl(native_handle, b"\x00")

    assert hidapi_mock.closed_handles == []


def test_centurion_bridge_request_skipped_when_lock_not_acquired(monkeypatch):
    native_handle = 1000
    hidapi_mock = HidapiMock()
    monkeypatch.setattr(base, "hidapi", hidapi_mock)
    monkeypatch.setattr(base, "handle_lock", lambda _handle: BusyLockMock())
    monkeypatch.setitem(base._centurion_handles, native_handle, base.CenturionHandleState())
    centurion_device = mock.Mock(
        centurion=True, _centurion_bridge_index=1, handle=native_handle, _BRIDGE_FIRST_CHUNK=50, _BRIDGE_CONT_CHUNK=50
    )

    assert device.Device.centurion_bridge_request(centurion_device, 1, no_reply=True) is None
    assert hidapi_mock.written_handles == []


class DirectDeviceMock(ReceiverMock):
    isDevice = True

    def __init__(self):
        super().__init__()
        self._active = None
        self.active_before_changed = []

    def ping(self, is_no_receiver_raised=False):
        return True

    def changed(self, active, reason):
        self.active_before_changed.append(self._active)
        self._active = active
        if len(self.active_before_changed) == 1:
            raise exceptions.NoReceiver(reason="write failed")


def test_events_listener_retries_direct_device_activation(monkeypatch):
    monkeypatch.setattr(base, "hidapi", HidapiMock())
    monkeypatch.setattr(listener, "_START_RETRY_DELAY_SECONDS", 0)
    direct_device = DirectDeviceMock()
    events_listener = listener.EventsListener(direct_device, lambda _notification: None)
    events_listener.has_stopped = mock.Mock()

    def stop_listener(_handle, _timeout):
        events_listener.stop()

    monkeypatch.setattr(base, "read", stop_listener)
    events_listener.start()
    events_listener.join(timeout=5)
    direct_device.close()

    assert direct_device.active_before_changed == [None, None]
    events_listener.has_stopped.assert_called_once()


def test_centurion_receiver_closes_replaced_device():
    low_level = mock.Mock()
    low_level.request.return_value = None
    low_level.ping.return_value = None
    low_level.find_paired_node.return_value = None
    device_info = SimpleNamespace(path="path", product_id="0AF7", product="headset")
    centurion_receiver = centurion.CenturionReceiver(low_level, 1000, device_info)

    centurion_receiver.notify_devices()
    replaced_device = centurion_receiver[1]
    centurion_receiver.notify_devices()
    current_device = centurion_receiver[1]
    open_devices = [d for d in device.Device.instances if d.receiver is centurion_receiver]
    centurion_receiver.close()

    assert current_device is not replaced_device
    assert len(open_devices) == 1
    assert open_devices[0] is current_device


@pytest.mark.parametrize("rejected_ping_count, expected_changed_count", [(0, 1), (2, 1), (100, 0)])
def test_events_listener_retries_rejected_ping(monkeypatch, rejected_ping_count, expected_changed_count):
    monkeypatch.setattr(base, "hidapi", HidapiMock())
    monkeypatch.setattr(listener, "_START_RETRY_DELAY_SECONDS", 0)
    low_level = mock.Mock()
    low_level.ping.return_value = 4.5
    low_level.close = base.close
    device_info = SimpleNamespace(
        path="path", product_id="C356", hidpp_short=True, hidpp_long=True, centurion=False, bus_id=3, serial=""
    )
    direct_device = device.Device(low_level, None, None, True, handle=1000, device_info=device_info)
    direct_device.changed = mock.Mock()
    rejections = [exceptions.NoReceiver(reason="write failed")] * rejected_ping_count
    low_level.ping.side_effect = rejections + [4.5]
    events_listener = listener.EventsListener(direct_device, lambda _notification: None)
    is_open_while_reading = []

    def stop_listener(_handle, _timeout):
        is_open_while_reading.append(bool(direct_device.handle))
        events_listener.stop()

    monkeypatch.setattr(base, "read", stop_listener)
    events_listener.start()
    events_listener.join(timeout=5)
    direct_device.close()

    assert direct_device.changed.call_count == expected_changed_count
    assert direct_device.online == bool(expected_changed_count)
    assert is_open_while_reading == [True]


def test_device_ping_reports_offline_when_write_rejected():
    low_level = mock.Mock()
    low_level.ping.side_effect = exceptions.NoReceiver(reason="write failed")
    device_mock = mock.Mock(centurion=False, handle=1000, low_level=low_level)

    assert device.Device.ping(device_mock) is False
    with pytest.raises(exceptions.NoReceiver):
        device.Device.ping(device_mock, is_no_receiver_raised=True)

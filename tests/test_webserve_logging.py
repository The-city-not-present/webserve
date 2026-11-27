"""Tests for webserve's event emitter and built-in console logger gating."""

from ..src.events import WebserveEvents
from ..src.helper_logger_funcs import Logger


def test_emit_isolates_failing_listener(capsys):
    events = WebserveEvents()
    calls = []

    def bad(_event_name, _payload):
        raise RuntimeError("listener boom")

    def good(event_name, payload):
        calls.append((event_name, payload))

    events.subscribe(bad)
    events.subscribe(good)
    events.emit("request", {"x": 1})

    assert calls == [("request", {"x": 1})]
    assert "listener failed" in capsys.readouterr().err


def test_logger_disabled_does_not_enqueue():
    logger_impl = Logger({}, enabled=False)
    logger_impl.log_network_request("should not be queued")
    assert logger_impl.message_queue.empty()

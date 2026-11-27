"""Tests for the webserve `config['logging']` bucket and event gating."""

import pytest

from ..src.common_defs import ErrorWebserveInternalError
from ..src.webserver import Webserver, _resolve_logging_config


def _make_server(logging=None):
    config = {"http_host": "127.0.0.1", "http_port": 0}
    if logging is not None:
        config["logging"] = logging
    return Webserver(config)


def test_logging_config_defaults():
    assert _resolve_logging_config(None) == {"to_stdout": True, "to_event_queue": False}
    assert _resolve_logging_config({}) == {"to_stdout": True, "to_event_queue": False}


def test_logging_config_resolves_values():
    assert _resolve_logging_config({"to_stdout": False, "to_event_queue": True}) == {
        "to_stdout": False,
        "to_event_queue": True,
    }


@pytest.mark.parametrize("bad", [{"to_stdout": "yes"}, {"to_event_queue": 1}, "not-a-dict"])
def test_logging_config_rejects_invalid(bad):
    with pytest.raises(ErrorWebserveInternalError):
        _resolve_logging_config(bad)


def test_stdout_flag_controls_builtin_logger():
    assert _make_server().logger.enabled is True
    assert _make_server({"to_stdout": False}).logger.enabled is False


def test_emit_event_gated_by_events_flag():
    server = _make_server({"to_event_queue": False})
    calls = []
    server.events.subscribe(lambda name, payload: calls.append(name))
    server.emit_event("request", {"x": 1})
    assert calls == []

    server2 = _make_server({"to_event_queue": True})
    calls2 = []
    server2.events.subscribe(lambda name, payload: calls2.append(name))
    server2.emit_event("request", {"x": 1})
    assert calls2 == ["request"]

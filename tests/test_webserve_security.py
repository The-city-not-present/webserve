"""Tests for the webserve security config bucket and its unconditional guards.

These exercise the pure-Python pieces directly (config resolution, header
injection check, status-code mapping, and the chunked body reader limits), so
they need no live server.
"""

import io

import pytest

from ..src.common_defs import (
    HTTP400,
    HTTP403,
    HTTP404,
    HTTP413,
    HTTP414,
    HTTP431,
    WebserveInternalError,
)
from ..src.helper_body_reader_proxy import (
    HTTPBodyChunkedReader,
)
from ..src.webserver import (
    _assert_no_header_injection,
    _http_status_for_exception,
    _resolve_security_config,
)


# --- config resolution -----------------------------------------------------

def test_security_config_defaults_are_unset():
    resolved = _resolve_security_config(None)
    assert resolved == {
        "max_timeout": None,
        "max_chunk_size": None,
        "max_request_body_length": None,
        "max_num_headers": None,
        "max_request_line_size": None,
        "max_header_size": None,
        "max_headers_size": None,
        "deliver_exception": True,
    }


def test_security_config_resolves_and_casts_values():
    resolved = _resolve_security_config(
        {
            "max_timeout": "30",
            "max_chunk_size": 4096,
            "max_request_body_length": "1000",
            "max_num_headers": 20,
            "max_request_line_size": 8192,
            "max_header_size": 16384,
            "max_headers_size": "65536",
            "deliver_exception": False,
        }
    )
    assert resolved == {
        "max_timeout": 30.0,
        "max_chunk_size": 4096,
        "max_request_body_length": 1000,
        "max_num_headers": 20,
        "max_request_line_size": 8192,
        "max_header_size": 16384,
        "max_headers_size": 65536,
        "deliver_exception": False,
    }


@pytest.mark.parametrize(
    "bad_config",
    [
        {"max_chunk_size": "abc"},
        {"max_chunk_size": 0},
        {"max_chunk_size": -1},
        {"max_timeout": True},
        {"deliver_exception": "yes"},
        "not-a-dict",
    ],
)
def test_security_config_rejects_invalid_values(bad_config):
    with pytest.raises(WebserveInternalError):
        _resolve_security_config(bad_config)


# --- header injection guard ------------------------------------------------

@pytest.mark.parametrize(
    "name,value",
    [
        ("X-Test", "a\r\nInjected: yes"),
        ("X-Test", "a\nInjected: yes"),
        ("X-\r\nInjected", "value"),
    ],
)
def test_header_injection_is_rejected(name, value):
    with pytest.raises(WebserveInternalError):
        _assert_no_header_injection(name, value)


def test_header_injection_accepts_clean_headers():
    _assert_no_header_injection("X-Test", "a normal value")
    _assert_no_header_injection("Content-Type", "text/html; charset=utf-8")


# --- status-code mapping ---------------------------------------------------

def test_http_status_for_exception_maps_known_and_unknown():
    assert _http_status_for_exception(HTTP404("x")) == 404
    assert _http_status_for_exception(HTTP403("x")) == 403
    assert _http_status_for_exception(HTTP400("x")) == 400
    assert _http_status_for_exception(HTTP413("x")) == 413
    assert _http_status_for_exception(HTTP414("x")) == 414
    assert _http_status_for_exception(HTTP431("x")) == 431
    assert _http_status_for_exception(RuntimeError("x")) == 503


# --- chunked body reader limits -------------------------------------------

def _chunked(*chunks):
    return b"".join((("%X" % len(c)).encode() + b"\r\n" + c + b"\r\n") for c in chunks) + b"0\r\n\r\n"


def test_chunked_reader_enforces_max_chunk_size():
    reader = HTTPBodyChunkedReader(io.BytesIO(_chunked(b"AAAAA")), max_chunk_size=4)
    with pytest.raises(HTTP413):
        reader.read()


def test_chunked_reader_reads_within_limits():
    reader = HTTPBodyChunkedReader(
        io.BytesIO(_chunked(b"AAAAA", b"BBBBB")),
        max_chunk_size=100,
    )
    assert reader.read() == b"AAAAABBBBB"

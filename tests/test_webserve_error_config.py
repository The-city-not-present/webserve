"""Tests for the webserve `config['error']` bucket and error-body formatting."""

import pytest

from ..src.common_defs import ErrorWebserveInternalError
from ..src.webserver import _resolve_error_config, _make_error_body_text


def test_error_config_defaults():
    assert _resolve_error_config(None) == {
        "show_handler_errors": True,
        "show_any_errors": True,
        "show_errors_full_stacktrace": False,
    }
    assert _resolve_error_config({}) == {
        "show_handler_errors": True,
        "show_any_errors": True,
        "show_errors_full_stacktrace": False,
    }


def test_error_config_resolves_values():
    assert _resolve_error_config(
        {
            "show_handler_errors": False,
            "show_any_errors": False,
            "show_errors_full_stacktrace": True,
        }
    ) == {
        "show_handler_errors": False,
        "show_any_errors": False,
        "show_errors_full_stacktrace": True,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"show_handler_errors": "yes"},
        {"show_any_errors": 1},
        {"show_errors_full_stacktrace": 0},
        "not-a-dict",
    ],
)
def test_error_config_rejects_invalid(bad):
    with pytest.raises(ErrorWebserveInternalError):
        _resolve_error_config(bad)


def test_error_body_text_delivers_str_by_default():
    err = RuntimeError("boom")
    assert _make_error_body_text(err) == "boom"


def test_error_body_text_full_stacktrace():
    try:
        raise RuntimeError("boom")
    except RuntimeError as err:
        text = _make_error_body_text(err, include_stacktrace=True)
    assert "Traceback (most recent call last)" in text
    assert "RuntimeError: boom" in text


def test_error_body_text_falls_back_to_str_for_non_exception():
    assert _make_error_body_text("plain text", include_stacktrace=True) == "plain text"
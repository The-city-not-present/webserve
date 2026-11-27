"""This module is a grab-bag for helper functions"""

from collections.abc import Iterator, Iterable # for type annotations
from typing import BinaryIO
import sys # for error reporting
import traceback # for building full stack traces in error response bodies


from .common_defs import (
    ErrorWebserveInternalError,
    HTTP400,
    HTTP403,
    HTTP404,
    HTTP413,
    HTTP414,
    HTTP431,
)



from .config import CONFIG_DEFAULT_STDOUT_CHUNK_SIZE



def as_chunks(
    s: str | bytes | bytearray | BinaryIO | Iterable[bytes|bytearray] | None,
        options = None,
) -> Iterator[bytes]:
    options = options or {}
    if s is None:
        return
    if isinstance(s, str):
        yield s.encode('utf-8')
    elif isinstance(s, bytes):
        yield s
    elif isinstance(s, bytearray):
        yield bytes(s)
    elif hasattr(s, 'read'):
        try:
            chunk_size = int(options.get('stdout_chunk_size', CONFIG_DEFAULT_STDOUT_CHUNK_SIZE))
        except Exception as e:
            print(f'Webserve: stream results: could not parse "stdout_chunk_size" param ({options.get("stdout_chunk_size")})',file=sys.stderr)
            chunk_size = CONFIG_DEFAULT_STDOUT_CHUNK_SIZE
        while chunk := s.read(chunk_size):
            yield chunk
    elif isinstance(s, Iterable):
        yield from s
    else:
        raise ErrorWebserveInternalError(f'Webserve: writing data to network request body as stream: can\'t recognize data type, unsupported type: {type(s).__name__}')


def _http_status_for_exception(e):
    """Map an HTTP* exception raised during request handling to its status code.

    Input:
    - e: the exception to map — one of HTTP404 / HTTP403 / HTTP400 / HTTP413 /
      HTTP414 / HTTP431, or any other exception.

    Output:
    - the matching HTTP status code as an int; 503 for any non-HTTP* exception.
    """
    if isinstance(e, HTTP404):
        return 404
    if isinstance(e, HTTP403):
        return 403
    if isinstance(e, HTTP400):
        return 400
    if isinstance(e, HTTP413):
        return 413
    if isinstance(e, HTTP414):
        return 414
    if isinstance(e, HTTP431):
        return 431
    return 503


def _http_status_for_error(e):
    """Return the HTTP status code to send for a non-control-flow error.

    Webserve's own interruptions (security-constraint denials) carry a
    ``status_code``; any other exception falls back to 503.

    Input:
    - e: the exception to map.

    Output:
    - an int HTTP status code: ``e.status_code`` when the exception carries a
      ``status_code`` attribute whose value is an int in the 4xx/5xx range,
      otherwise 503.
    """
    status_code = getattr(e, 'status_code', None)
    if isinstance(status_code, int) and 400 <= status_code <= 599:
        return status_code
    return 503


def _resolve_security_config(config_security):
    """Resolve and validate the ``config['security']`` bucket into a plain dict.

    Input:
    - config_security: the ``config['security']`` value (``None``, a dict, or
      anything else). Recognized keys (all optional, default unset = unlimited):
        - ``max_timeout`` (seconds) — socket read/write timeout per connection
          (slowloris guard).
        - ``max_chunk_size`` (bytes) — largest single chunk accepted for
          ``Transfer-Encoding: chunked`` (chunked-body memory guard).
        - ``max_request_body_length`` (bytes) — largest accepted request body
          sent with ``Content-Length`` (a chunked body's total length is not
          limited by it; each chunk is still capped by ``max_chunk_size``).
        - ``max_num_headers`` (count) — largest accepted number of headers.
        - ``max_request_line_size`` (bytes) — largest accepted raw request line
          (method + path + version), measured on the raw bytes incl. the CRLF.
        - ``max_header_size`` (characters) — largest accepted single header
          field, measured as the ``Name: value`` line length.
        - ``max_headers_size`` (characters) — largest accepted total header
          section, measured as the sum of every header line plus its CRLF.

    Output:
    - a dict with those keys resolved; numeric limits are ``None`` (unlimited)
      unless set.

    Raises:
    - ErrorWebserveInternalError on a non-dict bucket or a wrong-typed value.
    """
    if config_security is None:
        config_security = {}
    if not isinstance(config_security, dict):
        raise ErrorWebserveInternalError(
            f'Webserve: config["security"] must be a dict, got {type(config_security).__name__}'
        )

    def positive_number(name, cast):
        value = config_security.get(name)
        if value is None:
            return None
        if isinstance(value, bool):
            raise ErrorWebserveInternalError(
                f'Webserve: config["security"]["{name}"] must be a positive number, got {value!r}'
            )
        try:
            value = cast(value)
        except (TypeError, ValueError):
            raise ErrorWebserveInternalError(
                f'Webserve: config["security"]["{name}"] must be a positive number, got {value!r}'
            )
        if value <= 0:
            raise ErrorWebserveInternalError(
                f'Webserve: config["security"]["{name}"] must be a positive number, got {value}'
            )
        return value

    return {
        'max_timeout': positive_number('max_timeout', float),
        'max_chunk_size': positive_number('max_chunk_size', int),
        'max_request_body_length': positive_number('max_request_body_length', int),
        'max_num_headers': positive_number('max_num_headers', int),
        'max_request_line_size': positive_number('max_request_line_size', int),
        'max_header_size': positive_number('max_header_size', int),
        'max_headers_size': positive_number('max_headers_size', int),
    }


def _resolve_logging_config(config_logging):
    """Resolve and validate the ``config['logging']`` bucket into a plain dict.

    Input:
    - config_logging: the ``config['logging']`` value (``None``, a dict, or
      anything else). Recognized keys (all optional):
        - ``to_stdout`` (bool, default ``True``) — the built-in console logger:
          normal messages go to stdout, errors to stderr.
        - ``to_event_queue`` (bool, default ``False``) — emit structured events
          to the subscribers of ``Webserver.events``.

          ⚠ Warning: with ``to_event_queue`` enabled, webserve produces an event
          queue that the subscribed listeners MUST consume (drain/process). If a
          listener does not consume the events, memory grows without bound.

    Output:
    - a dict with keys ``to_stdout`` (default ``True``) and ``to_event_queue``
      (default ``False``).

    Raises:
    - ErrorWebserveInternalError on a non-dict bucket or a wrong-typed value.
    """
    if config_logging is None:
        config_logging = {}
    if not isinstance(config_logging, dict):
        raise ErrorWebserveInternalError(
            f'Webserve: config["logging"] must be a dict, got {type(config_logging).__name__}'
        )

    def boolean(name, default):
        value = config_logging.get(name, default)
        if isinstance(value, bool):
            return value
        raise ErrorWebserveInternalError(
            f'Webserve: config["logging"]["{name}"] must be a boolean, got {value!r}'
        )

    return {
        'to_stdout': boolean('to_stdout', True),
        'to_event_queue': boolean('to_event_queue', False),
    }


def _resolve_error_config(config_error):
    """Resolve and validate the ``config['error']`` bucket into a plain dict.

    Input:
    - config_error: the ``config['error']`` value (``None``, a dict, or
      anything else). Recognized keys (all optional booleans):
        - ``show_handler_errors`` (default ``True``) — deliver the error
          message in the HTTP 503 response produced when an endpoint handler
          (renderer) raises an exception; when ``False`` a fixed generic
          ``INTERNAL_ERROR_MESSAGE`` is sent instead.
        - ``show_any_errors`` (default ``True``) — deliver the error message in
          the HTTP 503 response for webserve's own (non-handler) exceptions;
          when ``False`` a fixed generic message is sent instead. It is also the
          master switch for handler errors, which are delivered only when both
          it and ``show_handler_errors`` are on.
        - ``show_errors_full_stacktrace`` (default ``False``) — when a 503 error
          message *is* delivered, send the full traceback instead of the
          default ``str(exception)``.

        The 404/403/400/413/414/431 status-code exceptions are control flow, not
        errors: their (harmless) message is always delivered, without a stack
        trace and without being gated by these switches. Webserve's own
        interruptions raise ``ErrorWebserveHttpDenial`` (carrying a
        ``status_code``): those ARE errors and are gated by these switches, but
        the carried ``status_code`` is used as the HTTP status instead of 503.

    Output:
    - a dict with keys ``show_handler_errors`` (default ``True``),
      ``show_any_errors`` (default ``True``) and
      ``show_errors_full_stacktrace`` (default ``False``).

    Raises:
    - ErrorWebserveInternalError on a non-dict bucket or a wrong-typed value.
    """
    if config_error is None:
        config_error = {}
    if not isinstance(config_error, dict):
        raise ErrorWebserveInternalError(
            f'Webserve: config["error"] must be a dict, got {type(config_error).__name__}'
        )

    def boolean(name, default):
        value = config_error.get(name, default)
        if isinstance(value, bool):
            return value
        raise ErrorWebserveInternalError(
            f'Webserve: config["error"]["{name}"] must be a boolean, got {value!r}'
        )

    return {
        'show_handler_errors': boolean('show_handler_errors', True),
        'show_any_errors': boolean('show_any_errors', True),
        'show_errors_full_stacktrace': boolean('show_errors_full_stacktrace', False),
    }


def _make_error_body_text(e, include_stacktrace=False):
    """Format an exception (or message) into the error response body text.

    Input:
    - e: the exception (or any value) to format.
    - include_stacktrace: ``True`` to deliver the full traceback instead of the
      default ``str(e)``.

    Output:
    - a str. Best-effort: if building the traceback fails (e.g. ``e`` is not an
      exception), falls back to ``str(e)`` so a body is always produced.
    """
    try:
        msg = f'{e}' if not include_stacktrace else ''.join(traceback.format_exception(e))
    except Exception:
        msg = f'{e}'  # fallback so a body is always produced
    return msg


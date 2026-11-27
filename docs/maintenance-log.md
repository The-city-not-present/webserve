# Maintenance log

> webserve (the self-written webserver) — structural maintenance notes.
> Entries here capture changes to the library's own shape and conventions, so
> they can be repeated when the library is embedded in other projects.
>
> Entries are ordered **newest first**.

## How to read an entry

Each entry is a section whose heading reads like a commit subject: it states the
**intent** of the change and **where** it happens. Inside, answer:

- **When** — date/time requested and implemented.
- **What & why** — the request and the reasoning behind the chosen approach.
- **Input** — a sample of the code/file **before** the change.
- **Output** — a sample of the code/file **after** the change.
- **Repeat** — a checklist to apply the same convention elsewhere.

---

## webserve: security denials raise `ErrorWebserveHttpDenial` (errors, not control flow)

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** `src/common_defs.py`, `src/helper_security_funcs.py`,
  `src/helper_body_reader_proxy.py`, `src/helper_utility_funcs.py`,
  `src/webserver.py`; `tests/test_webserve_security.py`.

### What & why

Two kinds of 4xx were previously mixed in one control-flow branch:

- **Responses** — the request reached its logical end and the handler answered
  with a negative result (404 not found, 403 forbidden, 405 method, ...).
- **Errors** — the request was *interrupted* before its logical end by a
  security constraint (oversized request line/header/body, a request-smuggling
  violation, ...).

The former are normal control flow; the latter are errors and should be
reported as such (server-side `error` event, `config['error']` delivery
switches, `show_errors_full_stacktrace`). So webserve's own interruptions now
raise `ErrorWebserveHttpDenial` — a real exception carrying `status_code` —
instead of the `HTTP414`/`HTTP431`/`HTTP400`/`HTTP413` control-flow classes:

- `_validate_request` — `414` (request line), `431` (header count/size),
  `400` (request-smuggling guards).
- `_create_request_body` — `413` (`max_request_body_length`).
- `HTTPBodyChunkedReader` — `413` (`max_chunk_size`).

`ErrorWebserveHttpDenial` is NOT added to the control-flow
`except (HTTP404, ...)` tuple; it flows to the generic `except Exception`
branch, which now derives the status via `_http_status_for_error(e)`:
`e.status_code` when it is an int in the 4xx/5xx range, otherwise 503. The
`400`/`413`/`414`/`431` denials still close the connection (unread body bytes
cannot be skipped safely). The `HTTP*` classes remain available as a
handler-side control-flow shorthand, unchanged.

### Repeat

1. Webserve's own rejected requests raise `ErrorWebserveHttpDenial(message,
   status_code=...)`; they are errors, never control flow.
2. Add a passthrough `except ErrorWebserveHttpDenial: raise` before the generic
   handler-error wrapper, so a body-read denial is not wrapped in
   `ErrorWebserveHandlerCarriedError` (which would drop its `status_code`).
3. The error branch picks the status with `_http_status_for_error`, not a
   hardcoded 503.

---

## webserve: `config['error']` bucket replaces `security['deliver_exception']`

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** `src/webserver.py`, `src/helper_utility_funcs.py`, `src/common_defs.py`,
  `src/helper_security_funcs.py`; `tests/test_webserve_error_config.py`.

### What & why

The single `security['deliver_exception']` switch (which only controlled whether
the generic 503 body echoed the exception message) is replaced by an optional
`config['error']` dict with three switches, resolved once by
`_resolve_error_config`:

- `show_handler_errors` (bool, default `True`) — deliver the error message in
  the HTTP 503 response for an exception raised inside an endpoint handler
  (renderer). `False` sends a fixed `INTERNAL_ERROR_MESSAGE`.
- `show_any_errors` (bool, default `True`) — deliver the error message in the
  HTTP 503 response for webserve's own (non-handler) exceptions. `False` sends
  a fixed `INTERNAL_ERROR_MESSAGE`. It is also the master switch for handler
  errors, which are delivered only when both it and `show_handler_errors` are on.
- `show_errors_full_stacktrace` (bool, default `False`) — when a 503 message *is*
  delivered, send the full traceback instead of the default `str(exception)`.

The 404/403/400/413/414/431 status-code exceptions are treated as control flow,
not errors: their (harmless) message is always delivered in the body, never
gated by these switches and never as a stack trace.

Precedence: `show_any_errors` is the master switch; `show_handler_errors` only
gates the 503 (handler) branch. Defaults (`True`/`True`/`False`) reproduce the
previous `deliver_exception=True` behavior exactly; the old
`deliver_exception=False` becomes `{'show_handler_errors': False}`.

Exceptions raised inside an endpoint handler (renderer) are wrapped in a new
`ErrorWebserveHandlerCarriedError` (the original exception kept as `__cause__`),
so the 503 branch can tell handler errors apart from webserve's own errors and
gate them independently. A small pure formatter, `_make_error_body_text(e,
include_stacktrace=False)`, turns the exception into the body text (`str(e)` by
default, the full traceback when `show_errors_full_stacktrace` is on); the
delivery decision itself lives inline in `handle_request`. The full traceback is
still always reported server-side via the `error` event, whatever the
client-side switches say. (`WebserveInternalError` is also renamed to
`ErrorWebserveInternalError` across the module.)

### Repeat

1. Error-delivery switches live in `config['error']`, resolved via
   `_resolve_error_config`; `handle_request` makes the delivery decision and
   `_make_error_body_text` only formats the body.
2. `config['security']` keeps only the request *limits*; error *delivery* is
   `config['error']`.
3. A handler error is marked with `ErrorWebserveHandlerCarriedError`; webserve's
   own errors are left unwrapped so the two can be gated independently.

---

## webserve: own test suite moved into the submodule

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** new `tests/` package + `tests/__init__.py`; new `requirements-dev.txt`.

### What & why

webserve had no tests of its own — its behavior was exercised only by tests in
the parent projects that embed it (`gitgui/tests/test_webserve_*.py`). Those are
now moved here so the library is tested when cloned standalone too:

- `tests/test_webserve_logging.py` — event-emitter listener isolation + built-in
  logger gating (`Logger(enabled=False)`).
- `tests/test_webserve_logging_config.py` — `config['logging']` resolution and
  `emit_event` gating.
- `tests/test_webserve_security.py` — `config['security']` resolution and the
  unconditional guards (header injection, status-code mapping, chunked body
  limits).

`tests/` is a package and the tests use relative imports
(`from ..src.<module> import ...`), so they reach webserve's own `src` both when
the repo is checked out on its own (`webserve.tests.*`) and when embedded as a
submodule (`<parent>.webserver_engine.webserve.tests.*`). `requirements-dev.txt`
declares the test-only deps (`pytest`, `pytest-html`).

### Repeat

1. New webserve tests go in `tests/` and import via `from ..src.<module>`, never
   via an absolute `src.*` path.
2. Keep `requirements-dev.txt` in sync with test-only dependencies.

---

## webserve: split helper functions out of webserver.py

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** new `src/helper_security_funcs.py`; `src/helper_utility_funcs.py`; `src/webserver.py`.

### What & why

`webserver.py` had grown long, so the standalone helpers were extracted into the
helper modules, leaving only the `Webserver` / `Handler` classes in it:

- `_http_status_for_exception`, `_resolve_security_config`,
  `_resolve_logging_config` → `helper_utility_funcs.py`.
- `_assert_no_header_injection` and `_validate_request` (previously a `Handler`
  method; now a module function taking `(raw_requestline, headers,
  security_config)`) → new `helper_security_funcs.py`.

Each moved function got a uniform `Input` / `Output` / `Raises` docstring.
`webserver.py` imports them back, so its public behavior is unchanged.

### Repeat

1. Standalone validation/resolution helpers belong in `helper_utility_funcs.py`
   or `helper_security_funcs.py`, not inline in `webserver.py`.
2. A `Handler` method that only touches request data becomes a module function
   taking that data as arguments.

---

## webserve: `config['logging']` bucket replaces `logging_enabled`

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** `src/webserver.py` (`__init__`, `emit_event`, `run`) and the new
  `_resolve_logging_config`; `src/events.py` docstring.

### What & why

The single `logging_enabled` switch is replaced by an optional
`config['logging']` dict with two independent switches:

- `to_stdout` (bool, default `True`) — the built-in console logger (normal
  messages to stdout, errors to stderr). Direct replacement for `logging_enabled`.
- `to_event_queue` (bool, default `False`) — emit structured events to
  subscribers of `Webserver.events`. `Webserver.emit_event` now returns early
  when this is off, so a server with no event subscriber performs no event
  emission at all.

  ⚠ Warning: with `to_event_queue` enabled, webserve produces an event queue
  that the subscribed listeners MUST consume (drain/process). If a listener
  does not consume the events (for example, appends them to an unbounded list),
  memory grows without bound.

Callers must now opt in to events: `gitgui` (`src/main_gitgui_program.py`)
passes `{'to_stdout': False, 'to_event_queue': True}` because it disables the built-in
console logger and re-implements logging via its own `WebserveLogger`
subscriber.

### Input (before)

```python
self.logging_enabled = config.get("logging_enabled", True)
self.events = WebserveEvents()
self.logger = Logger(self.config, enabled=self.logging_enabled)
# ...
def emit_event(self, event_name, payload):
    self.events.emit(event_name, payload)
```

### Output (after)

```python
self.logging_config = _resolve_logging_config(config.get("logging"))
self.events = WebserveEvents()
self.logger = Logger(self.config, enabled=self.logging_config['to_stdout'])
# ...
def emit_event(self, event_name, payload):
    if self.logging_config['to_event_queue']:
        self.events.emit(event_name, payload)
```

### Repeat

1. Logging switches live in `config['logging']` — `to_stdout` (default `True`),
   `to_event_queue` (default `False`) — resolved once via `_resolve_logging_config`.
2. `to_stdout` gates only the built-in `Logger`; `to_event_queue` gates
   `emit_event`.
3. Any docstring/comment that mentions `events` must carry the "event queue must
   be consumed, otherwise memory grows" warning.

---

## webserve: `config['security']` bucket for security restrictions + unconditional guards

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** `src/webserver.py`, `src/common_defs.py`, `src/helper_body_reader_proxy.py`.

### What & why

webserve now takes an optional `config['security']` dict (resolved in
`Webserver.__init__` by `_resolve_security_config`) that groups the security
restrictions from `docs/roadmap-security.md`:

- `max_timeout` (seconds) — per-connection socket read/write timeout
  (slowloris guard), applied as the `Handler.timeout` class attribute.
- `max_chunk_size` (bytes) — largest single chunk accepted for
  `Transfer-Encoding: chunked` (chunked-body memory guard).
- `max_request_body_length` (bytes) — largest accepted request body sent with
  `Content-Length` (a chunked body's total length is not limited by it).
- `max_num_headers` (count) — largest accepted number of request headers.
- `max_request_line_size` (bytes) — largest accepted raw request line
  (method + path + version), measured on the raw bytes including the CRLF.
- `max_header_size` (characters) — largest accepted single header field,
  measured as the ``Name: value`` line length.
- `max_headers_size` (characters) — largest accepted total header section,
  measured as the sum of every header line plus its CRLF terminator.
- `deliver_exception` (bool, default `True`) — whether the generic 503 body
  echoes the exception message (roadmap concern #4). `False` sends a fixed
  `INTERNAL_ERROR_MESSAGE`. The full traceback is always emitted via the
  `error` event, never to the client.

Every numeric limit defaults to **unset (`None`)**, so a server built with no
`security` key behaves exactly as before — big chunks/headers/bodies are all
allowed until a caller sets a limit.

Unconditional (always-on, not configurable) guards were also added:

- **Header injection** — `Handler.send_header` (and a pre-flight pass over
  `response.headers`) rejects CR/LF in any header name or value
  (`_assert_no_header_injection`), so no response header can ever be split.
- **Request-envelope validation** (`_validate_request`, run before the body is
  read): the configurable limits (`max_request_line_size` → `HTTP414`;
  `max_num_headers` / `max_header_size` / `max_headers_size` → `HTTP431`) plus
  the unconditional request-smuggling guards — conflicting multiple
  `Content-Length` values, a non-integer/negative `Content-Length`,
  `Transfer-Encoding` together with `Content-Length`, and any
  `Transfer-Encoding` other than `chunked` are all rejected with `HTTP400`.
  `HTTP400`/`HTTP413`/`HTTP414`/`HTTP431` also set `close_connection` so a
  rejected (possibly unread) body can't desynchronise keep-alive.
- **Content-Type on 404/403/400/413/414/431** — the status-code branch now always
  sends `Content-Type` (roadmap concern #5); the previous code computed it but
  only sent it inside a custom-renderer path (and with wrong ordering).

New exceptions `HTTP400`, `HTTP413`, `HTTP414` and `HTTP431` in `common_defs.py`
map to their status codes via `_http_status_for_exception`; webserve still
handles all methods (no 405 from webserve itself — the `__getattr__` `do_*`
dispatch is unchanged).

The **unbounded log queue** (roadmap concern #7) is intentionally left as a
known, documented concern — see `roadmap.md` — rather than capped here.

### Input (before)

```python
def _create_request_body(self):
    transfer_encoding = self._net_request_handler.headers.get("Transfer-Encoding", "")
    if transfer_encoding.lower() == "chunked":
        return HTTPBodyChunkedReader(self._net_request_handler.rfile)
    content_length = self._net_request_handler.headers.get("Content-Length")
    if content_length is not None:
        return HTTPBodyLimitedReader(self._net_request_handler.rfile, int(content_length))
    return HTTPBodyEmptyReader()
```

### Output (after)

```python
def _create_request_body(self):
    transfer_encoding = self._net_request_handler.headers.get("Transfer-Encoding", "")
    if transfer_encoding.lower() == "chunked":
        # Only the per-chunk size is limited here; the total length of
        # a chunked body is deliberately unbounded.
        return HTTPBodyChunkedReader(
            self._net_request_handler.rfile,
            max_chunk_size=server.security_config['max_chunk_size'],
        )
    content_length = self._net_request_handler.headers.get("Content-Length")
    if content_length is not None:
        content_length = int(content_length)
        max_body_length = server.security_config['max_request_body_length']
        if max_body_length is not None and content_length > max_body_length:
            raise HTTP413(f'Request body too large (limit {max_body_length} bytes)')
        return HTTPBodyLimitedReader(self._net_request_handler.rfile, content_length)
    return HTTPBodyEmptyReader()
```

### Repeat

1. Security restrictions go in `config['security']` (one dict per concern, resolved
   once in `__init__` via `_resolve_security_config`); numeric limits default to
   `None` = unlimited so existing callers keep their current behavior.
2. Unconditional protocol guards (`_validate_request`,
   `_assert_no_header_injection`) raise `HTTP400`/`HTTP413`/`HTTP414`/`HTTP431`/
   `ErrorWebserveInternalError` and are never gated behind config.
3. New HTTP statuses are added as `HTTP<code>` exception classes in
   `common_defs.py` and mapped in `_http_status_for_exception`.

---

## webserve: single config argument; `is_threading` / `logging_enabled` are config keys

- **Requested:** 2026-11-27
- **Implemented:** 2026-11-27
- **Where:** `src/webserver.py` (`__init__`) and its docstrings.

### What & why

`Webserver(config, is_threading=..., logging_enabled=...)` carried two constructor
flags separate from the config. They are now config keys so the constructor takes a
single argument — `Webserver(config)` — and a caller can hand webserve a small,
purpose-scoped dict instead of its whole app config.

### Input (before)

```python
def __init__(self, config, is_threading: bool = True, logging_enabled: bool = True):
    ...
    self._is_threading_server = is_threading
    self.logging_enabled = logging_enabled
    self.logger = Logger(self.config, enabled=logging_enabled)
```

### Output (after)

```python
def __init__(self, config):
    ...
    self._is_threading_server = config.get("is_threading", True)
    self.logging_enabled = config.get("logging_enabled", True)
    self.logger = Logger(self.config, enabled=self.logging_enabled)
```

### Repeat

1. `config['is_threading']` (default `True`) and `config['logging_enabled']`
   (default `True`) are plain config keys; there are no separate constructor args.
2. Callers may build a minimal config dict (host/port/script_name/flags) instead
   of passing their whole app config.

---


## webserve: handlers receive `event_data`; app config bound as `app_data` by the caller

- **Requested:** 2026-11-26
- **Implemented:** 2026-11-26
- **Where:** `src/webserver.py` (`handle_request`) and its docstrings.

### What & why

The handler contract is now `renderer(net_request_handler, event_data, app_data)`.
webserve calls `renderer(self, event_data)` where `event_data` is a per-request
dict (empty for a plain request). The 404/403 status-code renderer receives the
caught exception as `event_data['msg']` (replacing the old `msg=` kwarg).
webserve never passes `app_data`; the caller binds its config with
`functools.partial(handler, app_data=config)` when building the endpoint dict.

### Input (before)

```python
with self._request:
    response: WebResponse = WebResponse.coerce(renderer(self))
# ...
renderer = endpoints.get(statuscode, None)
if renderer and callable(renderer) and send_body:
    response: WebResponse = WebResponse.coerce(renderer(self, msg=e))
```

### Output (after)

```python
event_data = {}
with self._request:
    response: WebResponse = WebResponse.coerce(renderer(self, event_data))
# ...
renderer = endpoints.get(statuscode, None)
if renderer and callable(renderer) and send_body:
    event_data = {'msg': e}
    response: WebResponse = WebResponse.coerce(renderer(self, event_data))
```

### Repeat

1. webserve's renderer contract is `renderer(net_request_handler, event_data)`;
   `event_data` is always a dict.
2. Callers bind app config via `functools.partial(handler, app_data=...)`.

---

## webserve: stop passing `config` to endpoint handlers (contract change)

- **Requested:** 2026-11-26
- **Implemented:** 2026-11-26
- **Where:** `src/webserver.py` (`handle_request`) and its docstrings.

### What & why

webserve used to forward the whole `config` dict to every endpoint handler as
the `config=` keyword, coupling webserver config (host/port) with app config.
To get a cleaner separation, webserve no longer passes `config` at all: a
handler is now called as `renderer(net_request_handler)`.

Callers that need app-level settings in handlers bind them with
`functools.partial` before assigning the endpoint table (keys preserved), e.g.
`{pattern: partial(handler, config=app_config) for pattern, handler in endpoints.items()}`.

### Input (before)

```python
with self._request:
    response: WebResponse = WebResponse.coerce(renderer(self, config=server.config))
```

### Output (after)

```python
with self._request:
    response: WebResponse = WebResponse.coerce(renderer(self))
```

### Repeat

1. `handle_request` calls a renderer with only the request-handler instance
   (and `msg=` for status-code renderers).
2. Any caller that wants config in handlers binds it via `functools.partial`
   when building the endpoint dict.

---

## webserve: emit start/stop/request/error events instead of printing (configurable built-in logging)

- **Requested:** 2026-11-08
- **Implemented:** 2026-11-08
- **Where:** `src/webserver.py`, `src/helper_logger_funcs.py`, new `src/events.py`.

### What & why

webserve used to print every request line and error directly to the console via
a `Logger` that serialized writes through a queue + worker thread. To let a
caller own the logging (and keep webserve itself free of console side effects),
webserve now **emits structured events** and keeps its console printing behind a
`logging_enabled` switch (default `True`).

- `Webserver(config, is_threading=..., logging_enabled=...)` — `logging_enabled`
  defaults to `True`; the caller passes `False` when it attaches its own logger.
- `Webserver.events` is a `WebserveEvents`; subscribe `listener(event_name, payload)`.
- Events: `webserver_start`, `webserver_stop`, `request`, `error`.
- The built-in `Logger` gains `enabled=` and a
  `print_error_message(message, traceback_str)` so errors can be logged from
  pre-formatted strings.

Fail-loud errors are deliberately **excluded** from this change: the `as_chunks`
chunk-size parse error and the request-body drain notice stay as direct
`print(..., file=sys.stderr)`, so they are never silenced by `logging_enabled`.

### Input (before)

```python
# webserver.py — __init__ and log_request
self.logger = Logger(self.config)

def log_request(self, code="-", size="-"):
    try:
        timestamp = self.log_date_time_string()
        status = int(code)
        color = "\033[31m" if status >= 500 else ...
        server.logger.log_network_request(
            f"{self.address_string()} - - [{timestamp}] {color}[{status:03d}]{reset} \"{self.requestline}\""
        )
    except Exception:
        return super().log_request(self, code, size)
```

### Output (after)

```python
# webserver.py — __init__
self.logging_enabled = logging_enabled
self.events = WebserveEvents()
self.logger = Logger(self.config, enabled=logging_enabled)

def log_request(self, code="-", size="-"):
    try:
        timestamp = self.log_date_time_string()
        try:
            status = int(code)
        except (TypeError, ValueError):
            status = None
        server.emit_event('request', {
            'method': f'{self.command}',
            'path': urlparse(self.path).path,
            'status_code': status if status is not None else f'{code}',
            'timestamp': timestamp,
            'remote_address': self.address_string(),
            'request_line': self.requestline,
            'response_size': size,
        })
        if status is None:
            return super().log_request(code, size)
        server.logger.log_network_request(...)  # no-ops when logging_enabled=False
    except Exception:
        return super().log_request(code, size)
```

`src/events.py`:

```python
class WebserveEvents:
    def subscribe(self, listener): ...
    def emit(self, event_name, payload):
        for listener in list(self._listeners):
            try:
                listener(event_name, payload)
            except Exception as e:
                sys.stderr.write(f'webserve: event listener failed for {event_name}: {e}\n')
```

### Repeat

1. Wherever webserve prints to the console, also `emit_event(name, payload)` with
   only JSON-safe fields (never pass handler/server objects into a payload).
2. Gate the built-in `Logger` with an `enabled=` flag and route all its output
   through one `_put(record)` helper.
3. Keep genuinely fatal errors as direct `print(..., file=sys.stderr)` — they are
   not "regular logging" and must not be silenced.

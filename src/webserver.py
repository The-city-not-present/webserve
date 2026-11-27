
"""webserve — a small self-written HTTP server (a thin wrapper around Python's
`http.server`; no Flask/Django).

The engine is organized into three nested layers 1. **Server**, 2. **Connection**, 3. **Request**.

What you need: 1. pass config, with security constraints, assign endpoints and call .run() on server object, 2. wait when handlers
are called, for every received request matching some of the endpoints.

Handlers (that's what you have passed as a dict with endpoints) are callables that take two
arguments - an instance of BaseHTTPRequestHandler and a per-request `event_data` dict -
and should return an object of pre-defined "WebResponse" format, or following a similar contract
(not necessarily an exact descendant of the "WebResponse" class defined in `common_defs`).

An alternative way to return http 404/403/400/413 - raise the `HTTP404`/403/400/413 exceptions (defined in `common_defs`, imported here).
Or, just return WebResponse with http status 4xx. If raised, they are not treated as errors
and not subject to error reporting config - they are a shorthand way to return http 4xx, and
error text becomes returned text directly.

Webserve's own interruptions (a security constraint rejected the request — an
oversized request line/header/body, a request-smuggling violation, ...) raise
`ErrorWebserveHttpDenial` carrying a `status_code`. Unlike the `HTTP*` classes
these ARE errors: the request was interrupted before its logical end, so they
flow through the generic error path (subject to the `config['error']` switches
and `show_errors_full_stacktrace`), with the carried `status_code` used as the
HTTP status instead of 503.

The "connection" is an abstraction to retain some objects between requests within the same TCP connection.
"""

from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import urlparse # for finding handler for the endpoint - we need to know path

from collections.abc import Callable # for type annotations
from socketserver import BaseRequestHandler # for type annotations

import uuid # for making ids assigned to requests and/or connections - not entirely necessary

import traceback # for server-side error event logging (not used to deliver over the network)


from .common_defs import (
    ErrorWebserveInternalError,
    ErrorWebserveHandlerCarriedError,
    ErrorWebserveHttpDenial,
    WebResponse,
    HTTP403,
    HTTP404,
    HTTP400,
    HTTP413,
    HTTP414,
    HTTP431,
)

from .helper_utility_funcs import (
    as_chunks,
    _http_status_for_exception,
    _http_status_for_error,
    _resolve_logging_config,
    _resolve_security_config,
    _resolve_error_config,
    _make_error_body_text,
)

from .helper_security_funcs import (
    _assert_no_header_injection,
    _validate_request,
)



from .helper_logger_funcs import Logger

from .events import WebserveEvents


from .helper_body_reader_proxy import (
    HTTPBodyFixedLengthReader,
    HTTPBodyChunkedReader,
    HTTPBodyEmptyReader,
    HTTPBodyMissingReader,
    FileLikeObject,
)

from .match_endpoints import get_matching_endpoint



ServerClass = Callable[
    [
        tuple[str | bytes | bytearray, int],
        type[BaseRequestHandler],
    ],
    HTTPServer | ThreadingHTTPServer,
]


default_body_encoding = 'utf-8'


# Message sent to the client for a 503 when the error message is not delivered
# (see the `config['error']` switches `show_handler_errors` / `show_any_errors`).
INTERNAL_ERROR_MESSAGE = 'Internal server error'


class Webserver:
    """Usage:
1. set base properties in the config object - http port, host, protocol, plus the ``is_threading`` flag and the ``security`` / ``logging`` / ``error`` buckets (all config keys)
2. assign handlers per endpoint, as a dict (keys are either strings or regexs)
3. call run()

Example:
# prepare an instance of Webserver class
# a wrapper around python http.server - no flask or django
config['http_host'] = 'localhost'
config['http_port'] = find_free_port(config['http_host'], start=PORT_START_WITH)
config['http_protocol'] = 'http'
config['http_address'] = (
    f'{config["http_protocol"]}://'
    f'{config["http_host"]}:{config["http_port"]}'
)
config['security'] = {}
config['security']['max_timeout'] = 30
config['security']['max_chunk_size'] = 10_000_000
config['security']['max_request_body_length'] = 100_000_000
config['security']['max_num_headers'] = 100
config['security']['max_request_line_size'] = 8192 # request line size
config['security']['max_header_size'] = 16384 # constraint for each header
config['security']['max_headers_size'] = 65536 # overall size of header section
config['is_threading'] = True
config['logging'] = {}
config['logging']['to_stdout'] = True
config['logging']['to_event_queue'] = False # warning: if setting to true, ensure queue is consumed, to not hit memory issues
config['error'] = {}
config['error']['show_handler_errors'] = True
config['error']['show_any_errors'] = True
config['error']['show_errors_full_stacktrace'] = False
server = Webserver(config)
server.assign_handlers(endpoints)
server.run()

endpoints should be a dict:
- as key, use exact patterns (str), or re.compile regexes
- as values, use handler functions:
    that accept two arguments:
      1. an instance of BaseHTTPRequestHandler enriched with a request_body property (that supports .read() - can be used as file-like object)
      2. an `event_data` dict with per-request data (empty for a plain request; a 404/403 status-code renderer receives `{'msg': <exception>}`)
    and should return
      an instance of WebResponse (or compatible, per protocol) - with headers, status_code, body, and some flags

  To give handlers app-level settings, bind them with functools.partial before
  assigning (e.g. `partial(handler, app_data=app_config)`), so each handler keeps
  its own signature and webserve stays unaware of the app config.
  
  Handler will get called on any http method - GET, POST, HEAD, PATCH, DELETE, PUT, FOO, BAR... Check .method attribute and return http 405 if it's not GET, or not what you support

  From endpoint handler, you can also raise HTTP403 or HTTP404 (classes imported from `common_defs`) - proper status code will be set.

  Or, you can do all outputs to the instance of BaseHTTPRequestHandler you received directly, and return WebResponse with is_done=True flag.

  Webserver exposes:
  - `config['security']` (optional dict): a bucket of security restrictions
    (max timeout, max chunk size, max Content-Length request-body length, max
    header count / single-header size / header-section size, max request-line
    size). All numeric limits default to unset (unlimited); see
    `_resolve_security_config`.
  - `config['error']` (optional dict): a bucket of error-delivery switches for
    the 503 response — `show_handler_errors` (default `True`, deliver the
    message for an exception inside an endpoint handler), `show_any_errors`
    (default `True`, deliver the message for webserve's own exceptions; also the
    master switch for handler errors) and `show_errors_full_stacktrace`
    (default `False`, deliver the full traceback instead of `str(exception)`).
    The 404/403/400/413/414/431 status-code exceptions are control flow, not
    errors: their harmless message is always delivered, without a stack trace.
    Webserve's own interruptions raise `ErrorWebserveHttpDenial` (carrying a
    `status_code`); those ARE errors and use this same 503 delivery path, but the
    carried `status_code` becomes the HTTP status instead of 503.
    See `_resolve_error_config`.
  - `config['logging']` (optional dict): two switches — `to_stdout` (default
    `True`) for the built-in console logger, and `to_event_queue` (default
    `False`) for emitting structured events to subscribers. ⚠ Warning: when
    `to_event_queue` is enabled, the event queue must be consumed by the
    subscribers, otherwise memory grows without bound.
  - `events` (a WebserveEvents): subscribe `listener(event_name, payload)` to
    receive `webserver_start`, `webserver_stop`, `request`, and `error` events,
    and implement the logging on the caller side.
  - `.server` (property): the native `HTTPServer`/`ThreadingHTTPServer`
    instance once `run()` has built it (`None` before that).

Layer 1: Server — life cycle, inputs, outcome
---------------------------------------------

Life cycle
----------
1. Constructed once by the caller with a single `config` dict. "config" stores
   the basic server properties - port, host, protocol, the `is_threading` flag,
   and the `security` / `logging` buckets. (It is not forwarded to endpoint
   handlers.)
2. `assign_handlers(endpoints)` registers the route table (callable once or
   several times; later entries are merged over earlier ones).
3. `run()` parses the port, builds the `HTTPServer` (or `ThreadingHTTPServer`),
   binds `(bind_host, port)`, emits `webserver_start`, and blocks in
   `serve_forever()` until stopped.
4. On stop: `KeyboardInterrupt` (Ctrl+C) is caught, `webserver_stop` is
   emitted, and `server_close()` releases the socket. The native server is
   also exposed via `.server`, so the caller can stop it programmatically
   from another thread with `webserver.server.shutdown()` (there is no
   dedicated `stop()` method).

Input / prerequisites
---------------------
Required before `run()` can start:
- `config['http_host']` — bind address (e.g. `'localhost'`).
- `config['http_port']` — port; parsed with `int()` in `run()` (a
  non-numeric value raises `ErrorWebserveInternalError`).
- `config['is_threading']` (default `True`) — `True` selects
  `ThreadingHTTPServer` (one thread per connection, `daemon_threads=True`);
  `False` selects the single-threaded `HTTPServer`. This is a boolean switch
  only — there is no thread-count knob.
- `config['logging']` (optional) — a dict of logging switches (see
  `_resolve_logging_config`): `to_stdout` (default `True`, the built-in console
  logger) and `to_event_queue` (default `False`, emit structured events). ⚠ When
  `to_event_queue` is enabled, the event queue must be consumed by the
  subscribers, otherwise memory grows without bound.
- `config['security']` (optional) — a dict of security restrictions (see
  `_resolve_security_config`): `max_timeout`, `max_chunk_size`,
  `max_request_body_length` (Content-Length bodies only), `max_num_headers`,
  `max_request_line_size`, `max_header_size`, `max_headers_size`. Numeric
  limits default to unset (unlimited).
- `config['error']` (optional) — a dict of error-delivery switches (see
  `_resolve_error_config`): `show_handler_errors` (default `True`),
  `show_any_errors` (default `True`), `show_errors_full_stacktrace`
  (default `False`).
- `endpoints` — the route table, registered via `assign_handlers()`.

Not passed through:
- `config` is NOT forwarded to endpoint handlers. Handlers receive only the
  request handler instance plus an `event_data` dict; if they need app-level
  settings, the caller binds them with `functools.partial` before assigning the
  endpoints.

Expected outcome
----------------
A bound, running server that serves requests until stopped. Lifecycle
(`webserver_start` / `webserver_stop`), per-request (`request`) and `error`
events are emitted on `self.events` (when `config['logging']['to_event_queue']` is
enabled) for the caller to log.
"""

    def __init__(self, config):
        self.endpoints = {}
        self.config = config
        self.bind_host = config.get("http_host")
        self.port = config.get("http_port")
        self._is_threading_server = config.get("is_threading", True)
        self.security_config = _resolve_security_config(config.get("security"))
        self.error_config = _resolve_error_config(config.get("error"))
        self.logging_config = _resolve_logging_config(config.get("logging"))
        self.events = WebserveEvents()
        self.logger = Logger(self.config, enabled=self.logging_config['to_stdout'])
        self._server = None

    def assign_handlers(self, endpoints: dict):
        self.endpoints = {**self.endpoints,**endpoints}

    def emit_event(self, event_name: str, payload: dict):
        if self.logging_config['to_event_queue']:
            self.events.emit(event_name, payload)

    def _report_error(self, e: Exception):
        traceback_str = ''.join(traceback.format_exception(e, limit=20))
        self.emit_event('error', {'message': f'{e}', 'traceback': traceback_str})
        self.logger.print_error_message(f'{e}', traceback_str)

    @property
    def server(self):
        return self._server

    def run(self):
        try:
            self.port = int(self.port)
        except Exception as e:
            raise ErrorWebserveInternalError(f'Webserve: Can\'t parse port param: {self.port}') from e
        cls: ServerClass = HTTPServer
        if self._is_threading_server:
            cls = ThreadingHTTPServer
        server = cls((self.bind_host, self.port), self._get_handler(self.endpoints))
        if self._is_threading_server:
            server.daemon_threads = True
        self.emit_event('webserver_start', {'host': f'{self.bind_host}', 'port': self.port})
        self.logger.print_console_green(f'starting webserver at {self.bind_host}:{self.port}')
        self._server = server
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            self.emit_event('webserver_stop', {'reason': 'keyboard interrupt'})
            if self.logging_config['to_stdout']:
                print("\n\033[31mStopped (keyboard interrupt)\033[0m")
            # print("\033[0m", end="", flush=True)
        finally:
            server.server_close()
            self._server = None
            # print("\033[0m", end="", flush=True)



    def _get_handler(self,endpoints: dict) -> type[BaseHTTPRequestHandler]:
        server = self



        class HandlerRequestData:
            """Layer 3: Request — the per-request scope of a single HTTP request.

            Lives on the connection handler as `Handler._request`. The object
            itself is created once per *connection* (in `Handler.__init__`); only
            its per-request fields are cycled, which is what makes it the
            "request" layer.

            Life cycle
            ----------
            1. Created in `Handler.__init__` with `file = HTTPBodyMissingReader()`
               and `request_id = None` — i.e. "no request is active yet".
            2. Entered via `with self._request:` at the start of each request:
               `__enter__` assigns a fresh `request_id` (uuid4) and builds the
               body reader from the request headers.
            3. Exited when the request finishes (normally or via exception —
               `__exit__` returns `None` so exceptions propagate): `file` is
               reset to `HTTPBodyMissingReader()` and `request_id` to `None`.

            Input / prerequisites
            ---------------------
            - A live `BaseHTTPRequestHandler` (`_net_request_handler`) whose
              request line and headers are already parsed, so
              `_create_request_body()` can read `Transfer-Encoding` and
              `Content-Length`.
            - The request body transfer mode selects the reader:
                `Transfer-Encoding: chunked` -> `HTTPBodyChunkedReader`
                `Content-Length: N`            -> `HTTPBodyFixedLengthReader`
                neither                         -> `HTTPBodyEmptyReader`
              (`HTTPBodyMissingReader` is the "inactive" sentinel used outside
              the `with` block; it is never returned by `_create_request_body()`.)

            Expected outcome
            -----------------
            During the `with` block, `Handler.request_body` returns a reader that
            exposes a uniform `.read()` over the request body, whatever its
            transfer encoding. Outside the block, `.read()` raises a loud error,
            so a handler that reads the body after its request is a clear bug
            instead of silently reading the next request's bytes.
            """

            request_id: str | None = None
            file: FileLikeObject

            def __init__(self, net_request_handler: BaseHTTPRequestHandler):
                self._net_request_handler = net_request_handler
                self.request_id = None
                self.file = HTTPBodyMissingReader()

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
                        raise ErrorWebserveHttpDenial(f'Request body too large (limit {max_body_length} bytes)', status_code=413)
                    return HTTPBodyFixedLengthReader(self._net_request_handler.rfile, content_length)
                return HTTPBodyEmptyReader()
            
            # unlink document if some error happened, or if we are done processing it
            def __del__(self):
                pass

            # methods required by python so that I can use "with"
            def __enter__(self):
                self.request_id = uuid.uuid4()
                self.file = self._create_request_body()
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                self.file = HTTPBodyMissingReader()
                self.request_id = None
                return None


        
        class Handler(BaseHTTPRequestHandler):
            """Layer 2: Connection — one accepted TCP connection.

            This is part of the internal implementation, not used by the user directly.
            The user controls: 1. the `config` passed to the server, plus its config
            keys and methods (e.g. `config['logging']`, stopping via `.server.shutdown()`);
            2. the per-request handlers (the endpoint table).

            A `BaseHTTPRequestHandler` subclass. `socketserver` instantiates it
            once per accepted socket (never directly by the caller) and calls
            `handle()`; `http.server`'s `handle()` loops over
            `handle_one_request()` while `close_connection` is false, so a single
            instance serves one or more HTTP/1.1 requests (keep-alive).

            Life cycle
            ----------
            1. Constructed by `socketserver` when a connection is accepted.
               `__init__` assigns a `handler_id` and creates the per-request
               scope `_request = HandlerRequestData(self)` *before* the parent
               `BaseHTTPRequestHandler.__init__` parses the first request line
               and headers.
            2. For each HTTP request on the connection, `handle_request()` runs
               (dispatched via `__getattr__`, which maps any `do_*` method to
               `handle_request`).
            3. Torn down by `socketserver` when the connection closes.

            Input / prerequisites
            ---------------------
            - The parent `HTTPServer` supplies the socket; after
              `super().__init__`, the request line, headers and `rfile`/`wfile`
              are available.
            - Captured from the enclosing `_get_handler()` scope: `server` (the
              `Webserver`, providing events and logging) and `endpoints`
              (the route table).
            - `protocol_version = "HTTP/1.1"` enables keep-alive.

            Expected outcome
            -----------------
            For each request on the connection: find the matching endpoint, run
            it inside the `with self._request:` scope, and write the response
            (see `handle_request`). Emits a `request` event per request and an
            `error` event on failure.
            """

            protocol_version = "HTTP/1.1" # super important, otherwise chunked encoding is not handled properly in modern browsers

            # Socket read/write timeout in seconds (slowloris guard). None => no
            # timeout (the pre-existing behavior); a value makes a slow
            # connection raise TimeoutError, which BaseHTTPRequestHandler turns
            # into a closed connection.
            timeout = server.security_config['max_timeout']

            handler_id: str  # not used but can be used to separate requests - just part of design
            _request_body = None

            def __init__(self,*args,**argv):
                self.handler_id = uuid.uuid4() # not used but can be used to separate requests - just part of design
                self._request = HandlerRequestData(self)
                super().__init__(*args,**argv)

            @property
            def request_body(self):
                return self._request.file

            def send_header(self, keyword, value):
                # Unconditional header-injection guard: never emit a header line
                # containing CR/LF, whatever branch produced it (webserve's own
                # response rendering or a handler writing directly in is_done mode).
                _assert_no_header_injection(keyword, value)
                super().send_header(keyword, value)

            def handle_request(self):
                """Handle one HTTP request on this connection.

                Per-request flow
                ----------------
                1. Match the request path against `endpoints`; if nothing
                   matches, raise `HTTP404`.
                2. Enter `with self._request:` to activate the request scope and
                   call the matching endpoint renderer with `(self, event_data)`
                   (an empty dict for a plain request).
                3. Send the returned `WebResponse` in one of three modes:
                   - `is_done`  — the renderer already wrote headers and body;
                     nothing more is sent.
                   - `is_stream` — chunked `Transfer-Encoding`, no length known
                     up front, body iterated via `as_chunks()`.
                   - default    — `Content-Length` set from the (encoded) body;
                     text or binary via `is_binary` / `body_text_encoding`.
                4. On `HTTP404`/`HTTP403` (and the other `HTTP*` control-flow
                   classes), send the corresponding status (using a registered
                   status-code renderer if one exists); on any other exception,
                   send 503 (or the exception's carried `status_code`, for an
                   `ErrorWebserveHttpDenial`) and report the error.
                """

                def make_raise_err_404_not_found(path):
                    def err(*_args,**_argv):
                        raise HTTP404(f'Path not found: {path}')
                    return err
            
                method = self.command
                send_body = True if not (method=='HEAD') else False
                try:
                    try:

                        _validate_request(self.raw_requestline, self.headers, server.security_config)

                        path = urlparse(self.path).path
                        renderer = get_matching_endpoint(path,endpoints) or make_raise_err_404_not_found(path)
                        assert callable(renderer), 'Webserve: Whoops, renderer returned from get_matching_endpoint() must be callable'

                        event_data = {}
                        with self._request:
                            try:
                                response: WebResponse = WebResponse.coerce(renderer(self, event_data))
                            except (HTTP404, HTTP403, HTTP400, HTTP413, HTTP414, HTTP431):
                                raise
                            except ErrorWebserveHttpDenial:
                                raise
                            except Exception as e:
                                raise ErrorWebserveHandlerCarriedError(f'{e}') from e

                        if response.is_done:
                            # if all necessary headers and body were already sent within the
                            # user-defined handler, stored in endpoints dict - the renderer
                            # receives the handler instance and can send what is needed directly
                            return

                        elif response.is_stream:
                            # support for "streamed" mode, implemented as chunked-encoding; 
                            # unlike "fixed length framing", does not set content-length, and implements certain
                            # protocol for specifying chunk lengths
                            body_encoding = response.body_text_encoding or default_body_encoding
                            for header_name, header_value in response.headers:
                                _assert_no_header_injection(header_name, header_value)
                            self.send_response(response.status_code)
                            if not response.has_header('Cache-control'):
                                self.send_header( 'Cache-control',       'no-cache',    )
                            if not response.has_header('Connection'):
                                self.send_header( 'Connection',          'keep-alive',  )
                            if not response.has_header('Transfer-Encoding'):
                                self.send_header( 'Transfer-Encoding',   'chunked',     )
                            for header_name, header_value in response.headers:
                                self.send_header(header_name, header_value)
                            if not response.has_header('Content-type'):
                                if response.is_binary:
                                    self.send_header(f"Content-type", f"{response.content_type}")
                                else:
                                    self.send_header(f"Content-type", f"{response.content_type}; charset={body_encoding}")
                            self.end_headers()
                            for chunk in as_chunks(response.body, options=response.options):
                                if not response.is_binary:
                                    chunk = chunk.encode(body_encoding)
                                size_hex = f'{len(chunk):X}'.encode('ascii')
                                self.wfile.write(size_hex + b'\r\n')
                                self.wfile.write(chunk)
                                self.wfile.write(b'\r\n')
                                self.wfile.flush()

                            self.wfile.write(b'0\r\n\r\n')
                            self.wfile.flush()
                            return

                        else:
                            # ok, not "streamed" - it means "fixed length framing" - we normally set content-length
                            body_encoding = response.body_text_encoding or default_body_encoding

                            if not response.content_type:
                                response.content_type = 'text/html'

                            if not response.status_code:
                                response.status_code = 200

                            if response.body is None:
                                response.body = b''
                            elif not response.is_binary:
                                response.body = response.body.encode(body_encoding)

                            for header_name, header_value in response.headers:
                                _assert_no_header_injection(header_name, header_value)
                            self.send_response(response.status_code)
                            for header_name, header_value in response.headers:
                                self.send_header(header_name, header_value)
                            if not response.has_header('Content-type'):
                                if response.is_binary:
                                    self.send_header(f"Content-type", f"{response.content_type}")
                                else:
                                    self.send_header(f"Content-type", f"{response.content_type}; charset={body_encoding}")
                            self.send_header('Content-length',str(len(response.body)))
                            self.end_headers()
                            if send_body:
                                self.wfile.write(response.body)

                    except (HTTP404,HTTP403,HTTP400,HTTP413,HTTP414,HTTP431) as e:
                        # catch http 4xx statuses delivered through alternative way throwing an exception
                        # of corresponding class - an alternative way to return http 404/403/400/413/414/431 - other
                        # than just returning WebResponse with http 4xx status, a raised exception 
                        # of these classes can be raised
                        statuscode = _http_status_for_exception(e)
                        # A 400/413/414/431 means the request framing/limits were violated, so
                        # there may be unread body bytes we cannot reliably skip;
                        # close the connection instead of trying to keep-alive.
                        if statuscode in (400, 413, 414, 431):
                            self.close_connection = True
                        # A registered status-code renderer may override the body and,
                        # for binary responses, the content type.
                        content_type = 'application/json' if self.headers.get("Accept") == "application/json" else 'text/html'
                        body_encoding = default_body_encoding
                        # Special HTTP4xx exception classes are not meant to bring meaningful stack trace
                        # That's why, we don't need to check if this was thrown from within handler or from unmatched endpoint
                        # Error text should be harmless, and stack trace should not be included
                        # They are not in fact "errors" - it's just a way to deliver 4xx status code and exit execution flow earlier
                        content = f'{e}'.encode(body_encoding)
                        is_binary = False
                        renderer: Callable | None = endpoints.get(statuscode, None)

                        if renderer and callable(renderer) and send_body:
                            event_data = {'msg': e}
                            try:
                                response: WebResponse = WebResponse.coerce(renderer(self, event_data))
                            except Exception as e:
                                raise ErrorWebserveHandlerCarriedError(f'{e}') from e
                            body_encoding = response.body_text_encoding or default_body_encoding
                            content = response.body
                            is_binary = response.is_binary
                            if not is_binary:
                                content = content.encode(body_encoding)
                            elif response.content_type:
                                content_type = response.content_type

                        self.send_response(statuscode)
                        if is_binary:
                            self.send_header('Content-type', content_type)
                        else:
                            self.send_header('Content-type', f'{content_type}; charset={body_encoding}')
                        self.send_header('Content-length', str(len(content)))
                        self.end_headers()
                        if send_body:
                            self.wfile.write(content)
                        
                except Exception as e:
                    status_code = _http_status_for_error(e)
                    self.send_response(status_code)
                    # A 400/413/414/431 denial means the request envelope/body was
                    # rejected before being fully read, so there may be unread bytes
                    # we cannot reliably skip; close the connection instead of
                    # trying to keep-alive.
                    if status_code in (400, 413, 414, 431):
                        self.close_connection = True
                    body_encoding = default_body_encoding
                    self.send_header('Content-type', f'text/plain; charset={body_encoding}')
                    body = b''
                    if send_body:
                        try:
                            body_text = e
                            err_is_handler_error = isinstance(e,ErrorWebserveHandlerCarriedError)
                            if err_is_handler_error:
                                body_text = e.__cause__
                            err_should_deliver = server.error_config['show_any_errors'] and (not err_is_handler_error or server.error_config['show_handler_errors'])
                            if not err_should_deliver:
                                body_text = INTERNAL_ERROR_MESSAGE
                            err_txt = _make_error_body_text(
                                body_text,
                                include_stacktrace = server.error_config['show_errors_full_stacktrace'],
                            )
                            body = err_txt.encode(body_encoding)
                        except Exception as ee:
                            server._report_error(ee)
                            body = INTERNAL_ERROR_MESSAGE.encode(body_encoding)
                    self.send_header('Content-length', str(len(body)))
                    self.end_headers()
                    server._report_error(e)
                    self.wfile.write(body)



            def log_request(self, code="-", size="-"):
                """http.server logging fn, updated so that status column is aligned in one column after timestamp,
so that it's easier to see 5xx codes; also have colors added.

That gives you a log where 500/503 etc. immediately jump out in red, while 4xx are yellow.

One caveat: log_message() is also used for things other than normal access logs, so if you
have custom handlers emitting messages through it, you'd want to handle those separately.
For ordinary http.server request logging, though, this works cleanly.

Structured fields are also emitted as a `request` event (independent of the built-in
console logging), so the caller can re-implement the logging.
                """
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

                    if status >= 500:
                        color = "\033[31m"  # red
                    elif status >= 400:
                        color = "\033[33m"  # yellow
                    elif status >= 300:
                        color = "\033[36m"  # cyan
                    else:
                        color = "\033[32m"  # green

                    reset = "\033[0m"

                    server.logger.log_network_request(
                        f"{self.address_string()} - - "
                        f"[{timestamp}] "
                        f"{color}[{status:03d}]{reset} "
                        f'"{self.requestline}"'
                    )
                except Exception:
                    return super().log_request(code, size)



            def __getattr__(self, name):
                if name.startswith("do_"):
                    return self.handle_request
                raise AttributeError(name)



        return Handler

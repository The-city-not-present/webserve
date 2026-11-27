# Roadmap

## Review for security concerns

As a result of full read of the webserve engine, the request/body readers, routing, asset serving, and the app entry point - confirmed the runtime attack surface (no dangerous sinks reachable). Here's the assessment.

### Bottom line up front

The good news: __there is essentially no remote-code-execution, data-theft, or privilege-escalation surface.__ Every page/asset is static and embedded in the bundle; request handling never reaches `eval`/`exec`/`subprocess`/`os.system`/`pickle`/`yaml.load`, never writes to the filesystem, and never touches a database. So even without Docker, "something going wrong" realistically means __availability (DoS) and minor information disclosure__, not "the box is owned." Running as a normal user caps the blast radius at that user's own process/resources.

There were several same-layer DoS bugs. To address them , security constraints (configurable) were added.

---

### Real, concrete vulnerabilities (prioritized)

#### 1. Slowloris / thread exhaustion (no socket timeout, unbounded threads)

`webserver.py` uses `ThreadingHTTPServer` with `daemon_threads=True`, and I confirmed `BaseHTTPRequestHandler.timeout` is `None` (no timeout). There is no connection cap, no per-IP limit, no read timeout.

- Effect: every inbound connection = one thread that blocks forever on slow headers/body. A few thousand slowly-dripping connections exhausts threads and the server becomes unresponsive.
- This is *partly* "your different layer" (rate-limiting/connection limits), but the __missing socket timeout is an app-layer bug__, not something a proxy fully fixes.

#### 2. Chunked-body memory exhaustion (specific bug, not proxy-mitigable)

`helper_body_reader_proxy.py` — `HTTPBodyChunkedReader._drain_remaining()` (invoked from `__del__`) does `self.rfile.read(to_read)` where `to_read` is the __entire declared chunk size__ in one allocation:

- `Transfer-Encoding: chunked` with a chunk header of e.g. `7FFFFFFF` (2 GiB) → the server attempts to allocate ~2 GiB in a single read → OOM.
- Contrast: `HTTPBodyLimitedReader._drain_remaining()` correctly drains in 64 KiB chunks, but the chunked reader does __not__. This is a genuine memory-exhaustion vector.

#### 3. No maximum request-body size

`HTTPBodyLimitedReader` does `int(content_length)` with __no cap__. Even endpoints that never read the body still trigger the `__del__` drain, so a client can send a huge (or huge-and-slow, "R-U-Dead-Yet") body on *any* method to tie up threads and bandwidth. The author's own comments literally flag this (`# also, volnurable for DDOS`).

#### 4. Information disclosure via error messages

`webserver.py`'s generic `except Exception` handler sends the __raw exception message__ back to the client:

```python
err_txt = f'{e}'
body = f"{err_txt}".encode(body_encoding)
```

So `str(exception)` (which can include internal paths/type details) leaks to the attacker. The full traceback is *not* leaked (only the message), but the message alone is still an info leak. Also, a malformed `Content-Length: abc` or duplicate header makes `int(content_length)` raise → easy 503 + message leak.

#### 5. 404/403 responses omit `Content-Type` (and skip escaping)

The 404/403 branch computes `content_type` but never sends it (it only uses it if a custom 404/403 renderer is registered, which this app doesn't). So error responses go out with no `Content-Type` → browsers MIME-sniff. The reflected path is still percent-encoded (never `unquote`d), so reflected XSS is __not__ currently exploitable — but the missing header is a real hardening gap, and the body is built with `f'{e}'` without `html.escape`.

#### 6. No request-smuggling guards (relevant to your Docker+proxy plan)

Only an exact lowercase `Transfer-Encoding: chunked` is special-cased; duplicate/conflicting `Content-Length` is resolved by `.get()` (first value), and no `Transfer-Encoding`/`Content-Length` conflict is rejected. Low severity today (single origin), but if you front this with nginx/Caddy (which you will, for TLS), differing parsers become a smuggling surface worth closing at the app too.

#### 7. Lower-severity items

- __Unbounded header count__ — Python's `http.server` caps each header *line* at 64 KiB but not the *number* of lines.
- __Unbounded log queue__ — `Logger` pushes into an unbounded `Queue`; a slow/stalled stdout consumer grows memory.
- __No 405 handling__ — `__getattr__` routes *any* method (`do_FOO`) to `handle_request`, and `render_html_endpoints` doesn't check `.command` at all (so `POST /hello` returns the page). No side effects today, but it's an "accept everything" posture.
- __No `Host` validation / DNS-rebinding protection__ if bound to `0.0.0.0`. Default binds `localhost`, which largely neutralizes this.
- __Header-injection is latent__ — `send_header` doesn't sanitize CR/LF, but no current endpoint puts user data into headers, so not exploitable now.

---

### What's actually fine (so you know it was checked)

- __No path traversal__ — asset/font serving is a dict lookup against embedded bytes, not filesystem access; encoded `/`, ``, and `\0` in path segments are rejected. `..` just 404s.
- __No reflected XSS__ — the path reflected into error bodies stays percent-encoded and is never unquoted into HTML.
- __No RCE sinks__ — searched the whole serving path; the only file-write/eval-type hits are build-time scripts (pinliner, build_templates), not request-reachable.
- __No reverse-DNS on logging__ — confirmed `address_string()` just returns the IP, so no DNS-amplified slowloris there.

---

### Answer to your specific question (normal user, no Docker)

Running as a normal user, the worst realistic outcomes are:

- __Process memory exhaustion__ (the chunked-body bug) → the process gets OOM-killed; at most that user's process dies, possibly stressing the box.
- __Thread exhaustion__ (slowloris) → app unresponsive, needs restart.
- __Info disclosure__ of internal error strings.

There is __no path to root, no host-file mutation, no data theft__ — because the app doesn't do any of those things to begin with. Docker's real value here is: capping memory/CPU, restart policy, isolation, and *forcing* the "bind inside the container + proxy in front" pattern. __Docker does not fix issues #1–#3 by itself__ — those need either a reverse proxy (TLS, `client_max_body_size`, header/body timeouts, `limit_req`/`limit_conn`) or small code fixes.

---

## Implemented mitigations (2026-11-27)

The following concerns are now addressed in code via the optional
`config['security']` and `config['error']` buckets (see the
`maintenance-log.md` entry for details):

- **#1 slowloris / no timeout** — `security['max_timeout']` (seconds) sets the
  per-connection socket timeout; a slow connection is dropped by
  `BaseHTTPRequestHandler` on `TimeoutError`. Unset => no timeout (as before).
- **#2 chunked-body memory exhaustion** — `security['max_chunk_size']` (bytes)
  rejects an oversized declared chunk *before* reading it; the chunked reader no
  longer does a single `read(declared_size)`.
- **#3 no maximum request-body size** — `security['max_request_body_length']`
  (bytes) caps a `Content-Length` request body. Chunked bodies are deliberately
  unbounded in total length (each chunk is still capped by `max_chunk_size`).
- **#4 info disclosure via error messages** — the `config['error']` bucket
  controls the 503 body: `show_handler_errors` (default `True`, an exception in
  an endpoint handler), `show_any_errors` (default `True`, webserve's own
  exceptions — also the master switch for handler errors), and
  `show_errors_full_stacktrace` (default `False`, send the full traceback
  instead of `str(exception)`). The 404/403/400/413/414/431 status-code
  exceptions are control flow, not errors: their harmless message is always
  delivered (never a stack trace). Webserve's own interruptions (security
  denials) raise `ErrorWebserveHttpDenial` with a `status_code` and go through
  the error path (delivery switches + full-traceback switch apply), with the
  carried `status_code` used as the HTTP status instead of 503. The full
  traceback is always logged server-side via the `error` event.
- **#5 404/403 omit Content-Type** — the 404/403 (and new 400/413/414/431) branch
  always sends `Content-Type`.
- **#6 request-smuggling guards** — unconditional: conflicting/duplicate
  `Content-Length`, non-integer/negative `Content-Length`,
  `Transfer-Encoding` + `Content-Length`, and any `Transfer-Encoding` other than
  `chunked` are rejected with `400`; `400`/`413`/`414`/`431` close the
  connection.
- **#7 unbounded header count / header sizes / request line** —
  `security['max_num_headers']` (count), `max_header_size` (single header),
  `max_headers_size` (whole header section), and `max_request_line_size`
  (request line) are all optional; unset => whatever `http.client` allows (its
  own 64 KiB-per-line and 100-header caps still apply at parse time). Header
  count/size violations are rejected with `431`, an oversized request line with
  `414`. Header injection (CR/LF in response headers) is rejected
  unconditionally in `send_header`.

Still **accepted, documented concerns** (not changed here): the built-in
console logger's unbounded queue (`config['logging']['to_stdout']`, default on —
its worker drains it, so only a slow/stalled console consumer can grow it), and
the lack of `Host` validation / DNS-rebinding protection when bound to
`0.0.0.0` (the default binds `localhost`, which largely neutralises it). Event
emission is now opt-in via `config['logging']['to_event_queue']` (default off).


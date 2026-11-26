# Roadmap

## Review for security concerns

Plan

I've completed a full read of the webserve engine, the request/body readers, routing, asset serving, and the app entry point, and confirmed the runtime attack surface (no dangerous sinks reachable). Here's the assessment.

### Bottom line up front

The good news: __there is essentially no remote-code-execution, data-theft, or privilege-escalation surface.__ Every page/asset is static and embedded in the bundle; request handling never reaches `eval`/`exec`/`subprocess`/`os.system`/`pickle`/`yaml.load`, never writes to the filesystem, and never touches a database. So even without Docker, "something going wrong" realistically means __availability (DoS) and minor information disclosure__, not "the box is owned." Running as a normal user caps the blast radius at that user's own process/resources.

The bad news: the self-written engine has __several concrete, same-layer DoS bugs__, and a couple of them are not things a reverse proxy alone will reliably paper over (especially the chunked-body one).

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

### If you'd like, I can plan the code-level hardening

The minimal, low-risk fixes inside webserve (each small and self-contained):

1. Set a socket/read __timeout__ on the handler (kills slowloris at the source).
2. __Cap `Content-Length`__ and reject oversized/negative/non-numeric values early (413 instead of 503).
3. Make `HTTPBodyChunkedReader._drain_remaining()` read in __fixed-size chunks__ like the limited reader does (fixes the OOM).
4. __Stop reflecting `str(e)`__ to clients — log it server-side, return a generic 500 (and always set `Content-Type` on 404/403/500).
5. Reject __conflicting `Transfer-Encoding`/`Content-Length`__ and duplicate `Content-Length`.

Want me to write these up as an implementation plan (with the exact files/lines to change)? If so, toggle to

Act Mode (⌘⇧A) when you're ready and I'll implement them — I've stayed in analysis-only mode since you asked for an assessment rather than changes.

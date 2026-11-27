"""Security-related validation helpers for webserve.

These are the guards that the request handler runs before reading a request
body: the unconditional CR/LF header-injection check, and the request-envelope
validation (configurable size limits + the always-on request-smuggling guards).
"""

from .common_defs import (
    ErrorWebserveInternalError,
    ErrorWebserveHttpDenial,
)


def _assert_no_header_injection(name, value):
    """Reject CR/LF in a response header name or value (unconditional guard).

    Input:
    - name: the header field name.
    - value: the header field value.

    Output:
    - None (raises on a violation).

    Raises:
    - ErrorWebserveInternalError if the name or value contains CR or LF, which would
      let a handler inject extra headers (or split the response).
    """
    for part in (name, value):
        text = f'{part}'
        if '\r' in text or '\n' in text:
            raise ErrorWebserveInternalError(
                f'Webserve: header contains CR/LF (header injection): {text!r}'
            )


def _validate_request(raw_requestline, headers, security_config):
    """Reject an oversized/malformed request envelope before the body is read.

    Input:
    - raw_requestline (bytes): the raw request line as read (including CRLF).
    - headers (http.client.HTTPMessage): the parsed request headers.
    - security_config (dict): the resolved ``config['security']`` settings.

    Output:
    - None (raises on a violation).

    Raises:
    - ErrorWebserveHttpDenial (``status_code=414``) if the request line exceeds
      ``max_request_line_size``.
    - ErrorWebserveHttpDenial (``status_code=431``) if the header count / a
      single header / the whole header section exceeds ``max_num_headers`` /
      ``max_header_size`` / ``max_headers_size``.
    - ErrorWebserveHttpDenial (``status_code=400``) on a Content-Length /
      Transfer-Encoding smuggling violation.

    These are not control-flow responses — the request was interrupted before
    its logical end, so they are raised as errors (see `ErrorWebserveHttpDenial`).

    Configurable limits (default unset = unlimited):
    - ``max_request_line_size`` — raw request line bytes (incl. CRLF).
    - ``max_num_headers`` — number of header fields.
    - ``max_header_size`` — a single header field's ``Name: value`` line.
    - ``max_headers_size`` — the whole header section (sum of header lines plus
      their CRLF terminators).

    Unconditional (always-on) request-smuggling guards:
    - conflicting multiple Content-Length values, a non-integer/negative
      Content-Length, Transfer-Encoding together with Content-Length, and any
      Transfer-Encoding other than ``chunked`` are all rejected.
    """
    max_request_line_size = security_config['max_request_line_size']
    if max_request_line_size is not None and len(raw_requestline) > max_request_line_size:
        raise ErrorWebserveHttpDenial(f'Request line too long (max {max_request_line_size} bytes)', status_code=414)

    max_num_headers = security_config['max_num_headers']
    if max_num_headers is not None and len(headers) > max_num_headers:
        raise ErrorWebserveHttpDenial(f'Too many headers (max {max_num_headers})', status_code=431)

    max_header_size = security_config['max_header_size']
    max_headers_size = security_config['max_headers_size']
    if max_header_size is not None or max_headers_size is not None:
        total = 0
        for name, value in headers.items():
            line_len = len(f'{name}: {value}')
            if max_header_size is not None and line_len > max_header_size:
                raise ErrorWebserveHttpDenial(f'Header too large (max {max_header_size} characters): {name}', status_code=431)
            total += line_len + 2  # CRLF terminator per line
        if max_headers_size is not None and total > max_headers_size:
            raise ErrorWebserveHttpDenial(f'Header section too large (max {max_headers_size} characters)', status_code=431)

    content_lengths = headers.get_all('Content-Length')
    transfer_encodings = headers.get_all('Transfer-Encoding') or []

    if transfer_encodings:
        unsupported = [t for t in transfer_encodings if (t or '').strip().lower() != 'chunked']
        if unsupported:
            raise ErrorWebserveHttpDenial('Unsupported Transfer-Encoding (only "chunked" is supported)', status_code=400)
        if content_lengths:
            raise ErrorWebserveHttpDenial('Transfer-Encoding and Content-Length are mutually exclusive', status_code=400)

    if content_lengths:
        values = [v.strip() for v in content_lengths]
        if len(set(values)) > 1:
            raise ErrorWebserveHttpDenial('Conflicting Content-Length headers', status_code=400)
        try:
            length = int(values[0])
        except ValueError:
            raise ErrorWebserveHttpDenial(f'Invalid Content-Length: {values[0]!r}', status_code=400) from None
        if length < 0:
            raise ErrorWebserveHttpDenial(f'Invalid Content-Length (negative): {values[0]!r}', status_code=400)

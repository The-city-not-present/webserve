from typing import BinaryIO
from collections.abc import Iterable, Callable # for type annotations
from dataclasses import dataclass, field # for type annotations


class ErrorWebserveBaseExceptionClass(Exception):
    """Common predecessor for exception classes here"""

class ErrorWebserveInternalError(ErrorWebserveBaseExceptionClass):
    """For webserve-internal errors (bad config, header injection, ...)."""

class ErrorWebserveHandlerCarriedError(ErrorWebserveBaseExceptionClass):
    """For errors — carries an exception thrown within an endpoint handler."""

class ErrorWebserveHttpDenial(ErrorWebserveBaseExceptionClass):
    """For errors raised from http constraints/security - too long headers, and similar.

    These are not control-flow responses: the request was interrupted before it
    reached its logical end, so they are treated as errors (subject to the
    `config['error']` delivery switches). They carry a ``status_code`` so the
    error path can answer with the right HTTP code instead of the generic 503.
    """

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code

class HTTP404(ErrorWebserveBaseExceptionClass):
    """For HTTP 404"""

class HTTP403(ErrorWebserveBaseExceptionClass):
    """For HTTP 403"""

class HTTP400(ErrorWebserveBaseExceptionClass):
    """For HTTP 400 Bad Request (a malformed/ambiguous request, e.g. conflicting
    Content-Length or an unsupported Transfer-Encoding)."""

class HTTP413(ErrorWebserveBaseExceptionClass):
    """For HTTP 413 Payload Too Large (request exceeded a configured size limit)."""

class HTTP414(ErrorWebserveBaseExceptionClass):
    """For HTTP 414 URI Too Long (request line exceeded a configured size limit)."""

class HTTP431(ErrorWebserveBaseExceptionClass):
    """For HTTP 431 Request Header Fields Too Large (header count/size limit exceeded)."""



@dataclass
class WebResponse:
    status_code: int
    content_type: str
    body: str | bytes | bytearray | BinaryIO | Iterable[bytes|bytearray]
    headers: list[tuple[str,str]]
    # cookies # can be passed in headers, no need for separate field
    is_binary: bool = False
    is_done: bool = False
    body_text_encoding: str = field(default='utf-8') # 'ascii'
    is_stream: bool = False
    options: dict | None = None
    
    def has_header(self,name: str) -> bool:
        def is_empty(n):
            if n is None:
                return True
            elif isinstance(n,(int,float,bool,)):
                return False
            elif isinstance(n,str):
                return len(n.strip())>0
            else:
                return not not n
        def as_str(n):
            return '' if is_empty(n) else f'{n}'
        header_names_norm = [ as_str(h[0]).strip().lower() for h in (self.headers or []) ]
        name_norm = name.strip().lower()
        return name_norm in header_names_norm
    
    @classmethod
    def coerce(cls, obj):
        return cls(**vars(obj))



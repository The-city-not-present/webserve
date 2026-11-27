# Roadmap

## Review for security concerns

See roadmap-security.md here (implemented mitigations are listed at its bottom).

## Security restrictions (config)

Most security concerns are now enforceable through the optional
`config['security']` bucket — `max_timeout`, `max_chunk_size`,
`max_request_body_length`, `max_num_headers`, `max_request_line_size`,
`max_header_size`, `max_headers_size`. All numeric limits default to unset
(unlimited), so a caller that sets nothing keeps the previous permissive
behavior. See `maintenance-log.md` for the full entry.

## Error delivery (config)

Whether an exception message is delivered in the 503 response body is controlled
by the optional `config['error']` bucket — `show_handler_errors` (default
`True`, an exception inside an endpoint handler), `show_any_errors` (default
`True`, webserve's own exceptions; also the master switch for handler errors),
and `show_errors_full_stacktrace` (default `False`, deliver the full traceback
instead of `str(exception)`). The 404/403/400/413/414/431 status-code exceptions
are control flow, not errors — their harmless message is always delivered.
Webserve's own interruptions (security denials) raise `ErrorWebserveHttpDenial`
carrying a `status_code`; those go through the error path and the carried
`status_code` is used as the HTTP status instead of 503.
See `maintenance-log.md` for the full entry.

## Logging (config)

The single `logging_enabled` switch is replaced by the optional
`config['logging']` bucket — `to_stdout` (default `True`, the built-in console
logger) and `to_event_queue` (default `False`, emit structured events). ⚠ When
`to_event_queue` is enabled, the event queue must be consumed by the
subscribers, otherwise memory grows without bound. See `maintenance-log.md` for
the full entry.

## Known concerns

Known concerns (accepted, not mitigated here):

- __No `Host` validation / DNS-rebinding protection__ if bound to `0.0.0.0`. Default binds `localhost`, which largely neutralizes this.
- __Unbounded log queue__ — emitted events, specifically on full network logging - please make sure it is drained with same pace as filled.

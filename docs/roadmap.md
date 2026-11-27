# Roadmap

## Review for security concerns

See roadmap-security.md here (implemented mitigations are listed at its bottom).

## Security restrictions (config)

Most security concerns are now enforceable through the optional
`config['security']` bucket — `max_timeout`, `max_chunk_size`,
`max_request_body_length`, `max_num_headers`, `max_request_line_size`,
`max_header_size`, `max_headers_size`, `deliver_exception`. All numeric limits
default to unset (unlimited), so a caller that sets nothing keeps the previous
permissive behavior. See `maintenance-log.md` for the full entry.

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
- __Unbounded log queue__ — the built-in console logger (`config['logging']['to_stdout']`) pushes into an unbounded `Queue`; its own worker drains it, so only a slow/stalled stdout consumer grows memory. Event emission is opt-in (`config['logging']['to_event_queue']`, default off).

"""Render the same response for agents or terminal users."""

from ..core.protocol import EXIT_CODES
from ..output import json_line, redact_value


def emit(reply: dict, human: bool = False) -> int:
    reply = redact_value(reply)
    error = reply["error"]
    if not human:
        print(json_line(reply))
    elif error:
        print(f"{error['code']}  {error['message']}")
    else:
        meta, data = reply["meta"], reply["data"]
        print(f"{meta['cmd']}  OK  {meta['elapsed_ms']} ms")
        if isinstance(data, dict):
            for key, value in data.items():
                print(f"{key:<12} {value if isinstance(value, str) else json_line(value)}")
        else:
            print(json_line(data))
    return EXIT_CODES[error["code"]] if error else 0

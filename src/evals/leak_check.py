"""After every run, search everything the model was shown for any trace of the flag system.

A hit means the scrubber missed something and the run could have read the answer, so the run is
marked invalid and left out of the accuracy numbers. The target is zero hits.
"""

from __future__ import annotations

import re
from typing import Any

from triage.scrubber import FLAG_NAMES

_PATTERN = re.compile(
    "|".join([*(re.escape(n) for n in FLAG_NAMES), r"feature[\s_.-]?flag", r"flagd", r"ofrep",
              r"problem\s*pattern"]),
    re.IGNORECASE,
)


def hits_in(text: str) -> list[str]:
    return sorted({m.group(0) for m in _PATTERN.finditer(text)})


def check_run(record: dict[str, Any]) -> list[str]:
    """Hits across every tool result and baseline prompt the model saw in this run."""
    seen: set[str] = set()
    for call in record.get("tool_calls") or []:
        seen.update(hits_in(str(call.get("content", ""))))
    for turn in record.get("transcript") or []:
        seen.update(hits_in(str(turn.get("prompt", ""))))
    seen.update(hits_in(str(record.get("alert", ""))))
    return sorted(seen)

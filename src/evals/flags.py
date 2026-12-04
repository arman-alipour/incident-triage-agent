"""Turns demo faults on and off through the demo's own flag UI, then checks flagd really serves them.

Editing the flag file from the host is not reliable: on Docker Desktop for Mac, flagd's file
watcher inside the VM can miss changes made outside it, so a "fault" window can run with no fault.
The flag UI (flagd-ui) writes the file from inside the Docker network, exactly as when you click a
flag on its page, so the harness goes through its API. After each change it asks flagd itself, over
OFREP, which variant it now serves, and refuses to start a window until the fault is live.

Some flags switch through a targeting rule rather than their default variant (productCatalogFailure
fails only for one product). Like the flag UI, an `if` rule with three parts gets its "then"
variant set; every other flag gets its defaultVariant set.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

SCHEMA = "https://flagd.dev/schema/v0/flags.json"


class FlagError(Exception):
    pass


def _rule(flag: dict[str, Any]) -> list[Any] | None:
    rule = (flag.get("targeting") or {}).get("if")
    return rule if isinstance(rule, list) and len(rule) == 3 else None


def current_variant(flag: dict[str, Any]) -> str:
    rule = _rule(flag)
    return rule[1] if rule else flag.get("defaultVariant", "off")


def _apply(flag: dict[str, Any], variant: str) -> None:
    rule = _rule(flag)
    if rule:
        rule[1] = variant
    else:
        flag["defaultVariant"] = variant


def _context(flag: dict[str, Any]) -> dict[str, Any]:
    """Evaluation context that satisfies a simple {"==": [{"var": k}, v]} rule, so the check sees
    the "then" branch. Empty for flags without a rule."""
    rule = _rule(flag)
    condition = rule[0] if rule else None
    if isinstance(condition, dict) and isinstance(condition.get("=="), list):
        left, right = (condition["=="] + [None, None])[:2]
        if isinstance(left, dict) and "var" in left:
            return {left["var"]: right}
    return {}


class FlagController:
    def __init__(self, ui_url: str, flagd_url: str | None, client: httpx.Client | None = None,
                 timeout_s: float = 10.0):
        self.ui_url = ui_url.rstrip("/")
        self.flagd_url = flagd_url.rstrip("/") if flagd_url else None
        self.client = client or httpx.Client(timeout=timeout_s)
        self._original = self._read()

    def _read(self) -> dict[str, Any]:
        try:
            response = self.client.get(f"{self.ui_url}/api/read")
        except httpx.HTTPError as exc:
            raise FlagError(f"flag UI unreachable at {self.ui_url}: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise FlagError(f"flag UI returned HTTP {response.status_code} at {self.ui_url}/api/read")
        return response.json()["flags"]

    def _write(self, flags: dict[str, Any]) -> None:
        response = self.client.post(f"{self.ui_url}/api/write",
                                    json={"data": {"$schema": SCHEMA, "flags": flags}})
        if response.status_code != 200:
            raise FlagError(f"flag UI returned HTTP {response.status_code} on write")

    def validate(self, flag: str, variant: str) -> None:
        flags = self._read()
        if flag not in flags:
            raise FlagError(f"unknown flag {flag!r}; the demo defines: {', '.join(sorted(flags))}")
        variants = flags[flag].get("variants", {})
        if variant not in variants:
            raise FlagError(f"flag {flag} has no variant {variant!r}; it has {sorted(variants)}")

    def set(self, flag: str, variant: str) -> None:
        self.validate(flag, variant)
        flags = self._read()
        _apply(flags[flag], variant)
        self._write(flags)

    def reset(self) -> None:
        """Every flag back to "off"."""
        flags = self._read()
        for name, flag in flags.items():
            if "off" not in flag.get("variants", {}):
                raise FlagError(f"flag {name} has no 'off' variant")
            _apply(flag, "off")
        self._write(flags)

    def active(self) -> dict[str, str]:
        return {name: current_variant(f) for name, f in self._read().items()
                if current_variant(f) != "off"}

    def restore(self) -> None:
        """Put every flag back the way it was before the harness started."""
        self._write(self._original)

    def served_variant(self, flag: str) -> str | None:
        """The variant flagd evaluates right now, asked over OFREP. None if flagd can't be reached."""
        if not self.flagd_url:
            return None
        context = _context(self._read().get(flag, {}))
        try:
            response = self.client.post(f"{self.flagd_url}/ofrep/v1/evaluate/flags/{flag}",
                                        json={"context": context})
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        return response.json().get("variant")

    def wait_until_served(self, flag: str, variant: str, timeout_s: float = 60.0,
                          poll_s: float = 2.0) -> bool | None:
        """True once flagd serves the variant, False on timeout, None if flagd can't be checked."""
        if not self.flagd_url:
            return None
        deadline = time.monotonic() + timeout_s
        while True:
            if self.served_variant(flag) == variant:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_s)

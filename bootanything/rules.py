"""One-time starts: "the next time this computer starts, start X once".

X is a system of the catalog, an image, or the computer's own disk. The menu carries it out with a
countdown that a key press stops.

A one-time start counts as used the moment Boot-Anything sends that computer the menu with the countdown.
Whatever happens next, whether the system starts, somebody presses a key or the power goes off, the
next menu is the normal one. That is what keeps it from becoming a loop: a system that restarts the
computer, or a disk that does not start and hands back to network boot, never sees it twice. A one-time
start that is never used ends by itself after VALID_S, so that a forgotten one cannot surprise anybody
weeks later.
"""

from __future__ import annotations

import enum
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .catalog import BY_ID
from .settings import IMAGE_PREFIX, START_FROM_DISK

log = logging.getLogger(__name__)

COUNTDOWN_S = 10
VALID_S = 24 * 3600
MAX_STARTS = 200
"""Waiting and used one-time starts kept, the oldest used ones going first."""
USED_SHOWN_S = 24 * 3600
"""How long the dashboard still shows a used one-time start."""
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
IMAGE_ID = re.compile(r"[0-9a-f]{1,32}")


class StartError(ValueError):
    """A one-time start that cannot be planned. The message says what to do."""


class TargetKind(enum.Enum):
    SYSTEM = "system"
    IMAGE = "image"
    DISK = "disk"


@dataclass(frozen=True)
class Target:
    kind: TargetKind
    id: str = ""
    """The system's id in the catalog or the image's id; empty for the disk."""

    @classmethod
    def parse(cls, text: str) -> Target:
        """Read the website's value, which is written like Settings.autostart."""
        if text == START_FROM_DISK:
            return cls(TargetKind.DISK)
        if text.startswith(IMAGE_PREFIX) and IMAGE_ID.fullmatch(text[len(IMAGE_PREFIX):]):
            return cls(TargetKind.IMAGE, text[len(IMAGE_PREFIX):])
        if text in BY_ID:
            return cls(TargetKind.SYSTEM, text)
        raise StartError("Choose a system, an image or the computer's own disk.")

    @property
    def autostart(self) -> str:
        """The same value as Settings.autostart, so the menu picks the item the same way."""
        if self.kind is TargetKind.DISK:
            return START_FROM_DISK
        if self.kind is TargetKind.IMAGE:
            return f"{IMAGE_PREFIX}{self.id}"
        return self.id


class State(enum.Enum):
    WAITING = "waiting"
    USED = "used"
    """The menu with the countdown went to the computer."""
    EXPIRED = "expired"


@dataclass(frozen=True)
class OneTimeStart:
    mac: str
    target: Target
    created_at: float
    """Wall-clock time, like the other times here."""
    expires_at: float
    countdown_s: int = COUNTDOWN_S
    used_at: float | None = None

    def state(self, now: float) -> State:
        if self.used_at is not None:
            return State.USED
        return State.EXPIRED if now >= self.expires_at else State.WAITING


def _to_json(start: OneTimeStart) -> dict[str, Any]:
    return {"mac": start.mac, "target": start.target.autostart, "created_at": start.created_at,
            "expires_at": start.expires_at, "countdown_s": start.countdown_s, "used_at": start.used_at}


def _from_json(value: dict[str, Any]) -> OneTimeStart:
    if not MAC.fullmatch(str(value["mac"])):
        raise ValueError(f"not a network address: {value['mac']!r}")
    used_at = value.get("used_at")
    return OneTimeStart(
        mac=value["mac"], target=Target.parse(str(value["target"])), created_at=float(value["created_at"]),
        expires_at=float(value["expires_at"]), countdown_s=int(value["countdown_s"]),
        used_at=None if used_at is None else float(used_at))


class OneTimeStarts:
    """At most one one-time start per computer, kept in a JSON file so that a restart of Boot-Anything keeps them."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._by_mac = self._load()

    def _load(self) -> dict[str, OneTimeStart]:
        try:
            values = json.loads(self._path.read_text())
            return {start.mac: start for start in map(_from_json, values)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, StartError) as error:
            log.warning("Ignoring the one-time starts in %s: %s", self._path, error)
            return {}

    def _save(self) -> None:
        new = self._path.with_suffix(".new")
        new.write_text(json.dumps([_to_json(start) for start in self._by_mac.values()], indent=1))
        os.replace(new, self._path)

    def plan(self, mac: str, target: Target, countdown_s: int = COUNTDOWN_S) -> OneTimeStart:
        """Start `target` once at this computer's next start, replacing what was planned for it before."""
        if not MAC.fullmatch(mac):
            raise StartError("Choose a computer from the dashboard.")
        if not 3 <= countdown_s <= 600:
            raise StartError("Wait between 3 and 600 seconds before the start.")
        now = self._clock()
        start = OneTimeStart(mac, target, now, now + VALID_S, countdown_s)
        with self._lock:
            self._by_mac.pop(mac, None)
            self._by_mac[mac] = start
            self._forget_old(now)
            self._save()
        log.info("Next start of %s: %s, once", mac, target.autostart)
        return start

    def cancel(self, mac: str) -> None:
        with self._lock:
            if self._by_mac.pop(mac, None):
                self._save()

    def take(self, mac: str) -> OneTimeStart | None:
        """The one-time start for the menu that is about to go to this computer, which uses it up."""
        now = self._clock()
        with self._lock:
            start = self._by_mac.get(mac)
            if start is None or start.state(now) is not State.WAITING:
                return None
            used = replace(start, used_at=now)
            self._by_mac[mac] = used
            self._save()
        log.info("Starting %s on %s once, after %d seconds", start.target.autostart, mac, start.countdown_s)
        return used

    def _forget_old(self, now: float) -> None:
        """Drop used and expired ones the dashboard no longer shows, then the oldest if there are too many."""
        for mac, start in list(self._by_mac.items()):
            if start.state(now) is not State.WAITING and now - (start.used_at or start.expires_at) > USED_SHOWN_S:
                del self._by_mac[mac]
        while len(self._by_mac) > MAX_STARTS:
            del self._by_mac[min(self._by_mac, key=lambda mac: self._by_mac[mac].created_at)]

    def list(self) -> list[dict[str, Any]]:
        """For the dashboard: each computer's one-time start and what became of it."""
        now = self._clock()
        with self._lock:
            return [{**_to_json(start), "state": start.state(now).value} for start in self._by_mac.values()
                    if start.state(now) is State.WAITING or now - (start.used_at or start.expires_at) <= USED_SHOWN_S]

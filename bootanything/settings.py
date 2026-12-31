"""What the setup website asks for, checked and stored as JSON."""

from __future__ import annotations

import enum
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .catalog import BY_ID

START_FROM_DISK = "disk"
IMAGE_PREFIX = "image:"
MAX_CUSTOM_SYSTEMS = 9
"""More rows than this do not fit on one page of the graphical menu."""
MAX_AUTOSTART_S = 600
SSH_KEY = re.compile(r"(ssh-(ed25519|rsa)|ecdsa-sha2-\S+|sk-\S+@openssh\.com) [A-Za-z0-9+/=]+( .*)?")
# iPXE would treat these words as the end of a command.
IPXE_SEPARATORS = {"||", "&&", ";"}


class SettingsError(ValueError):
    """A setting that cannot be used, with the form field it belongs to."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class CustomSystem:
    label: str
    kernel: str
    initrd: str = ""
    args: str = ""


class BootMethod(str, enum.Enum):
    PXE = "pxe"
    HTTP = "http"


@dataclass(frozen=True)
class Settings:
    interface: str
    router: str | None
    """The router seen at setup. Boot-Anything stays silent on any other network."""
    systems: tuple[str, ...]
    password: str
    show_password: bool = True
    ssh_keys: tuple[str, ...] = ()
    autostart: str | None = None
    """A system id, START_FROM_DISK, IMAGE_PREFIX and the id of an image, or None to wait for a choice."""
    autostart_s: int = 15
    custom: tuple[CustomSystem, ...] = ()
    secure_boot: bool = False
    """Start UEFI computers with iPXE's officially signed files, so that Secure Boot can stay on."""
    boot_method: BootMethod = BootMethod.PXE


def _check_text(field: str, name: str, value: Any, limit: int, required: bool = True) -> str:
    """Text that is safe inside one line of an iPXE script."""
    text = value.strip() if isinstance(value, str) else ""
    if not text and required:
        raise SettingsError(field, f"Enter {name}.")
    if len(text) > limit:
        raise SettingsError(field, f"Use at most {limit} characters for {name}.")
    if not all(" " <= character <= "~" for character in text):
        raise SettingsError(field, f"Use only plain letters, digits and symbols for {name}.")
    words = text.split()
    if "${" in text or IPXE_SEPARATORS & set(words) or any(word.startswith("#") for word in words):
        raise SettingsError(field, f"iPXE cannot use ${{, ||, &&, ; or # in {name}.")
    return text


def _check_url(field: str, name: str, value: Any, required: bool) -> str:
    text = _check_text(field, name, value, 1000, required)
    if text and (urlsplit(text).scheme not in ("http", "https") or not urlsplit(text).netloc or " " in text):
        raise SettingsError(field, f"Enter {name} that starts with http:// or https://.")
    return text


def _parse_custom(values: Any) -> tuple[CustomSystem, ...]:
    if not isinstance(values, list) or len(values) > MAX_CUSTOM_SYSTEMS:
        raise SettingsError("custom", f"Add at most {MAX_CUSTOM_SYSTEMS} systems of your own.")
    return tuple(
        CustomSystem(
            label=_check_text("custom", "a name for your system", value.get("label"), 30),
            kernel=_check_url("custom", "a kernel address", value.get("kernel"), required=True),
            initrd=_check_url("custom", "an initrd address", value.get("initrd"), required=False),
            args=_check_text("custom", "the kernel options", value.get("args"), 1000, required=False),
        )
        for value in values
    )


def _parse_ssh_keys(value: Any) -> tuple[str, ...]:
    lines = value.splitlines() if isinstance(value, str) else (value or [])
    keys = tuple(line.strip() for line in lines if line.strip())
    for key in keys:
        if "PRIVATE KEY" in key:
            raise SettingsError("ssh_keys", "That is a private key. Paste the public one, which ends in .pub.")
        if not SSH_KEY.fullmatch(key):
            raise SettingsError("ssh_keys", "Paste public keys that start with ssh-ed25519 or ssh-rsa, one per line.")
    return keys


def parse(values: dict[str, Any]) -> Settings:
    """Check settings that came from the website or the settings file."""
    interface = values.get("interface")
    if not isinstance(interface, str) or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,32}", interface):
        raise SettingsError("interface", "Choose a network.")

    try:
        boot_method = BootMethod(values.get("boot_method", BootMethod.PXE))
    except ValueError as error:
        raise SettingsError("boot_method", "Choose how PCs find Boot-Anything.") from error
    if boot_method is BootMethod.HTTP and values.get("secure_boot"):
        raise SettingsError("boot_method", "To use Secure Boot, choose “Answer PCs by itself”.")

    chosen = values.get("systems") or []
    unknown = [s for s in chosen if s not in BY_ID]
    if unknown:
        raise SettingsError("systems", f"Boot-Anything does not know these systems: {', '.join(map(str, unknown))}.")
    custom = _parse_custom(values.get("custom") or [])
    if not chosen and not custom:
        raise SettingsError("systems", "Choose at least one system.")

    password = values.get("password")
    if not isinstance(password, str) or not re.fullmatch(r"[!-~]{4,64}", password):
        raise SettingsError("password", "Use 4 to 64 letters, digits or symbols, without spaces.")
    if values.get("show_password", True):
        _check_text("password", "a password that the boot menu can show", password, 64)

    autostart = values.get("autostart") or None
    is_image = isinstance(autostart, str) and re.fullmatch(IMAGE_PREFIX + "[0-9a-f]+", autostart)
    if autostart not in (None, START_FROM_DISK) and autostart not in chosen and not is_image:
        raise SettingsError("autostart", "Only a system that you chose can start by itself.")
    autostart_s = values.get("autostart_s", 15)
    if not isinstance(autostart_s, int) or not 3 <= autostart_s <= MAX_AUTOSTART_S:
        raise SettingsError("autostart_s", f"Wait between 3 and {MAX_AUTOSTART_S} seconds.")

    return Settings(
        interface=interface,
        router=values.get("router") or None,
        systems=tuple(system_id for system_id in BY_ID if system_id in chosen),
        password=password,
        show_password=bool(values.get("show_password", True)),
        ssh_keys=_parse_ssh_keys(values.get("ssh_keys")),
        autostart=autostart,
        autostart_s=autostart_s,
        custom=custom,
        secure_boot=bool(values.get("secure_boot", False)),
        boot_method=boot_method,
    )


def load(path: Path) -> Settings | None:
    """The saved settings, or None before the first setup."""
    if not path.exists():
        return None
    return parse(json.loads(path.read_text()))


def save(path: Path, settings: Settings) -> None:
    """Replace the file in one step. It holds the password, so only its owner may read it."""
    new = path.with_suffix(".new")
    descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        json.dump(asdict(settings), file, indent=2)
    new.replace(path)

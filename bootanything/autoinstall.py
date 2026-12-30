"""Automatic installs: rules that install Ubuntu, Debian or Fedora on matching computers, unattended.

A rule matches computers by maker, model, serial number or network address, with * and ? as
wildcards, and the first enabled rule that matches wins. It names the system, the disk to install on,
and a few settings from which Boot-Anything writes the installer's answer file: cloud-init autoinstall for
Ubuntu, preseed for Debian, kickstart for Fedora.

Erasing a disk is the risk, so:

- A new rule is off until somebody turns it on, and a rule must name at least one thing to match, so
  that it never applies to every computer.
- The menu says plainly which disk it erases, and counts down for COUNTDOWN_S seconds; a key stops it.
- The disk is picked by a stated rule (DiskChoice), and the install is refused when that is ambiguous.
- A computer whose internal disks are not all empty is refused unless the rule allows it. Empty means
  no partitions and only zeros at the start.
- Both checks run twice: on the hardware report before the menu offers the install, and again in the
  installer, by CHECK_SCRIPT, before anything is written. The installer's check counts, because it sees
  the disks as Linux does; it is also the only check for computers without a hardware report.
- A computer gets one automatic install. It counts as started when the installer fetches its answer
  file, and from then on the computer gets the normal menu until somebody resets it on the dashboard.
  An install that was offered MAX_OFFERS times and never started is not offered again either.
- The answer files are readable by every computer on the network, like all boot files. They hold the
  password only as a salted SHA-512 crypt hash, never the password itself.

The installer reports back to /boot/from/MAC/autoinstall/status. Anybody on the network can call it,
but it can only stop an install, never start one.

Windows is not covered: its unattended setup needs an answer file in the setup image, and the
Windows images under Desktops already cover installing it on many computers.
"""

from __future__ import annotations

import base64
import enum
import fnmatch
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from .catalog import BY_ID
from .hardware import Content, Disk, Entry, Report
from .settings import SSH_KEY, SettingsError

log = logging.getLogger(__name__)

COUNTDOWN_S = 30
"""Longer than other automatic starts, because this one erases a disk."""
MAX_OFFERS = 2
MAX_RULES = 20
MAX_COMPUTERS = 500
REPORT_FRESH_S = 300
"""A hardware report older than this is from an earlier start, and says nothing about the disks now."""
ANSWER_WINDOW_S = 6 * 3600
"""How long after it started an installer may still fetch its answer files."""
HASH_ROUNDS = 100_000
MENU_PAGE = "Automatic"

RULE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,39}")
TEXT_PATTERN = re.compile(r"[^\[\]$#;&|`'\"\\]{1,64}")
"""Maker, model and serial patterns: no characters that iPXE, YAML or a shell would treat specially."""
MAC_PATTERN = re.compile(r"[0-9a-f:*?]{1,17}")
SERIAL_PATTERN = re.compile(r"[A-Za-z0-9._*?-]{1,40}")
LOCALE = re.compile(r"([a-z]{2,3}_[A-Z]{2})(\.UTF-8)?")
KEYBOARD = re.compile(r"[a-z]{2,3}")
TIMEZONE = re.compile(r"UTC|[A-Z][A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2}")
USER_NAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,62}")
PASSWORD_HASH = re.compile(r"\$(6|5|y)\$[./A-Za-z0-9$=,]{8,200}")
KEY_COMMENT = re.compile(r"[A-Za-z0-9@._-]{1,64}")
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
IPXE_UNSAFE = re.compile(r"[^A-Za-z0-9 ._:/()+,-]")
CRYPT_ALPHABET = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
SHA512_ORDER = (
    (0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
    (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
    (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41),
)


class RuleError(SettingsError):
    """A rule that cannot be saved, with the form field it belongs to."""


class Distribution(enum.Enum):
    UBUNTU = "ubuntu"
    DEBIAN = "debian"
    FEDORA = "fedora"

    @property
    def system_id(self) -> str:
        """The installer in the catalog, whose kernel and initrd the install starts."""
        return f"{self.value}-install"

    @property
    def label(self) -> str:
        return BY_ID[self.system_id].label


class DiskChoice(enum.Enum):
    """How the disk to install on is picked among the internal disks. Anything unclear is refused."""

    ONLY = "only"
    """The computer must have exactly one internal disk."""
    LARGEST = "largest"
    SMALLEST = "smallest"
    SERIAL = "serial"
    """The one disk whose serial number matches the rule's pattern."""


class Progress(enum.Enum):
    OFFERED = "offered"
    """The menu offered the install with its countdown."""
    STARTED = "started"
    """The installer fetched its answer file."""
    FINISHED = "finished"
    REFUSED = "refused"
    """The installer's own check refused."""
    GAVE_UP = "gave_up"
    """Offered MAX_OFFERS times and never started."""


REFUSALS = {
    "no-disk": "The installer found no internal disk.",
    "several-disks": "The installer found more than one internal disk, and the rule needs exactly one.",
    "same-size": "The installer found disks of the same size, so the largest or smallest one is not clear.",
    "serial": "The installer did not find exactly one disk with the rule's serial number.",
    "not-empty": "The installer found a disk that is not empty, and the rule does not allow erasing a computer "
                 "that already has a system or data.",
}


class Refusal(Exception):
    """Why a computer does not get the automatic install that matches it. The message is for the dashboard."""


# Passwords


def _crypt_base64(digest: bytes) -> str:
    text = ""
    for first, second, third in SHA512_ORDER:
        value = (digest[first] << 16) | (digest[second] << 8) | digest[third]
        text += "".join(CRYPT_ALPHABET[(value >> (6 * i)) & 63] for i in range(4))
    return text + "".join(CRYPT_ALPHABET[(digest[63] >> (6 * i)) & 63] for i in range(2))


def _repeat(digest: bytes, length: int) -> bytes:
    return (digest * (length // len(digest) + 1))[:length]


def sha512_crypt(password: str, salt: str, rounds: int = 5000) -> str:
    """The SHA-512 crypt hash ($6$) that Linux keeps in /etc/shadow, as specified by Ulrich Drepper."""
    key, salt_bytes = password.encode(), salt[:16].encode()
    alternate = hashlib.sha512(key + salt_bytes + key).digest()
    intermediate = hashlib.sha512(key + salt_bytes + _repeat(alternate, len(key)))
    length = len(key)
    while length:
        intermediate.update(alternate if length & 1 else key)
        length >>= 1
    result = intermediate.digest()
    key_bytes = _repeat(hashlib.sha512(key * len(key)).digest(), len(key))
    salt_sequence = _repeat(hashlib.sha512(salt_bytes * (16 + result[0])).digest(), len(salt_bytes))
    for round_number in range(rounds):
        step = hashlib.sha512(key_bytes if round_number & 1 else result)
        if round_number % 3:
            step.update(salt_sequence)
        if round_number % 7:
            step.update(key_bytes)
        step.update(result if round_number & 1 else key_bytes)
        result = step.digest()
    prefix = "$6$" if rounds == 5000 else f"$6$rounds={rounds}$"
    return f"{prefix}{salt[:16]}${_crypt_base64(result)}"


def hash_password(password: str) -> str:
    """A new salted hash, so that the answer files never hold the password."""
    salt = "".join(secrets.choice(CRYPT_ALPHABET) for _ in range(16))
    return sha512_crypt(password, salt, HASH_ROUNDS)


# Rules


@dataclass(frozen=True)
class Match:
    """What a computer must look like; "*" matches anything."""

    maker: str = "*"
    model: str = "*"
    serial: str = "*"
    mac: str = "*"

    def needs_report(self) -> bool:
        return (self.maker, self.model, self.serial) != ("*", "*", "*")

    def matches(self, mac: str, report: Report | None) -> bool:
        system = report.system if report else None
        if self.needs_report() and system is None:
            return False
        values = ((self.mac, mac), (self.maker, system.maker if system else ""),
                  (self.model, system.model if system else ""), (self.serial, system.serial if system else ""))
        return all(fnmatch.fnmatchcase(value.lower(), pattern.lower()) for pattern, value in values)

    def may_match(self, mac: str, report: Report | None) -> bool:
        """Like matches(), but a computer without a report may be any maker, model and serial number."""
        if report is None:
            return fnmatch.fnmatchcase(mac, self.mac.lower())
        return self.matches(mac, report)


@dataclass(frozen=True)
class Answers:
    """The few settings from which the answer files are written."""

    user_name: str
    password_hash: str
    locale: str = "en_US.UTF-8"
    keyboard: str = "us"
    timezone: str = "UTC"
    ssh_keys: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    match: Match
    distribution: Distribution
    disk: DiskChoice
    answers: Answers
    is_enabled: bool = False
    disk_serial: str = ""
    """The pattern for DiskChoice.SERIAL."""
    may_erase_existing: bool = False
    """Also install on computers whose disks are not empty. Only the chosen disk is erased."""


def _text(values: dict[str, Any], key: str, default: str = "") -> str:
    value = values.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _checked(pattern: re.Pattern[str], value: str, field_name: str, message: str) -> str:
    if not pattern.fullmatch(value):
        raise RuleError(field_name, message)
    return value


def _parse_match(values: dict[str, Any]) -> Match:
    match = Match(*(_text(values, key, "*") or "*" for key in ("maker", "model", "serial")),
                  mac=(_text(values, "mac", "*") or "*").lower().replace("-", ":"))
    for key in ("maker", "model", "serial"):
        _checked(TEXT_PATTERN, getattr(match, key), key,
                 f"Use letters, digits, spaces, * and ? for the {key}, without quotes, $, #, ;, & or |.")
    _checked(MAC_PATTERN, match.mac, "mac", "Write the network address like 52:54:00:12:34:56; * and ? are wildcards.")
    if match == Match():
        raise RuleError("maker", "Name a maker, model, serial number or network address, so that the rule never "
                        "applies to every computer.")
    return match


def _parse_ssh_keys(value: Any) -> tuple[str, ...]:
    lines = value.splitlines() if isinstance(value, str) else (value or [])
    keys = []
    for line in (str(line).strip() for line in lines):
        if not line:
            continue
        if not SSH_KEY.fullmatch(line):
            raise RuleError("ssh_keys", "Paste public keys that start with ssh-ed25519 or ssh-rsa, one per line.")
        kind, data, *comment = line.split(maxsplit=2)
        # Comments go into shell commands and kickstart lines; keep only harmless ones.
        keys.append(" ".join([kind, data, *(c for c in comment if KEY_COMMENT.fullmatch(c))]))
    return tuple(keys)


def _parse_answers(values: dict[str, Any], previous: Answers | None) -> Answers:
    password, given_hash = _text(values, "password"), _text(values, "password_hash")
    if given_hash:
        password_hash = _checked(PASSWORD_HASH, given_hash, "password",
                                 "Paste a hash that starts with $6$, $5$ or $y$, or type a password instead.")
    elif password:
        if not 8 <= len(password) <= 128:
            raise RuleError("password", "Use a password of 8 to 128 characters.")
        password_hash = hash_password(password)
    elif previous:
        password_hash = previous.password_hash
    else:
        raise RuleError("password", "Choose a password for the user.")
    locale = LOCALE.fullmatch(_text(values, "locale", "en_US.UTF-8"))
    if not locale:
        raise RuleError("locale", "Write the language like en_US or de_DE.")
    packages = values.get("packages") or []
    if isinstance(packages, str):
        packages = packages.replace(",", " ").split()
    if len(packages) > 40 or not all(isinstance(p, str) and PACKAGE.fullmatch(p) for p in packages):
        raise RuleError("packages", "List at most 40 package names, such as htop or git, separated by spaces.")
    user_name = _checked(USER_NAME, _text(values, "user_name"), "user_name",
                         "Use a user name of small letters and digits that starts with a letter, such as alex.")
    if user_name == "root":
        raise RuleError("user_name", "Choose a user name other than root. The user can still use sudo.")
    return Answers(
        user_name=user_name,
        password_hash=password_hash,
        locale=f"{locale[1]}.UTF-8",
        keyboard=_checked(KEYBOARD, _text(values, "keyboard", "us"), "keyboard",
                          "Write the keyboard layout as two or three small letters, such as us, gb or de."),
        timezone=_checked(TIMEZONE, _text(values, "timezone", "UTC"), "timezone",
                          "Write the time zone like Europe/Berlin or America/New_York, or UTC."),
        ssh_keys=_parse_ssh_keys(values.get("ssh_keys")),
        packages=tuple(packages),
    )


def parse_rule(values: dict[str, Any], previous: Rule | None = None) -> Rule:
    """Check a rule from the website. A rule without a new password keeps the old hash."""
    name = _checked(RULE_NAME, _text(values, "name"), "name", "Give the rule a short name of letters and digits.")
    try:
        distribution = Distribution(values.get("distribution"))
        disk = DiskChoice(values.get("disk"))
    except ValueError as error:
        raise RuleError("distribution", "Choose Ubuntu, Debian or Fedora, and how to pick the disk.") from error
    disk_serial = _text(values, "disk_serial")
    if disk is DiskChoice.SERIAL:
        _checked(SERIAL_PATTERN, disk_serial, "disk_serial",
                 "Write the disk's serial number; * and ? are wildcards.")
    return Rule(
        id=previous.id if previous else secrets.token_hex(4),
        name=name,
        match=_parse_match(values),
        distribution=distribution,
        disk=disk,
        answers=_parse_answers(values, previous.answers if previous else None),
        # Changing what a rule does turns it off, so that nobody erases disks with a half-finished rule.
        is_enabled=False,
        disk_serial=disk_serial if disk is DiskChoice.SERIAL else "",
        may_erase_existing=bool(values.get("may_erase_existing", False)),
    )


def _rule_to_json(rule: Rule) -> dict[str, Any]:
    value = asdict(rule)
    value["distribution"], value["disk"] = rule.distribution.value, rule.disk.value
    return value


def _rule_from_json(value: dict[str, Any]) -> Rule:
    answers = dict(value["answers"])
    answers["ssh_keys"], answers["packages"] = tuple(answers["ssh_keys"]), tuple(answers["packages"])
    return Rule(
        id=str(value["id"]), name=str(value["name"]), match=Match(**value["match"]),
        distribution=Distribution(value["distribution"]), disk=DiskChoice(value["disk"]),
        answers=Answers(**answers), is_enabled=bool(value["is_enabled"]), disk_serial=str(value["disk_serial"]),
        may_erase_existing=bool(value["may_erase_existing"]))


# Picking the disk from a hardware report


def choose_disk(rule: Rule, report: Report) -> Disk:
    """The internal disk that the rule installs on. Raises Refusal when that is not clear or not allowed."""
    disks = report.internal_disks
    if not disks:
        raise Refusal("This computer has no internal disk, or its firmware did not show one.")
    if rule.disk is DiskChoice.ONLY:
        if len(disks) > 1:
            raise Refusal(f"This computer has {len(disks)} internal disks, and the rule needs exactly one.")
        chosen = disks[0]
    elif rule.disk is DiskChoice.SERIAL:
        matching = [d for d in disks if fnmatch.fnmatchcase(d.serial, rule.disk_serial)]
        if len(matching) != 1:
            raise Refusal(f"{len(matching)} disks have a serial number like {rule.disk_serial}; it must be one.")
        chosen = matching[0]
    else:
        sizes = sorted(disks, key=lambda d: d.size_bytes, reverse=rule.disk is DiskChoice.LARGEST)
        if len(sizes) > 1 and sizes[0].size_bytes == sizes[1].size_bytes:
            raise Refusal(f"Two disks have the same size, so the {rule.disk.value} one is not clear.")
        chosen = sizes[0]
    if not rule.may_erase_existing:
        for disk in disks:
            if disk.content in (Content.GPT, Content.MBR, Content.DATA):
                raise Refusal(f"{disk.describe()} is not empty. This computer may already have a system, and the "
                              "rule does not allow erasing it.")
    return chosen


# What the menu and the installer get


@dataclass(frozen=True)
class Plan:
    """An automatic install that the menu is about to offer to one computer."""

    rule: Rule
    mac: str
    disk: Disk | None
    """None without a hardware report; the installer then picks the disk by the rule."""

    @property
    def item_name(self) -> str:
        """The menu item's name; its first word is the icon."""
        return f"{self.rule.distribution.value}_autoinstall"

    @property
    def label(self) -> str:
        return f"Install {self.rule.distribution.label}"

    @property
    def disk_text(self) -> str:
        if self.disk is None:
            return f"The {self.rule.disk.value} internal disk"
        return _ipxe_text(self.disk.describe())

    @property
    def description(self) -> str:
        """Plain words for the menu, which state the risk."""
        return (f"Automatic install by the rule {self.rule.name}. It erases everything on {self.disk_text}. "
                "Press any key to stop it.")

    @property
    def facts(self) -> list[tuple[str, str]]:
        return [("Erases", self.disk_text), ("User", self.rule.answers.user_name),
                ("Loads from", "Internet")]

    def kernel_args(self) -> str:
        """Options for the installer's kernel; ${base} and ${netX/mac:hexhyp} are iPXE's."""
        answers = self.rule.answers
        own = "${base}/from/${netX/mac:hexhyp}/autoinstall"
        installer = BY_ID[self.rule.distribution.system_id]
        if self.rule.distribution is Distribution.DEBIAN:
            return (f"auto=true priority=critical url={own}/preseed.cfg interface=auto "
                    f"hostname={hostname(self.mac)} domain= locale={answers.locale} "
                    f"keyboard-configuration/xkb-keymap={answers.keyboard} {installer.args}").strip()
        if self.rule.distribution is Distribution.UBUNTU:
            return f"{installer.args} autoinstall ds=nocloud;s={own}/"
        return f"{installer.args} inst.ks={own}/kickstart.cfg"

    @property
    def kernel(self) -> str:
        return BY_ID[self.rule.distribution.system_id].kernel

    @property
    def initrd(self) -> str:
        return BY_ID[self.rule.distribution.system_id].initrd


def _ipxe_text(text: str) -> str:
    """Text from a hardware report, made harmless for an iPXE line: no ${, &&, || or #."""
    return IPXE_UNSAFE.sub("", text)


def hostname(mac: str) -> str:
    return "pc-" + mac.replace(":", "")[-6:]


CHECK_SCRIPT = r"""#!/bin/sh
# Boot-Anything's check before the automatic install by the rule "{name}". It only reads disks. It prints
# the disk to install on, or reports why it refuses and exits with 1, which stops the installer.
STATUS='{status}'
CHOICE='{choice}'
PATTERN='{pattern}'
MAY_ERASE='{may_erase}'
# Only tests set this, to point the script at a made-up /sys and /dev.
ROOT=${{BOOT_ANYTHING_ROOT:-}}

refuse() {{
	echo "Boot-Anything refuses the automatic install: $2" >&2
	wget -q -O /dev/null "$STATUS?state=refused&reason=$1" 2>/dev/null ||
		curl -fsS -o /dev/null "$STATUS?state=refused&reason=$1" 2>/dev/null
	exit 1
}}

serial_of() {{
	found=$(cat "$ROOT/sys/block/$1/device/serial" 2>/dev/null)
	[ -n "$found" ] || found=$(udevadm info --query=property --name="/dev/$1" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p')
	echo $found
}}

# Empty: no partitions, and only zeros in the first megabyte.
is_empty() {{
	ls -d "$ROOT/sys/block/$1/$1"* > /dev/null 2>&1 && return 1
	[ $(dd if="$ROOT/dev/$1" bs=65536 count=16 2>/dev/null | tr -d '\000' | wc -c) -eq 0 ]
}}

disks=""
for path in "$ROOT"/sys/block/*; do
	name=${{path##*/}}
	case $name in loop*|ram*|zram*|sr*|fd*|dm-*|md*|nbd*|mtdblock*|mmcblk*boot*|mmcblk*rpmb) continue ;; esac
	[ "$(cat "$path/removable" 2>/dev/null)" = 0 ] || continue
	[ "$(cat "$path/size" 2>/dev/null || echo 0)" -gt 0 ] || continue
	case $(readlink -f "$path/device") in */usb*) continue ;; esac
	disks="$disks $name"
done
[ -n "$disks" ] || refuse no-disk "this computer has no internal disk."

set -- $disks
case $CHOICE in
only)
	[ $# -eq 1 ] || refuse several-disks "this computer has $# internal disks, and the rule needs exactly one."
	target=$1 ;;
largest|smallest)
	target="" best="" tie=no
	for name in $disks; do
		size=$(cat "$ROOT/sys/block/$name/size")
		if [ -z "$best" ] || {{ [ $CHOICE = largest ] && [ "$size" -gt "$best" ]; }} ||
				{{ [ $CHOICE = smallest ] && [ "$size" -lt "$best" ]; }}; then
			target=$name best=$size tie=no
		elif [ "$size" -eq "$best" ]; then
			tie=yes
		fi
	done
	[ $tie = no ] || refuse same-size "two disks have the same size, so the $CHOICE one is not clear." ;;
serial)
	target="" count=0
	for name in $disks; do
		case "$(serial_of "$name")" in $PATTERN) target=$name count=$((count + 1)) ;; esac
	done
	[ $count -eq 1 ] || refuse serial "$count disks have a serial number like $PATTERN; it must be one." ;;
esac

if [ "$MAY_ERASE" != yes ]; then
	for name in $disks; do
		is_empty "$name" || refuse not-empty "/dev/$name is not empty, and the rule does not allow erasing it."
	done
fi
echo "/dev/$target"
"""


def _status_url(base: str, mac: str) -> str:
    return f"{base}/from/{mac.replace(':', '-')}/autoinstall/status"


def render_check(rule: Rule, base: str, mac: str) -> str:
    return CHECK_SCRIPT.format(
        name=rule.name, status=_status_url(base, mac), choice=rule.disk.value, pattern=rule.disk_serial or "*",
        may_erase="yes" if rule.may_erase_existing else "no")


def _authorized_keys_command(answers: Answers) -> str:
    """A shell command for the installed system that gives the user the SSH keys."""
    if not answers.ssh_keys:
        return "true"
    user, keys = answers.user_name, base64.b64encode("\n".join(answers.ssh_keys).encode() + b"\n").decode()
    return (f"install -d -m 700 -o {user} -g {user} /home/{user}/.ssh && echo {keys} | base64 -d > "
            f"/home/{user}/.ssh/authorized_keys && chown {user}:{user} /home/{user}/.ssh/authorized_keys && "
            f"chmod 600 /home/{user}/.ssh/authorized_keys")


def render_preseed(rule: Rule, base: str, mac: str) -> str:
    """Debian's answers. The check runs just before partitioning, and names the disk to partman."""
    answers, own = rule.answers, f"{base}/from/{mac.replace(':', '-')}/autoinstall"
    check = (f"wget -q -O /tmp/boot-anything-check.sh {own}/check.sh && DISK=$(sh /tmp/boot-anything-check.sh) && "
             'debconf-set partman-auto/disk "$DISK" && debconf-set grub-installer/bootdev "$DISK"')
    late = (f"in-target sh -c '{_authorized_keys_command(answers)}'; "
            f"wget -q -O /dev/null '{_status_url(base, mac)}?state=done'; true")
    lines = [
        f"# Boot-Anything automatic install by the rule \"{rule.name}\". Every computer on the network can read this.",
        f"d-i debian-installer/locale string {answers.locale}",
        f"d-i keyboard-configuration/xkb-keymap select {answers.keyboard}",
        "d-i netcfg/choose_interface select auto",
        f"d-i netcfg/get_hostname string {hostname(mac)}",
        "d-i netcfg/get_domain string",
        "d-i hw-detect/load_firmware boolean true",
        "d-i mirror/country string manual",
        "d-i mirror/http/hostname string deb.debian.org",
        "d-i mirror/http/directory string /debian",
        "d-i mirror/http/proxy string",
        "d-i passwd/root-login boolean false",
        f"d-i passwd/user-fullname string {answers.user_name}",
        f"d-i passwd/username string {answers.user_name}",
        f"d-i passwd/user-password-crypted password {answers.password_hash}",
        "d-i clock-setup/utc boolean true",
        f"d-i time/zone string {answers.timezone}",
        "d-i clock-setup/ntp boolean true",
        f"d-i partman/early_command string {check}",
        "d-i partman-auto/method string regular",
        "d-i partman-auto/choose_recipe select atomic",
        "d-i partman-lvm/device_remove_lvm boolean true",
        "d-i partman-md/device_remove_md boolean true",
        "d-i partman-lvm/confirm boolean true",
        "d-i partman-lvm/confirm_nooverwrite boolean true",
        "d-i partman-partitioning/confirm_write_new_label boolean true",
        "d-i partman/choose_partition select finish",
        "d-i partman/confirm boolean true",
        "d-i partman/confirm_nooverwrite boolean true",
        "d-i partman-efi/non_efi_system boolean true",
        "d-i apt-setup/non-free-firmware boolean true",
        "d-i apt-setup/cdrom/set-first boolean false",
        "tasksel tasksel/first multiselect ssh-server",
        f"d-i pkgsel/include string {' '.join(answers.packages)}",
        "d-i pkgsel/upgrade select none",
        "popularity-contest popularity-contest/participate boolean false",
        "d-i grub-installer/only_debian boolean true",
        "d-i grub-installer/with_other_os boolean false",
        # Some firmware only starts the fallback path on a disk.
        "d-i grub-installer/force-efi-extra-removable boolean true",
        "d-i finish-install/reboot_in_progress note",
        f"d-i preseed/late_command string {late}",
    ]
    return "\n".join(lines) + "\n"


def _ubuntu_disk_match(rule: Rule) -> dict[str, str]:
    if rule.disk is DiskChoice.SERIAL:
        # Subiquity matches udev's ID_SERIAL, which is the model, an underscore and the serial number.
        return {"serial": f"*_{rule.disk_serial}"}
    return {"size": "smallest" if rule.disk is DiskChoice.SMALLEST else "largest"}


def render_user_data(rule: Rule, base: str, mac: str) -> str:
    """Ubuntu's autoinstall answers, as cloud-init settings. JSON is valid YAML."""
    answers, own = rule.answers, f"{base}/from/{mac.replace(':', '-')}/autoinstall"
    return "#cloud-config\n" + json.dumps({"autoinstall": {
        "version": 1,
        "locale": answers.locale,
        "keyboard": {"layout": answers.keyboard},
        "timezone": answers.timezone,
        "identity": {"hostname": hostname(mac), "username": answers.user_name, "realname": answers.user_name,
                     "password": answers.password_hash},
        "ssh": {"install-server": True, "authorized-keys": list(answers.ssh_keys), "allow-pw": not answers.ssh_keys},
        "packages": list(answers.packages),
        "storage": {"layout": {"name": "direct", "match": _ubuntu_disk_match(rule)}},
        "early-commands": [f"sh -c 'curl -fsS -o /tmp/boot-anything-check.sh {own}/check.sh && "
                           "sh /tmp/boot-anything-check.sh'"],
        "late-commands": [f"curl -fsS -o /dev/null '{_status_url(base, mac)}?state=done' || true"],
        "shutdown": "reboot",
    }}, indent=2) + "\n"


def render_kickstart(rule: Rule, base: str, mac: str) -> str:
    """Fedora's answers. %pre runs the check and limits the installer to the chosen disk."""
    answers, own = rule.answers, f"{base}/from/{mac.replace(':', '-')}/autoinstall"
    keys = [f'sshkey --username={answers.user_name} "{key}"' for key in answers.ssh_keys]
    return "\n".join([
        f"# Boot-Anything automatic install by the rule \"{rule.name}\". Every computer on the network can read this.",
        "text",
        f"lang {answers.locale}",
        f"keyboard --xlayouts={answers.keyboard}",
        f"timezone {answers.timezone} --utc",
        f"network --bootproto=dhcp --hostname={hostname(mac)}",
        "rootpw --lock",
        f"user --name={answers.user_name} --groups=wheel --iscrypted --password={answers.password_hash}",
        *keys,
        "%include /tmp/boot-anything-disk.ks",
        "autopart",
        "bootloader",
        "reboot",
        "",
        "%pre --erroronfail",
        f"curl -fsS -o /tmp/boot-anything-check.sh {own}/check.sh",
        "DISK=$(sh /tmp/boot-anything-check.sh) || exit 1",
        "NAME=${DISK#/dev/}",
        r"printf 'ignoredisk --only-use=%s\nzerombr\nclearpart --all --initlabel --drives=%s\n' "
        '"$NAME" "$NAME" > /tmp/boot-anything-disk.ks',
        "%end",
        "",
        "%packages",
        "@core",
        *answers.packages,
        "%end",
        "",
        "%post --nochroot",
        f"curl -fsS -o /dev/null '{_status_url(base, mac)}?state=done' || true",
        "%end",
    ]) + "\n"


# Rules and what became of them, kept in one file


@dataclass(frozen=True)
class Record:
    """The automatic install of one computer."""

    rule_id: str
    progress: Progress
    changed_at: float
    offers: int = 0
    disk: str = ""
    reason: str = ""


@dataclass
class _Saved:
    rules: list[Rule] = field(default_factory=list)
    records: dict[str, Record] = field(default_factory=dict)
    refusals: dict[str, str] = field(default_factory=dict)
    """The latest reason, by computer, why the menu did not offer a matching install. Not saved."""


class AutoInstalls:
    """The rules, and each computer's automatic install, in a JSON file that only this server's user reads."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._saved = self._load()

    def _load(self) -> _Saved:
        try:
            value = json.loads(self._path.read_text())
            return _Saved(
                rules=[_rule_from_json(rule) for rule in value["rules"]],
                records={mac: Record(**{**record, "progress": Progress(record["progress"])})
                         for mac, record in value["records"].items() if MAC.fullmatch(mac)})
        except FileNotFoundError:
            return _Saved()
        except (OSError, ValueError, KeyError, TypeError) as error:
            # Turning every rule off is the safe way to fail.
            log.warning("Ignoring the automatic install rules in %s: %s", self._path, error)
            return _Saved()

    def _save(self) -> None:
        value = {"rules": [_rule_to_json(rule) for rule in self._saved.rules],
                 "records": {mac: {**asdict(record), "progress": record.progress.value}
                             for mac, record in self._saved.records.items()}}
        new = self._path.with_suffix(".new")
        descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as file:
            json.dump(value, file, indent=1)
        os.replace(new, self._path)

    # What the website changes

    def save_rule(self, values: dict[str, Any]) -> Rule:
        """Add a rule, or change the one with values["id"]. Either way the rule is off afterwards."""
        with self._lock:
            previous = next((r for r in self._saved.rules if r.id == values.get("id")), None)
            if values.get("id") and previous is None:
                raise RuleError("name", "That rule is gone. Reload the page.")
            if previous is None and len(self._saved.rules) >= MAX_RULES:
                raise RuleError("name", f"Keep at most {MAX_RULES} rules.")
            rule = parse_rule(values, previous)
            if previous:
                self._saved.rules[self._saved.rules.index(previous)] = rule
            else:
                self._saved.rules.append(rule)
            self._save()
        return rule

    def enable(self, rule_id: str, is_enabled: bool) -> None:
        with self._lock:
            rule = self._find(rule_id)
            self._saved.rules[self._saved.rules.index(rule)] = replace(rule, is_enabled=is_enabled)
            self._save()
        log.info("Automatic install rule %s is %s", rule.name, "on" if is_enabled else "off")

    def remove(self, rule_id: str) -> None:
        with self._lock:
            self._saved.rules.remove(self._find(rule_id))
            self._save()

    def move(self, rule_id: str, position: int) -> None:
        """Change the order, which decides which rule wins when several match."""
        with self._lock:
            rule = self._find(rule_id)
            self._saved.rules.remove(rule)
            self._saved.rules.insert(max(0, min(position, len(self._saved.rules))), rule)
            self._save()

    def reset(self, mac: str) -> None:
        """Let this computer get an automatic install again."""
        with self._lock:
            self._saved.refusals.pop(mac, None)
            if self._saved.records.pop(mac, None):
                self._save()

    def _find(self, rule_id: str) -> Rule:
        rule = next((r for r in self._saved.rules if r.id == rule_id), None)
        if rule is None:
            raise RuleError("name", "That rule is gone. Reload the page.")
        return rule

    # What the menu asks

    def plan(self, mac: str, entry: Entry | None) -> Plan | None:
        """The install for the menu that is about to go to this computer, or None.

        `entry` is the computer's latest hardware report; one from an earlier start is ignored.
        """
        now = self._clock()
        report = entry.report if entry and now - entry.received_at <= REPORT_FRESH_S else None
        with self._lock:
            self._saved.refusals.pop(mac, None)
            rule = next((r for r in self._saved.rules if r.is_enabled and r.match.matches(mac, report)), None)
            record = self._saved.records.get(mac)
            if rule is None or (record and record.progress is not Progress.OFFERED):
                return None
            if record and record.offers >= MAX_OFFERS:
                self._set(mac, replace(record, progress=Progress.GAVE_UP, changed_at=now))
                return None
            try:
                # Firmware with Fast Boot may show no disks at all; the installer's check then decides alone.
                disk = choose_disk(rule, report) if report and report.internal_disks else None
            except Refusal as refusal:
                self._saved.refusals[mac] = str(refusal)
                log.info("No automatic install for %s: %s", mac, refusal)
                return None
            offers = record.offers + 1 if record and record.rule_id == rule.id else 1
            self._set(mac, Record(rule.id, Progress.OFFERED, now, offers, disk.describe() if disk else ""))
        log.info("Offering the automatic install %s to %s", rule.name, mac)
        return Plan(rule, mac, disk)

    def find_waiting_rule(self, mac: str, entry: Entry | None) -> Rule | None:
        """The enabled rule that may install on this computer at one of its next starts, or None.

        Unlike plan(), this changes nothing and errs on the side of a match: it takes the latest report however
        old it is, because the menu gets a fresh one first, and without a report any maker or model may match.
        """
        report = entry.report if entry else None
        with self._lock:
            record = self._saved.records.get(mac)
            if record and (record.progress is not Progress.OFFERED or record.offers >= MAX_OFFERS):
                return None
            return next((r for r in self._saved.rules if r.is_enabled and r.match.may_match(mac, report)), None)

    # What the installer asks

    def answer_file(self, mac: str, name: str, base: str) -> str | None:
        """A file for the installer of this computer, or None if it has no install going on."""
        renderers: dict[str, Callable[[Rule, str, str], str]] = {
            "check.sh": render_check, "preseed.cfg": render_preseed, "kickstart.cfg": render_kickstart,
            "user-data": render_user_data,
        }
        now = self._clock()
        with self._lock:
            record = self._saved.records.get(mac)
            rule = next((r for r in self._saved.rules if record and r.id == record.rule_id), None)
            if record is None or rule is None or not (
                    record.progress is Progress.OFFERED
                    or record.progress is Progress.STARTED and now - record.changed_at <= ANSWER_WINDOW_S):
                return None
            if name in ("meta-data", "vendor-data"):
                return f"instance-id: boot-anything-{mac.replace(':', '')}\n" if name == "meta-data" else ""
            if name not in renderers:
                return None
            if name != "check.sh" and record.progress is Progress.OFFERED:
                self._set(mac, replace(record, progress=Progress.STARTED, changed_at=now))
                log.info("Automatic install %s started on %s", rule.name, mac)
            return renderers[name](rule, base, mac)

    def report_status(self, mac: str, state: str, reason: str) -> None:
        """The installer finished, or its check refused. Unknown values are ignored."""
        progress = {"done": Progress.FINISHED, "refused": Progress.REFUSED}.get(state)
        with self._lock:
            record = self._saved.records.get(mac)
            if progress is None or record is None or record.progress not in (Progress.OFFERED, Progress.STARTED):
                return
            text = REFUSALS.get(reason, "The installer's check refused.") if progress is Progress.REFUSED else ""
            self._set(mac, replace(record, progress=progress, changed_at=self._clock(), reason=text))
        log.info("Automatic install on %s: %s %s", mac, progress.value, text)

    def _set(self, mac: str, record: Record) -> None:
        self._saved.records.pop(mac, None)
        self._saved.records[mac] = record
        while len(self._saved.records) > MAX_COMPUTERS:
            del self._saved.records[next(iter(self._saved.records))]
        self._save()

    def state(self) -> dict[str, Any]:
        """For the dashboard. Password hashes stay on the server."""
        with self._lock:
            rules = []
            for rule in self._saved.rules:
                value = _rule_to_json(rule)
                del value["answers"]["password_hash"]
                rules.append(value)
            records = {mac: {**asdict(record), "progress": record.progress.value}
                       for mac, record in self._saved.records.items()}
            return {"rules": rules, "computers": records, "refusals": dict(self._saved.refusals)}

"""Serve disks over the network with iSCSI (RFC 7143), which iPXE and Windows can start from.

Only what those two need is here: one connection per session, no digests, and error recovery by
connecting again. A computer reaches its disks by a target name that it learns from the boot menu.
The name contains a random part, so it works like a password.
"""

from __future__ import annotations

import enum
import logging
import socket
import struct
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import BinaryIO, Protocol

from . import scsi
from .scsi import ScsiError, Sense, Status, Transfer, Unit

log = logging.getLogger(__name__)

PORT = 3260
HEADER_BYTES = 48
NO_TAG = 0xFFFFFFFF
COMMAND_WINDOW = 64
"""How many commands a computer may send ahead."""
RECEIVE_BYTES = 256 << 10
"""The most data that we accept in one message, and ask for at once."""
SEND_BUFFERS = 512
"""Fewer than the number of buffers that every system accepts in one call."""
SOCKET_BUFFER_BYTES = 4 << 20
BUFFER_BYTES = 256 << 10
MAX_LOGIN_TEXT_BYTES = 64 << 10
LOGIN_TIMEOUT_S = 15
"""How long a login, or a pause in a discovery session, may take."""
MAX_CONNECTIONS = 256
ACCEPT_RETRY_S = 0.5
KEEPALIVE = {"TCP_KEEPIDLE": 30, "TCP_KEEPALIVE": 30, "TCP_KEEPINTVL": 10, "TCP_KEEPCNT": 3}
"""Notices within a minute that a computer was turned off. macOS and Linux name the first differently."""


class Request(enum.IntEnum):
    NOP = 0x00
    COMMAND = 0x01
    TASK_MANAGEMENT = 0x02
    LOGIN = 0x03
    TEXT = 0x04
    DATA = 0x05
    LOGOUT = 0x06


class Answer(enum.IntEnum):
    NOP = 0x20
    COMMAND = 0x21
    TASK_MANAGEMENT = 0x22
    LOGIN = 0x23
    TEXT = 0x24
    DATA = 0x25
    LOGOUT = 0x26
    READY_FOR_DATA = 0x31
    REJECT = 0x3F


class LoginStatus(enum.IntEnum):
    SUCCESS = 0x0000
    INITIATOR_ERROR = 0x0200
    NOT_FOUND = 0x0203
    MISSING_PARAMETER = 0x0207


class ProtocolError(Exception):
    """The other side broke the protocol, so the connection cannot continue."""


class Session(Protocol):
    """The disks behind one target name."""

    units: tuple[Unit, ...]

    def connected(self, connection: Connection) -> bool:
        """Whether the connection may use the disks: False once the session has ended."""

    def disconnected(self, connection: Connection) -> None: ...


class Targets(Protocol):
    def find_session(self, name: str, address: str) -> Session | None:
        """The disks that a computer reaches with this target name."""


@dataclass
class Write:
    """A write command whose data is still arriving."""

    command: bytes
    unit: Unit
    transfer: Transfer
    expected: int
    """Bytes that the computer said it would send."""
    data: bytearray
    received: int = 0
    requests: int = 0
    next_part: int = 0
    """The number that the next message with data must have."""


@dataclass
class Parameters:
    """What the other side accepts, with the defaults of the standard."""

    segment_bytes: int = 8192
    burst_bytes: int = 256 << 10


# Values that we choose ourselves. Lists are answered with "None", booleans as given here.
OUR_ANSWERS = {
    "HeaderDigest": "None", "DataDigest": "None", "AuthMethod": "None", "InitialR2T": "Yes",
    "DataPDUInOrder": "Yes", "DataSequenceInOrder": "Yes", "MaxConnections": "1", "MaxOutstandingR2T": "1",
    "ErrorRecoveryLevel": "0", "DefaultTime2Retain": "0", "IFMarker": "No", "OFMarker": "No",
}
DECLARED_BY_INITIATOR = {"InitiatorName", "InitiatorAlias", "TargetName", "SessionType", "TargetAlias"}


def _parse_text(data: bytes) -> dict[str, str]:
    pairs = (item.partition("=") for item in data.decode("utf-8", "replace").split("\0") if item)
    return {name: value for name, _, value in pairs}


def _format_text(values: dict[str, str]) -> bytes:
    return b"".join(f"{name}={value}\0".encode() for name, value in values.items())


def _number(value: str) -> int:
    if not value.isdigit() or len(value) > 10:
        raise ProtocolError(f"{value[:20]!r} is not a number")
    return int(value)


def _configure(client: socket.socket) -> None:
    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    client.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    client.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCKET_BUFFER_BYTES)
    for name, value in KEEPALIVE.items():
        if hasattr(socket, name):
            client.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)


def _read_exactly(stream: BinaryIO, view: memoryview) -> None:
    while view:
        count = stream.readinto(view)
        if not count:
            raise ConnectionResetError("closed in the middle of a message")
        view = view[count:]


class Connection:
    """One computer, from its login until it leaves. Commands are answered one at a time, in order."""

    def __init__(self, client: socket.socket, address: str, targets: Targets) -> None:
        self.address = address
        self.finished = threading.Event()
        """Set when nothing uses the disks for this connection any more."""
        self._socket = client
        self._targets = targets
        self._session: Session | None = None
        self._stream: BinaryIO = client.makefile("rb", buffering=BUFFER_BYTES)
        self._parameters = Parameters()
        self._is_discovery = False
        self._status_number = 1
        self._command_number = 0
        self._writes: dict[int, Write] = {}

    def close(self) -> None:
        """Make the thread that serves this connection stop."""
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # It is closed already.

    def serve(self) -> None:
        try:
            self._socket.settimeout(LOGIN_TIMEOUT_S)
            # The timeout above is for each read. This one also ends logins that trickle in byte by byte.
            deadline = threading.Timer(LOGIN_TIMEOUT_S, self.close)
            deadline.start()
            try:
                is_logged_in = self._log_in()
            finally:
                deadline.cancel()
            if not is_logged_in:
                return
            if self._session:  # Discovery keeps the time limit: it has nothing to wait for.
                self._socket.settimeout(None)
                if not self._session.connected(self):
                    return
            while self._handle():
                pass
        except (ConnectionError, TimeoutError, socket.timeout):
            pass  # Computers get turned off without saying goodbye.
        except (ProtocolError, struct.error) as error:
            log.warning("Disks: %s sent something unexpected: %s", self.address, error)
        except OSError as error:
            log.info("Disks: the connection to %s broke: %s", self.address, error)
        finally:
            if self._session:
                self._session.disconnected(self)
            self.finished.set()
            self._stream.close()
            self._socket.close()

    # Messages

    def _receive_header(self) -> tuple[bytes, int] | None:
        """A header and the length of its data, or None when the other side has left."""
        header = self._stream.read(HEADER_BYTES)
        if not header:
            return None
        if len(header) < HEADER_BYTES:
            raise ConnectionResetError("closed in the middle of a message")
        extra = header[4] * 4
        if extra and len(self._stream.read(extra)) < extra:
            raise ConnectionResetError("closed in the middle of a message")
        length = int.from_bytes(header[5:8], "big")
        if length > RECEIVE_BYTES:
            raise ProtocolError(f"{length} bytes in one message")
        return header, length

    def _receive_data(self, view: memoryview) -> None:
        _read_exactly(self._stream, view)
        self._skip(-len(view) % 4)

    def _skip(self, length: int) -> None:
        if length and len(self._stream.read(length)) < length:
            raise ConnectionResetError("closed in the middle of a message")

    def _receive_text(self, length: int) -> bytes:
        data = bytearray(length)
        self._receive_data(memoryview(data))
        return bytes(data)

    def _send(self, buffers: list[bytes | memoryview]) -> None:
        """Send all buffers, in as few calls as possible."""
        for start in range(0, len(buffers), SEND_BUFFERS):
            part = buffers[start:start + SEND_BUFFERS]
            total = sum(len(buffer) for buffer in part)
            sent = self._socket.sendmsg(part)
            if sent < total:
                self._socket.sendall(memoryview(b"".join(part))[sent:])

    def _header(self, answer: Answer, flags: int, tag: int, *, length: int = 0, transfer_tag: int = NO_TAG,
                codes: tuple[int, int] = (0, 0), unit: bytes = bytes(8), uses_status_number: bool = True,
                rest: tuple[int, int, int] = (0, 0, 0)) -> bytes:
        header = struct.pack(
            ">BBBBI8sIIIIIIII", answer, flags, *codes, length, unit, tag, transfer_tag, self._status_number,
            self._command_number, (self._command_number + COMMAND_WINDOW - 1) & 0xFFFFFFFF, *rest)
        if uses_status_number:
            self._status_number = (self._status_number + 1) & 0xFFFFFFFF
        return header

    def _send_message(self, header: bytes, data: bytes = b"") -> None:
        self._send([header, data, bytes(-len(data) % 4)] if data else [header])

    # Login

    def _log_in(self) -> bool:
        """Agree on the parameters and find the disks. Returns whether the computer may continue."""
        known: dict[str, str] = {}
        text = b""
        while True:
            received = self._receive_header()
            if received is None:
                return False
            header, length = received
            if header[0] & 0x3F != Request.LOGIN:
                raise ProtocolError("a message before the login")
            text += self._receive_text(length)
            if len(text) > MAX_LOGIN_TEXT_BYTES:
                raise ProtocolError("a login that is too long")
            self._command_number = struct.unpack(">I", header[24:28])[0]
            stage, next_stage = header[1] >> 2 & 3, header[1] & 3
            if header[1] & 0x40:  # More text follows.
                self._answer_login(header, stage << 2, {})
                continue
            offered, text = _parse_text(text), b""
            first = not known
            known.update(offered)
            if first and not self._find_target(header, known):
                return False
            answers = self._negotiate(offered)
            if first and self._session:
                answers["TargetPortalGroupTag"] = "1"
            wants_next = bool(header[1] & 0x80)
            if stage == 1 and "MaxRecvDataSegmentLength" not in answers and first | wants_next:
                answers["MaxRecvDataSegmentLength"] = str(RECEIVE_BYTES)
            self._answer_login(header, (0x80 if wants_next else 0) | stage << 2 | (next_stage if wants_next else 0),
                               answers)
            if wants_next and next_stage == 3:
                return True

    def _find_target(self, header: bytes, known: dict[str, str]) -> bool:
        if "InitiatorName" not in known:
            return self._refuse_login(header, LoginStatus.MISSING_PARAMETER)
        self._is_discovery = known.get("SessionType") == "Discovery"
        if self._is_discovery:
            return True
        if "TargetName" not in known:
            return self._refuse_login(header, LoginStatus.MISSING_PARAMETER)
        self._session = self._targets.find_session(known["TargetName"], self.address)
        if self._session is None:
            log.info("Disks: %s asked for a disk that is not here", self.address)
            return self._refuse_login(header, LoginStatus.NOT_FOUND)
        return True

    def _refuse_login(self, header: bytes, status: LoginStatus) -> bool:
        self._answer_login(header, 0, {}, status)
        return False

    def _negotiate(self, offered: dict[str, str]) -> dict[str, str]:
        answers = {}
        for name, value in offered.items():
            if name in OUR_ANSWERS:
                answers[name] = OUR_ANSWERS[name]
            elif name == "MaxRecvDataSegmentLength":
                self._parameters.segment_bytes = max(512, min(_number(value), 1 << 20))
            elif name == "MaxBurstLength":
                self._parameters.burst_bytes = max(512, min(_number(value), 1 << 20))
                answers[name] = str(self._parameters.burst_bytes)
            elif name == "FirstBurstLength":
                answers[name] = str(min(_number(value), RECEIVE_BYTES))
            elif name == "ImmediateData":
                answers[name] = "Yes" if value == "Yes" else "No"
            elif name == "DefaultTime2Wait":
                answers[name] = value
            elif name not in DECLARED_BY_INITIATOR:
                answers[name] = "NotUnderstood"
        return answers

    def _answer_login(self, header: bytes, flags: int, answers: dict[str, str],
                      status: LoginStatus = LoginStatus.SUCCESS) -> None:
        data = _format_text(answers)
        answer = bytearray(self._header(Answer.LOGIN, flags, struct.unpack(">I", header[16:20])[0], length=len(data),
                                        transfer_tag=0, rest=(status << 16, 0, 0)))
        answer[8:14] = header[8:14]
        answer[14:16] = struct.pack(">H", 1)
        self._send_message(bytes(answer), data)

    # Requests after the login

    def _handle(self) -> bool:
        """Answer one message. Returns whether more may follow."""
        received = self._receive_header()
        if received is None:
            return False
        header, length = received
        kind = header[0] & 0x3F
        if kind != Request.DATA and not header[0] & 0x40:
            if struct.unpack(">I", header[24:28])[0] != self._command_number:
                self._skip(length + -length % 4)  # The standard says to ignore it.
                return True
            self._command_number = (self._command_number + 1) & 0xFFFFFFFF
        tag = struct.unpack(">I", header[16:20])[0]
        if kind == Request.COMMAND and not self._is_discovery:
            self._start_command(header, tag, length)
        elif kind == Request.DATA:
            self._receive_write_data(header, tag, length)
        elif kind == Request.NOP:
            data = self._receive_text(length)
            if tag != NO_TAG:
                self._send_message(self._header(Answer.NOP, 0x80, tag, length=len(data), unit=header[8:16]), data)
        elif kind == Request.TASK_MANAGEMENT:
            self._skip(length + -length % 4)
            self._manage_task(header, tag)
        elif kind == Request.TEXT:
            # Lists of targets stay empty: their names are only for the computers that got them.
            self._receive_text(length)
            self._send_message(self._header(Answer.TEXT, 0x80, tag))
        elif kind == Request.LOGOUT:
            self._skip(length + -length % 4)
            self._send_message(self._header(Answer.LOGOUT, 0x80, tag, transfer_tag=0))
            return False
        else:
            self._skip(length + -length % 4)
            self._send_message(self._header(
                Answer.REJECT, 0x80, NO_TAG, length=HEADER_BYTES, codes=(0x05, 0), transfer_tag=0), header)
        return True

    def _manage_task(self, header: bytes, tag: int) -> None:
        """Forget writes that the computer gives up. Everything else has been answered already."""
        done, no_such_task = 0, 1
        result = done
        if header[1] & 0x7F == 1:  # Abort one task
            if self._writes.pop(struct.unpack(">I", header[20:24])[0], None) is None:
                result = no_such_task
        else:
            self._writes.clear()
        self._send_message(self._header(Answer.TASK_MANAGEMENT, 0x80, tag, transfer_tag=0, codes=(result, 0)))

    # Commands

    def _start_command(self, header: bytes, tag: int, length: int) -> None:
        assert self._session is not None
        command, number = header[32:48], struct.unpack(">H", header[8:10])[0] & 0x3FFF
        expected = struct.unpack(">I", header[20:24])[0]
        units = self._session.units
        failure, transfer = None, None
        try:
            transfer = scsi.find_write(command, units[number] if number < len(units) else None)
        except ScsiError as error:
            failure = error.sense
        if transfer is None:
            self._skip(length + -length % 4)
            if failure is None:
                try:
                    data = scsi.execute(command, units, number)
                except ScsiError as error:
                    failure = error.sense
            if failure is not None:
                return self._answer_failure(tag, failure, expected)
            return self._answer_with_data(tag, header[8:16], data, expected, is_read=bool(header[1] & 0x40))
        wanted = min(expected if header[1] & 0x20 else 0, transfer.length)
        write = Write(command, units[number], transfer, expected, bytearray(wanted))
        self._take(write, 0, length)
        self._continue_write(tag, header[8:16], write)

    def _take(self, write: Write, offset: int, length: int) -> None:
        """Receive data of a write, ignoring anything beyond what the command writes."""
        useful = max(0, min(length, len(write.data) - offset))
        if useful == length:
            self._receive_data(memoryview(write.data)[offset:offset + length])
        else:
            data = self._receive_text(length)
            write.data[offset:offset + useful] = data[:useful]
        write.received += useful

    def _receive_write_data(self, header: bytes, tag: int, length: int) -> None:
        write = self._writes.get(tag)
        if write is None:  # Its command was given up.
            self._skip(length + -length % 4)
            return
        part, offset = struct.unpack(">II", header[36:44])
        if part != write.next_part or offset != write.received:
            raise ProtocolError("a part of a write is missing")
        self._take(write, offset, length)
        write.next_part += 1
        if header[1] & 0x80:
            self._continue_write(tag, header[8:16], write)

    def _continue_write(self, tag: int, unit: bytes, write: Write) -> None:
        """Ask for the next part of the data, or finish the write when all of it is here."""
        if write.received < len(write.data):
            length = min(len(write.data) - write.received, self._parameters.burst_bytes, RECEIVE_BYTES)
            if tag not in self._writes and len(self._writes) >= COMMAND_WINDOW:
                raise ProtocolError("more writes wait for their data than the computer may send")
            self._writes[tag] = write
            self._send_message(self._header(
                Answer.READY_FOR_DATA, 0x80, tag, transfer_tag=tag, unit=unit, uses_status_number=False,
                rest=(write.requests, write.received, length)))
            write.requests += 1
            write.next_part = 0
            return
        self._writes.pop(tag, None)
        try:
            if write.data:
                scsi.write(write.command, write.unit, write.transfer, memoryview(write.data))
        except ScsiError as error:
            return self._answer_failure(tag, error.sense, write.expected)
        self._answer_status(tag, write.transfer.length, write.expected)

    @staticmethod
    def _residual(length: int, expected: int) -> tuple[int, int]:
        """The flag and the count that report a difference from the length the computer expected."""
        if length > expected:
            return 0x04, length - expected
        return (0x02, expected - length) if length < expected else (0, 0)

    def _answer_status(self, tag: int, length: int, expected: int) -> None:
        flag, residual = self._residual(length, expected)
        self._send_message(self._header(Answer.COMMAND, 0x80 | flag, tag, transfer_tag=0, rest=(0, 0, residual)))

    def _answer_failure(self, tag: int, sense: Sense, expected: int) -> None:
        data = struct.pack(">H", 18) + sense.encode()
        self._send_message(self._header(
            Answer.COMMAND, 0x80 | (0x02 if expected else 0), tag, length=len(data), transfer_tag=0,
            codes=(0, Status.CHECK_CONDITION), rest=(0, 0, expected)), data)

    def _answer_with_data(self, tag: int, unit: bytes, data: bytes | bytearray, expected: int, is_read: bool) -> None:
        if not is_read or not data or not expected:
            return self._answer_status(tag, len(data), expected if is_read else 0)
        self._send(list(self._split(tag, unit, memoryview(data)[:expected], *self._residual(len(data), expected))))

    def _split(self, tag: int, unit: bytes, view: memoryview, flag: int, residual: int) -> Iterator[bytes | memoryview]:
        """Messages that carry the data; the last one also carries the status of the command."""
        burst = self._parameters.burst_bytes
        offset, number = 0, 0
        while offset < len(view):
            length = min(self._parameters.segment_bytes, len(view) - offset, burst - offset % burst)
            end = offset + length
            is_last = end == len(view)
            flags = 0x81 | flag if is_last else 0x80 if end % burst == 0 else 0
            yield self._header(
                Answer.DATA, flags, tag, length=length, unit=unit, uses_status_number=is_last,
                rest=(number, offset, residual if is_last else 0))
            yield view[offset:end]
            if length % 4:
                yield bytes(-length % 4)
            offset, number = end, number + 1


@dataclass
class DiskServer:
    """Listens for computers, with a thread for each connection."""

    targets: Targets
    port: int = PORT
    _listener: socket.socket | None = None
    _connections: set[Connection] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def serve(self, address: str) -> None:
        """Start listening on this address, unless that is happening already."""
        if self._listener and self._listener.getsockname()[0] == address:
            return
        self.stop()
        self._listener = socket.create_server((address, self.port), backlog=128)
        threading.Thread(target=self._accept, args=(self._listener,), name="disks", daemon=True).start()

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener:
            try:
                # Closing alone does not wake up a thread that waits for connections on Linux.
                listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # macOS refuses this for listeners, and wakes up the thread when closing.
            listener.close()
        with self._lock:
            for connection in self._connections:
                connection.close()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                client, (address, _) = listener.accept()
            except OSError as error:
                if self._listener is not listener:
                    return  # stop() closed it.
                log.warning("Disks: cannot take a new connection: %s", error)
                time.sleep(ACCEPT_RETRY_S)  # Too many open files, for example, until some close.
                continue
            with self._lock:
                is_full = len(self._connections) >= MAX_CONNECTIONS
            if is_full:
                client.close()
                continue
            try:
                _configure(client)
            except OSError:  # macOS refuses options for a connection that the computer reset already.
                client.close()
                continue
            threading.Thread(target=self._serve, args=(Connection(client, address, self.targets),),
                             name=f"disks {address}", daemon=True).start()

    def _serve(self, connection: Connection) -> None:
        with self._lock:
            self._connections.add(connection)
        try:
            connection.serve()
        finally:
            with self._lock:
                self._connections.discard(connection)

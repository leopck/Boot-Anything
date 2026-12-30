"""Wake-on-LAN: the packet's bytes, and that it really leaves through the chosen interface."""

from __future__ import annotations

import socket
import unittest

from bootanything import wake
from bootanything.network import Interface
from bootanything.wake import WakeError


def loopback() -> Interface:
    """The loopback interface as a /32 network, so that its broadcast address is 127.0.0.1."""
    name = next(name for _, name in socket.if_nameindex() if name.startswith("lo"))
    return Interface(name, "Loopback", "127.0.0.1", "255.255.255.255", None)


class MagicPacketTest(unittest.TestCase):
    def test_is_six_ff_then_the_address_sixteen_times(self) -> None:
        packet = wake.magic_packet("52:54:00:AB:cd:0f")
        self.assertEqual(102, len(packet))
        self.assertEqual(b"\xff" * 6, packet[:6])
        self.assertEqual(bytes.fromhex("525400abcd0f") * 16, packet[6:])

    def test_accepts_dashes_like_the_boot_file_addresses(self) -> None:
        self.assertEqual(wake.magic_packet("52:54:00:12:34:56"), wake.magic_packet("52-54-00-12-34-56"))

    def test_refuses_what_no_single_adapter_has(self) -> None:
        for text in ("52:54:00:12:34", "zz:54:00:12:34:56", "ff:ff:ff:ff:ff:ff", "01:00:5e:00:00:01",
                     "00:00:00:00:00:00", "52:54:00:12:34:56:78"):
            with self.subTest(text), self.assertRaises(WakeError):
                wake.magic_packet(text)


class SendTest(unittest.TestCase):
    def test_three_copies_arrive_on_a_socket_of_that_interface(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(2)
            wake.send_wake("52:54:00:12:34:56", loopback(), port=receiver.getsockname()[1])
            arrived = [receiver.recvfrom(200) for _ in range(wake.COPIES)]
        self.assertEqual({wake.magic_packet("52:54:00:12:34:56")}, {data for data, _ in arrived})
        self.assertEqual({"127.0.0.1"}, {sender[0] for _, sender in arrived})

    def test_an_interface_that_is_gone_says_so(self) -> None:
        gone = Interface("lo", "Ethernet", "192.0.2.10", "255.255.255.0", None)
        with self.assertRaisesRegex(WakeError, "through Ethernet.*still connected"):
            wake.send_wake("52:54:00:12:34:56", gone, port=9)


if __name__ == "__main__":
    unittest.main()

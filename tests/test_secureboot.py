"""Run with: python3 -m unittest tests.test_secureboot"""

from __future__ import annotations

import hashlib
import io
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bootanything import catalog, secureboot
from bootanything.downloads import DownloadError, RemoteFile

HAS_OPENSSL = shutil.which("openssl") is not None


def tiny_pe(sections: tuple[bytes, ...] = (b"\x90" * 512, b"data" * 128)) -> bytes:
    """A minimal PE32+ file with contiguous sections, like the ones Boot-Anything signs."""
    headers_size = 0x200
    pe = 0x40
    optional_size = 240
    image = bytearray(headers_size)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, pe)
    image[pe:pe + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", image, pe + 4, 0x8664, len(sections), 0, 0, 0, optional_size, 0x22)
    optional = pe + 24
    struct.pack_into("<H", image, optional, 0x20B)
    struct.pack_into("<II", image, optional + 32, 0x1000, 0x200)
    struct.pack_into("<II", image, optional + 56, 0x1000 * (len(sections) + 1), headers_size)
    struct.pack_into("<I", image, optional + 108, 16)
    offset = headers_size
    for index, data in enumerate(sections):
        header = optional + optional_size + 40 * index
        struct.pack_into("<8sIIII", image, header, f".s{index}".encode(), len(data), 0x1000 * (index + 1),
                         len(data), offset)
        offset += len(data)
    return bytes(image) + b"".join(sections)


@unittest.skipUnless(HAS_OPENSSL, "needs the openssl command")
class SigningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = Path(tempfile.mkdtemp())
        cls.key = secureboot.create_key(cls.folder / "key", "Boot-Anything test")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.folder)

    def openssl(self, *arguments: str, data: bytes = b"") -> bytes:
        return subprocess.run(["openssl", *arguments], input=data, capture_output=True, check=True).stdout

    def test_private_key_is_readable_by_this_user_only(self) -> None:
        self.assertEqual(stat.S_IMODE(self.key.private_key.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.key.private_key.parent.stat().st_mode), 0o700)

    def test_certificate_is_der_for_code_signing(self) -> None:
        text = self.openssl("x509", "-inform", "DER", "-in", str(self.key.certificate), "-noout", "-text").decode()
        self.assertIn("Code Signing", text)
        self.assertIn("Boot-Anything test", text)

    def test_refuses_a_second_key_so_enrolled_computers_keep_trusting_the_first(self) -> None:
        with self.assertRaisesRegex(secureboot.SecureBootError, "already"):
            secureboot.create_key(self.key.private_key.parent)

    def test_signature_covers_the_authenticode_digest_and_verifies_with_the_certificate(self) -> None:
        image = tiny_pe()
        signed = secureboot.sign_image(image, self.key)
        (signature,) = secureboot.describe_signatures(signed)
        self.assertIn(secureboot.authenticode_digest(signed), signature)
        certificates = self.openssl("pkcs7", "-inform", "DER", "-print_certs", data=signature).decode()
        self.assertIn("Boot-Anything test", certificates)

    def test_signing_keeps_the_program_and_only_changes_the_security_entry(self) -> None:
        image = tiny_pe()
        signed = secureboot.sign_image(image, self.key)
        self.assertEqual(secureboot.authenticode_digest(signed), secureboot.authenticode_digest(image))
        self.assertEqual(signed[len(image):len(image) + 4], struct.pack("<I", len(secureboot.describe_signatures(signed)[0]) + 8))

    def test_signing_again_replaces_the_signature_instead_of_adding_one(self) -> None:
        twice = secureboot.sign_image(secureboot.sign_image(tiny_pe(), self.key), self.key)
        self.assertEqual(len(secureboot.describe_signatures(twice)), 1)

    def test_signed_attributes_carry_the_content_hash_and_are_signed_by_the_key(self) -> None:
        signed = secureboot.sign_image(tiny_pe(), self.key)
        (signature,) = secureboot.describe_signatures(signed)
        (_, _, content_info), = secureboot.der_elements(signature)
        signed_data = list(secureboot.der_elements(list(secureboot.der_elements(content_info))[1][2]))[0][2]
        parts = list(secureboot.der_elements(signed_data))
        spc = list(secureboot.der_elements(parts[2][2]))[1][2]
        _, _, signer = next(secureboot.der_elements(parts[-1][2]))
        _, attributes, _, encrypted = [element for _, element, _ in list(secureboot.der_elements(signer))[2:]]
        _, _, spc_inner = next(secureboot.der_elements(spc))
        self.assertIn(hashlib.sha256(spc_inner).digest(), attributes)
        with tempfile.TemporaryDirectory() as folder:
            public = Path(folder) / "public.pem"
            public.write_bytes(self.openssl("x509", "-inform", "DER", "-in", str(self.key.certificate),
                                            "-pubkey", "-noout"))
            (Path(folder) / "signature").write_bytes(next(secureboot.der_elements(encrypted))[2])
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-verify", str(public), "-signature", str(Path(folder) / "signature")],
                input=b"\x31" + attributes[1:], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class PeTest(unittest.TestCase):
    def test_rejects_files_that_are_not_uefi_programs(self) -> None:
        with self.assertRaisesRegex(secureboot.SecureBootError, "not a UEFI program"):
            secureboot.authenticode_digest(b"#!ipxe\n" * 20)

    def test_rejects_programs_with_gaps_between_sections(self) -> None:
        image = bytearray(tiny_pe())
        struct.pack_into("<I", image, 0x40 + 24 + 240 + 40 + 20, 0x200 + 512 + 16)
        with self.assertRaisesRegex(secureboot.SecureBootError, "gaps"):
            secureboot.authenticode_digest(bytes(image) + b"\0" * 16)

    def test_digest_skips_checksum_and_security_entry(self) -> None:
        image = bytearray(tiny_pe())
        before = secureboot.authenticode_digest(bytes(image))
        struct.pack_into("<I", image, 0x40 + 24 + 64, 0x12345678)
        self.assertEqual(secureboot.authenticode_digest(bytes(image)), before)
        image[-1] ^= 1
        self.assertNotEqual(secureboot.authenticode_digest(bytes(image)), before)


class SignedChainTest(unittest.TestCase):
    base = "http://192.168.1.20:8080/boot"

    def test_hands_over_to_boot_anythings_own_ipxe_unless_secure_boot_is_on(self) -> None:
        script = secureboot.render_signed_autoexec(self.base, has_own_ipxe=False)
        self.assertIn("iseq ${efi/SecureBoot} 01 || goto graphical", script)
        self.assertLess(script.index("imgfetch --name autoexec.ipxe chained.ipxe"), script.index("chain /snponly.efi"))
        self.assertNotIn("boot-anything.efi", script)

    def test_tries_the_own_signed_ipxe_with_secure_boot_on(self) -> None:
        script = secureboot.render_signed_autoexec(self.base, has_own_ipxe=True)
        lines = script.splitlines()
        secure = lines.index("iseq ${efi/SecureBoot} 01 || goto graphical")
        self.assertEqual(lines[secure + 1], "chain boot-anything.efi && exit 1 || goto plain")

    def test_every_goto_leads_to_a_label(self) -> None:
        for script in (secureboot.render_signed_autoexec(self.base, True),
                       secureboot.render_chained_autoexec(self.base)):
            labels = {line[1:] for line in script.splitlines() if line.startswith(":")}
            targets = {word for line in script.splitlines() for word in line.split("goto ")[1:]}
            self.assertLessEqual({target.split()[0] for target in targets}, labels)

    def test_plain_menu_is_marked_for_menu_ipxe(self) -> None:
        self.assertIn("set signed 1", secureboot.render_signed_autoexec(self.base, True))

    def test_chained_script_succeeds_so_the_signed_ipxe_ends_too(self) -> None:
        self.assertIn("menu.ipxe && exit 0", secureboot.render_chained_autoexec(self.base))


class CatalogTest(unittest.TestCase):
    def test_every_system_says_how_it_starts_with_secure_boot(self) -> None:
        starts = secureboot.secure_boot_starts()
        self.assertEqual(set(starts), set(catalog.BY_ID))

    def test_systems_started_through_a_shim_name_it(self) -> None:
        for system_id, start in secureboot.secure_boot_starts().items():
            if start.support is secureboot.Support.SHIM:
                self.assertTrue(start.shim.endswith((".efi", ".EFI")), system_id)
            else:
                self.assertEqual(start.shim, "", system_id)

    def test_systems_that_need_secure_boot_off_say_so(self) -> None:
        for system_id in ("arch", "alpine", "systemrescue", "netboot-xyz"):
            start = secureboot.secure_boot_start(catalog.BY_ID[system_id])
            self.assertIs(start.support, secureboot.Support.UNSIGNED)
            self.assertIn("Secure Boot off", start.note)

    def test_own_programs_need_this_servers_key(self) -> None:
        apps = [system for system in catalog.SYSTEMS if system.kind is catalog.Kind.APP]
        for system in apps:
            self.assertIs(secureboot.secure_boot_start(system).support, secureboot.Support.OWN_KEY)

    def test_installer_shims_follow_the_catalog_versions(self) -> None:
        start = secureboot.secure_boot_start(catalog.BY_ID["ubuntu-install"])
        self.assertIn(f"/{catalog.UBUNTU_LTS}/", start.shim)
        self.assertNotIn("{", start.shim)


class FetchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("ipxeboot/x86_64-sb/snponly.efi")
            info.size = 5
            tar.addfile(info, io.BytesIO(b"hello"))
        self.archive = self.folder / "ipxeboot.tar.gz"
        self.archive.write_bytes(archive.getvalue())
        self.remote = RemoteFile(self.archive.as_uri(), hashlib.sha256(archive.getvalue()).hexdigest())

    def signed(self, checksum: str) -> secureboot.SignedFile:
        return secureboot.SignedFile("snponly.efi", self.remote, "test", "test", "ipxeboot/x86_64-sb/snponly.efi",
                                     checksum)

    def fetch(self, signed: secureboot.SignedFile) -> None:
        with mock.patch.multiple(secureboot, OFFICIAL_FILES=(signed,), _ubuntu_shim=mock.DEFAULT,
                                 _debian_shim=mock.DEFAULT) as patched:
            patched["_ubuntu_shim"].return_value = signed
            patched["_debian_shim"].return_value = signed
            secureboot.fetch_signed_files(self.folder / "signed", self.folder / "cache")

    def test_takes_a_file_out_of_the_archive_when_it_matches(self) -> None:
        self.fetch(self.signed(hashlib.sha256(b"hello").hexdigest()))
        self.assertTrue((self.folder / "cache" / "ipxeboot.tar.gz").exists())
        self.assertEqual((self.folder / "signed" / "snponly.efi").read_bytes(), b"hello")

    def test_keeps_nothing_when_the_file_in_the_archive_differs(self) -> None:
        with self.assertRaisesRegex(DownloadError, "not the file Boot-Anything expects"):
            self.fetch(self.signed("0" * 64))
        self.assertEqual(list((self.folder / "signed").iterdir()), [])

    def test_has_signed_files_needs_shim_and_ipxe(self) -> None:
        self.assertFalse(secureboot.has_signed_files(self.folder))
        for signed in secureboot.OFFICIAL_FILES:
            (self.folder / signed.name).write_bytes(b"x")
        self.assertTrue(secureboot.has_signed_files(self.folder))


if __name__ == "__main__":
    unittest.main()

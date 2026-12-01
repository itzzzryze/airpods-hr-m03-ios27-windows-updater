"""Synthetic, original class fixtures; no vendor bytecode is redistributed."""

import hashlib
import struct
import unittest

from sdk_fingerprint import canonicalize_class


def fixture(salt=b"0123abcd", *, table=b"sample table", code=b"\x01\xb0",
            extra_symbol=None, duplicate_method=False, omit_method=False,
            flags=0x000A, mixed_salt=False, symbol_as_string=False):
    constants = []

    def add(tag, payload):
        constants.append(bytes([tag]) + payload)
        return len(constants)

    def utf8(value):
        return add(1, struct.pack(">H", len(value)) + value)

    cls = add(7, struct.pack(">H", utf8(b"fixture/Test")))
    parent = add(7, struct.pack(">H", utf8(b"java/lang/Object")))
    code_name = utf8(b"Code")
    add(8, struct.pack(">H", utf8(table)))
    methods = []
    for kind in (b"B", b"S", b"I", b"J"):
        chosen = b"76543210" if mixed_salt and kind == b"J" else salt
        name = utf8(b"$d2j$hex$" + chosen + b"$decode_" + kind)
        desc = utf8(b"(Ljava/lang/String;)[" + kind)
        nat = add(12, struct.pack(">HH", name, desc))
        add(10, struct.pack(">HH", cls, nat))
        if symbol_as_string and kind == b"B":
            add(8, struct.pack(">H", name))
        payload = struct.pack(">HHI", 1, 1, len(code)) + code + b"\0\0\0\0"
        method = struct.pack(">HHHH", flags, name, desc, 1)
        method += struct.pack(">HI", code_name, len(payload)) + payload
        if not (omit_method and kind == b"J"):
            methods.append(method)
        if duplicate_method and kind == b"B":
            methods.append(method)
    if extra_symbol is not None:
        utf8(extra_symbol)
    return (b"\xca\xfe\xba\xbe\0\0\0\x34" + struct.pack(">H", len(constants) + 1)
            + b"".join(constants) + struct.pack(">HHHHH", 0x0021, cls, parent, 0, 0)
            + struct.pack(">H", len(methods)) + b"".join(methods) + b"\0\0")


class FingerprintTests(unittest.TestCase):
    def digest(self, data):
        return hashlib.sha256(canonicalize_class(data, "fixture/Test")).hexdigest()

    def test_only_random_salt_has_same_fingerprint(self):
        self.assertEqual(self.digest(fixture()), self.digest(fixture(b"fedcba98")))

    def test_normalization_is_idempotent(self):
        normalized = canonicalize_class(fixture())
        self.assertEqual(normalized, canonicalize_class(normalized))

    def test_method_instruction_change_still_changes_fingerprint(self):
        self.assertNotEqual(self.digest(fixture()), self.digest(fixture(code=b"\x00\x01\xb0")))

    def test_table_content_change_still_changes_fingerprint(self):
        self.assertNotEqual(self.digest(fixture()), self.digest(fixture(table=b"changed table")))

    def test_non_symbol_string_is_never_normalized(self):
        self.assertNotEqual(self.digest(fixture(table=b"prefix $d2j$hex$0123abcd$decode_B")),
                            self.digest(fixture(table=b"prefix $d2j$hex$76543210$decode_B")))

    def test_ambiguous_mixed_salts_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(mixed_salt=True))

    def test_collision_with_canonical_symbol_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(extra_symbol=b"$d2j$hex$00000000$decode_B"))

    def test_duplicate_symbol_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(extra_symbol=b"$d2j$hex$0123abcd$decode_B"))

    def test_duplicate_or_missing_method_rejected(self):
        for option in ({"duplicate_method": True}, {"omit_method": True}):
            with self.subTest(option=option), self.assertRaises(ValueError):
                canonicalize_class(fixture(**option))

    def test_non_private_static_declaration_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(flags=0x0009))

    def test_symbol_used_as_a_string_is_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(symbol_as_string=True))

    def test_malformed_and_wrong_class_name_rejected(self):
        for data in (b"", fixture()[:80], fixture() + b"extra"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                canonicalize_class(data)
        with self.assertRaises(ValueError):
            canonicalize_class(fixture(), "wrong/Name")


if __name__ == "__main__":
    unittest.main()

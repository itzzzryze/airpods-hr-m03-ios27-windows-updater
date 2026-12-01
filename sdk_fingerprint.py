"""Strict SDK fingerprinting with one converter-only naming normalization.

dex2jar v2.4 Dex2Asm.ClzCtx.buildHexDecodeMethodName generates four private
array-decoding methods using a random four-byte salt in their names. This
module canonicalizes ONLY those exact constant-pool UTF8 method-name symbols
when computing a fingerprint. Actual SDK files are never modified. All code,
tables, descriptors, attributes, other names and archive entry names are hashed.

Primary source: https://github.com/pxb1988/dex2jar/blob/v2.4/
dex-translator/src/main/java/com/googlecode/d2j/dex/Dex2Asm.java
"""

import hashlib
import re
import struct
import zipfile

SDK_CLASS_COUNT = 1183
_HELPER = re.compile(rb"\$d2j\$hex\$([0-9a-f]{8})\$decode_([BSIJ])")
_KINDS = {b"B", b"S", b"I", b"J"}


class _Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, length):
        if length < 0 or self.pos + length > len(self.data):
            raise ValueError("Truncated Java class file")
        start = self.pos
        self.pos += length
        return self.data[start:self.pos]

    def u1(self):
        return self.take(1)[0]

    def u2(self):
        return struct.unpack(">H", self.take(2))[0]

    def u4(self):
        return struct.unpack(">I", self.take(4))[0]


def canonicalize_class(data, expected_name=None):
    """Return hash-only bytes, accepting one consistent private helper group.

    Reject malformed pools, partial/duplicate helper groups, multiple salts,
    wrong declarations, non-method uses of helper symbols and name collisions.
    Existing canonical names are accepted, making normalization idempotent.
    """
    data = bytes(data)
    reader = _Reader(data)
    if reader.take(4) != b"\xca\xfe\xba\xbe":
        raise ValueError("Invalid Java class magic")
    reader.take(4)  # Keep original minor and major versions unchanged.
    count = reader.u2()
    if count < 1:
        raise ValueError("Empty Java constant pool")
    pool, spans = [None] * count, []
    index = 1
    while index < count:
        start, tag = reader.pos, reader.u1()
        if tag == 1:
            value = reader.take(reader.u2())
        elif tag in (3, 4):
            value = reader.take(4)
        elif tag in (5, 6):
            value = reader.take(8)
        elif tag in (7, 8, 16, 19, 20):
            value = reader.u2()
        elif tag in (9, 10, 11, 12, 17, 18):
            value = (reader.u2(), reader.u2())
        elif tag == 15:
            value = (reader.u1(), reader.u2())
        else:
            raise ValueError("Unsupported Java constant-pool tag")
        pool[index] = (tag, value)
        spans.append((index, start, reader.pos))
        index += 2 if tag in (5, 6) else 1
        if index > count:
            raise ValueError("Invalid wide constant-pool entry")
    pool_end = reader.pos

    def item(at, tag):
        if not 0 < at < count or pool[at] is None or pool[at][0] != tag:
            raise ValueError("Invalid Java constant-pool reference")
        return pool[at][1]

    def utf8(at):
        return item(at, 1)

    helpers = {}
    for at, entry in enumerate(pool):
        if entry is not None and entry[0] == 1:
            match = _HELPER.fullmatch(entry[1])
            if match:
                helpers[at] = (match.group(1), match.group(2))
    if helpers:
        if (len(helpers) != 4 or {kind for _, kind in helpers.values()} != _KINDS
                or len({salt for salt, _ in helpers.values()}) != 1):
            raise ValueError("Ambiguous or colliding converter helper symbols")

    reader.u2()  # access flags
    this_class = reader.u2()
    internal_name = utf8(item(this_class, 7))
    reader.u2()  # superclass
    if expected_name is not None and internal_name != expected_name.encode("utf-8"):
        raise ValueError("Archive entry and Java class name disagree")
    reader.take(2 * reader.u2())  # interfaces

    def attributes():
        for _ in range(reader.u2()):
            utf8(reader.u2())
            reader.take(reader.u4())

    for _ in range(reader.u2()):
        reader.u2()  # field access flags
        name, descriptor = reader.u2(), reader.u2()
        utf8(name)
        utf8(descriptor)
        if name in helpers or descriptor in helpers:
            raise ValueError("Converter helper symbol used as a field")
        attributes()

    declared = set()
    for _ in range(reader.u2()):
        flags, name, descriptor = reader.u2(), reader.u2(), reader.u2()
        utf8(name)
        desc = utf8(descriptor)
        if name in helpers:
            kind = helpers[name][1]
            if name in declared or flags != 0x000A or desc != b"(Ljava/lang/String;)[" + kind:
                raise ValueError("Invalid or duplicated private-static converter helper declaration")
            declared.add(name)
        elif descriptor in helpers:
            raise ValueError("Converter helper symbol used as a descriptor")
        attributes()
    attributes()
    if reader.pos != len(data):
        raise ValueError("Trailing Java class data")
    if declared != helpers.keys():
        raise ValueError("Converter helper declaration missing")

    helper_name_types = set()
    for at, entry in enumerate(pool):
        if entry is None:
            continue
        tag, value = entry
        if tag in (7, 8, 16, 19, 20) and value in helpers:
            raise ValueError("Converter helper symbol used outside a method name")
        if tag == 12:
            name, descriptor = value
            if descriptor in helpers:
                raise ValueError("Converter helper symbol used as a descriptor")
            if name in helpers:
                if utf8(descriptor) != b"(Ljava/lang/String;)[" + helpers[name][1]:
                    raise ValueError("Converter helper reference descriptor changed")
                helper_name_types.add(at)
    for entry in pool:
        if entry is not None and entry[0] in (9, 10, 11):
            owner, name_type = entry[1]
            if name_type in helper_name_types and (entry[0] != 10 or utf8(item(owner, 7)) != internal_name):
                raise ValueError("Converter helper is referenced as an external method or field")

    if not helpers:
        return data
    result = bytearray(data[:10])
    for at, start, end in spans:
        if at in helpers:
            symbol = b"$d2j$hex$00000000$decode_" + helpers[at][1]
            result.extend(b"\x01" + struct.pack(">H", len(symbol)) + symbol)
        else:
            result.extend(data[start:end])
    result.extend(data[pool_end:])
    return bytes(result)


def sdk_fingerprint(archive):
    """Fingerprint every original SDK class, normalizing helper names only."""
    digest = hashlib.sha256()
    with zipfile.ZipFile(archive) as source:
        names = sorted(source.namelist())
        if len(names) != SDK_CLASS_COUNT or len(set(names)) != len(names):
            raise ValueError("Unexpected SDK class list")
        for name in names:
            if not name.startswith("com/airoha/") or not name.endswith(".class"):
                raise ValueError("Unexpected SDK entry")
            data = canonicalize_class(source.read(name), expected_name=name[:-6])
            digest.update(name.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest()

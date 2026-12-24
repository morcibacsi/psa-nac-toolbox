"""Read and change the NAC's language files (Qt .qm, one per language).

A .qm is a 16-byte magic and sections of tag, length and data. Two matter here:

    0x42  hash table: sorted pairs (hash of source text + comment, message offset)
    0x69  messages: records of tag, length and value (3 translation, UTF-16BE;
          6 source; 7 context; 8 comment), closed by tag 1

The NAC looks a text up by context, source and comment, so changing one changes
the messages and their offsets, never the keys. Any other section is kept as it
is. A file is only accepted when rebuilding it unchanged gives the same bytes,
so a format this module doesn't fully know is refused instead of damaged.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

MAGIC = bytes.fromhex("3cb86418caef9c95cd211cbf60a1bddd")
HASHES, MESSAGES = 0x42, 0x69
END, TRANSLATION, SOURCE, CONTEXT, COMMENT = 1, 3, 6, 7, 8
NULL = 0xFFFFFFFF

Key = tuple[str, str, str]  # context, source, comment


class QmError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    key: Key
    text: str


@lru_cache(maxsize=20000)  # the same texts in every language
def elf_hash(data: bytes) -> int:
    h = 0
    for c in data:
        h = ((h << 4) + c) & 0xFFFFFFFF
        g = h & 0xF0000000
        if g:
            h ^= g >> 24
        h &= ~g & 0xFFFFFFFF
    return h or 1


class QmFile:
    def __init__(self, data: bytes) -> None:
        if not data.startswith(MAGIC):
            raise QmError("not a Qt language file")
        try:
            self._sections = self._read_sections(data)
            tags = [tag for tag, _ in self._sections]
            if tags.count(HASHES) != 1 or tags.count(MESSAGES) != 1:
                raise QmError("an unexpected language file: no hash table or messages")
            self._messages = self._read_messages(dict(self._sections)[MESSAGES])
            self.entries = [self._entry(m) for m in self._messages]
        except (IndexError, struct.error, UnicodeDecodeError) as e:
            raise QmError(f"a damaged language file ({e})") from e
        self.keys = {e.key: e.text for e in self.entries}
        if len(self.keys) != len(self.entries):
            raise QmError("an unexpected language file: the same text key twice")
        if self._build({}) != data:
            raise QmError("an unexpected language file: it can't be rebuilt exactly")

    @staticmethod
    def _read_sections(data: bytes) -> list[tuple[int, bytes]]:
        sections, pos = [], len(MAGIC)
        while pos < len(data):
            tag, size = struct.unpack_from(">BI", data, pos)
            pos += 5
            if pos + size > len(data):
                raise QmError("a damaged language file: it ends too early")
            sections.append((tag, data[pos:pos + size]))
            pos += size
        return sections

    @staticmethod
    def _read_messages(data: bytes) -> list[list[tuple[int, bytes | None]]]:
        messages, fields, pos = [], [], 0
        while pos < len(data):
            tag = data[pos]
            pos += 1
            if tag == END:
                messages.append(fields)
                fields = []
                continue
            (size,) = struct.unpack_from(">I", data, pos)
            pos += 4
            if size == NULL:
                fields.append((tag, None))
                continue
            if pos + size > len(data):
                raise QmError("a damaged language file: a text ends too early")
            fields.append((tag, data[pos:pos + size]))
            pos += size
        if fields:
            raise QmError("a damaged language file: the last text isn't closed")
        return messages

    @staticmethod
    def _entry(fields: list[tuple[int, bytes | None]]) -> Entry:
        values = dict(fields)
        if len(values) != len(fields) or TRANSLATION not in values:
            raise QmError("an unexpected language file: a text with several forms, or none")
        context, source, comment = ((values.get(t) or b"").decode("utf-8") for t in (CONTEXT, SOURCE, COMMENT))
        return Entry((context, source, comment), (values[TRANSLATION] or b"").decode("utf-16-be"))

    def _build(self, changes: Mapping[Key, str]) -> bytes:
        body, table = bytearray(), []
        for entry, fields in zip(self.entries, self._messages):
            values = dict(fields)
            table.append((elf_hash((values.get(SOURCE) or b"") + (values.get(COMMENT) or b"")), len(body)))
            for tag, value in fields:
                if tag == TRANSLATION and entry.key in changes:
                    value = changes[entry.key].encode("utf-16-be")
                body.append(tag)
                body += struct.pack(">I", NULL) if value is None else struct.pack(">I", len(value)) + value
            body.append(END)
        hashes = b"".join(struct.pack(">II", *pair) for pair in sorted(table))
        out = bytearray(MAGIC)
        for tag, data in self._sections:
            data = {HASHES: hashes, MESSAGES: bytes(body)}.get(tag, data)
            out += struct.pack(">BI", tag, len(data)) + data
        return bytes(out)

    def build(self, changes: Mapping[Key, str]) -> bytes:
        """The file with *changes* made; read back and checked before it is returned."""
        unknown = set(changes) - set(self.keys)
        if unknown:
            raise QmError(f"no such text in this language file: {sorted(unknown)[0]}")
        data = self._build(changes)
        if QmFile(data).keys != {**self.keys, **changes}:
            raise QmError("the changed language file doesn't read back right")
        return data

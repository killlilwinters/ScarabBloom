"""Reader for DirectX .x files supporting txt, bin, tzip, and bzip (MSZIP)."""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path
from typing import Iterator, List, Tuple, Union


class XNode:
    __slots__ = ("type", "name", "data", "kids", "refs")

    def __init__(self, node_type: str, name: str) -> None:
        self.type = node_type
        self.name = name
        self.data: List[Union[int, float, str]] = []
        self.kids: List[XNode] = []
        self.refs: List[str] = []


def load_x_bytes(path: Union[str, Path]) -> Tuple[str, bytes]:
    raw = Path(path).read_bytes()
    if len(raw) < 16 or raw[:4] != b"xof ":
        raise ValueError(f"Not a valid DirectX .x file: {path}")
    fmt = raw[8:12]
    body = raw[16:]
    if fmt in (b"bzip", b"tzip"):
        chunks: List[bytes] = []
        total_out = 0
        offset = 4  # u32 total uncompressed size, then MSZIP blocks
        history = b""
        while offset + 4 <= len(body):
            uncompressed_size, compressed_size = struct.unpack_from("<HH", body, offset)
            offset += 4
            if body[offset : offset + 2] != b"CK":
                raise ValueError(f"Invalid MSZIP block header at offset {offset} in {path}")
            decompressor = (
                zlib.decompressobj(-15, zdict=history)
                if history
                else zlib.decompressobj(-15)
            )
            block = decompressor.decompress(body[offset + 2 : offset + compressed_size])
            if len(block) != uncompressed_size:
                raise ValueError(
                    f"MSZIP block size mismatch in {path}: got {len(block)}, expected {uncompressed_size}"
                )
            offset += compressed_size
            chunks.append(block)
            total_out += len(block)
            if len(block) >= 32768:
                history = block[-32768:]
            else:
                history = (history + block)[-32768:]
        body = b"".join(chunks)
    kind = "bin" if fmt in (b"bin ", b"bzip") else "txt"
    return kind, body


def _tokens_bin(data: bytes) -> Iterator[Tuple[str, object]]:
    offset = 0
    length = len(data)
    unpack_from = struct.unpack_from
    simple_tokens = {10: "{", 11: "}", 14: "[", 15: "]", 31: "template"}
    while offset + 2 <= length:
        (tok,) = unpack_from("<H", data, offset)
        offset += 2
        if tok == 1:
            (str_len,) = unpack_from("<I", data, offset)
            yield ("name", data[offset + 4 : offset + 4 + str_len].decode("latin1"))
            offset += 4 + str_len
        elif tok == 2:
            (str_len,) = unpack_from("<I", data, offset)
            yield ("str", data[offset + 4 : offset + 4 + str_len].decode("latin1"))
            offset += 4 + str_len + 2
        elif tok == 3:
            yield ("ints", list(unpack_from("<I", data, offset)))
            offset += 4
        elif tok == 5:
            yield ("guid", data[offset : offset + 16])
            offset += 16
        elif tok == 6:
            (count,) = unpack_from("<I", data, offset)
            yield ("ints", list(unpack_from(f"<{count}I", data, offset + 4)))
            offset += 4 + 4 * count
        elif tok == 7:
            (count,) = unpack_from("<I", data, offset)
            yield ("floats", list(unpack_from(f"<{count}f", data, offset + 4)))
            offset += 4 + 4 * count
        elif tok == 0:
            return
        else:
            yield (simple_tokens.get(tok, f"t{tok}"), None)


_TXT_TOKEN_RE = re.compile(
    r'"([^"]*)"|<([^>]*)>|([{}\[\]])|'
    r'(-?\d+\.\d*(?:[eE][-+]?\d+)?|-?\d+[eE][-+]?\d+)|'
    r'(-?\d+)(?![\w])|([A-Za-z_][\w.\-]*)'
)


def _tokens_txt(data: bytes) -> Iterator[Tuple[str, object]]:
    text = re.sub(r"(//|#)[^\n]*", "", data.decode("latin1"))
    for m in _TXT_TOKEN_RE.finditer(text):
        if m[1] is not None:
            yield ("str", m[1])
        elif m[2] is not None:
            yield ("guid", m[2])
        elif m[3]:
            yield (m[3], None)
        elif m[4]:
            yield ("floats", [float(m[4])])
        elif m[5]:
            yield ("ints", [int(m[5])])
        else:
            yield ("template" if m[6] == "template" else "name", m[6])


def parse_x(path: Union[str, Path]) -> XNode:
    kind, body = load_x_bytes(path)
    tokens = list(_tokens_bin(body) if kind == "bin" else _tokens_txt(body))
    idx = 0
    n_tokens = len(tokens)
    root = XNode("root", "")
    stack = [root]

    while idx < n_tokens:
        tok_type, val = tokens[idx]
        if tok_type == "template":
            while idx < n_tokens and tokens[idx][0] != "}":
                idx += 1
        elif tok_type == "name":
            name = ""
            j = idx + 1
            if j < n_tokens and tokens[j][0] == "name":
                name = str(tokens[j][1])
                j += 1
            if j < n_tokens and tokens[j][0] == "{":
                node = XNode(str(val), name)
                stack[-1].kids.append(node)
                stack.append(node)
                idx = j
        elif tok_type == "{":
            if idx + 1 < n_tokens and tokens[idx + 1][0] == "name":
                stack[-1].refs.append(str(tokens[idx + 1][1]))
            while idx < n_tokens and tokens[idx][0] != "}":
                idx += 1
        elif tok_type == "}":
            stack.pop()
        elif tok_type in ("ints", "floats"):
            stack[-1].data.extend(val)  # type: ignore[arg-type]
        elif tok_type == "str":
            stack[-1].data.append(str(val))
        idx += 1

    if len(stack) != 1:
        raise ValueError(f"Unbalanced braces while parsing .x file: {path}")
    return root


def walk_x(node: XNode) -> Iterator[XNode]:
    yield node
    for child in node.kids:
        yield from walk_x(child)

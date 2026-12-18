"""A camera frame an eighth of its size, colour and all, in plain Python.

In a baseline JPEG each 8 x 8 block's first (DC) coefficient is the block's average, so decoding
only those gives the picture at an eighth of its width and height: 160 x 120 from the lamp's
1280 x 960 frames, brightness and colour. The rest of each block (its AC coefficients) must still
be read to find where the next block starts, but only skipped: their Huffman codes are looked up
several at a time in a table over the next 16 bits, and their values are never made.

Python's standard library only: a program deployed on the lamp may bring no numpy, Pillow or
compiled code. What it can't decode honestly (a progressive, lossless, arithmetic-coded, 12-bit,
CMYK or broken JPEG) is a `JpegError`, never a wrong picture.
"""

from __future__ import annotations

import re
import sys
from array import array
from dataclasses import dataclass

# Start-of-frame markers this reads: baseline, and extended sequential Huffman (8-bit only).
_SEQUENTIAL = (0xC0, 0xC1)
_PROGRESSIVE = (0xC2, 0xC6, 0xCA, 0xCE)
_OTHER_FRAMES = (0xC3, 0xC5, 0xC7, 0xC9, 0xCB, 0xCD, 0xCF)  # lossless, hierarchical, arithmetic
_MOST_PIXELS = 4096 * 4096
# Where a scan's coded data ends: a marker other than a restart (FF 00 is a stuffed FF).
_SCAN_END = re.compile(rb"\xff+[^\x00\xd0-\xd7\xff]")
_RESTART = re.compile(rb"\xff+[\xd0-\xd7]")
_EOB_ADVANCE = 100  # a chunk of AC codes ending with the block's end moves past its last coefficient


class JpegError(ValueError):
    """A JPEG this can't decode honestly."""


@dataclass
class Small:
    """A frame's 8 x 8 blocks' averages: `width` x `height` values a channel, row by row, each 0 to
    255. `cb` and `cr` are the colour, repeated to the brightness's grid where the JPEG keeps
    colour at a coarser one (128 is no colour); a grey JPEG's are all 128. `pixels` is the frame's
    own size."""

    width: int
    height: int
    y: list[int]
    cb: list[int]
    cr: list[int]
    pixels: tuple[int, int]


# Huffman tables ---------------------------------------------------------------------------------


def _codes(counts: bytes, symbols: bytes) -> list[tuple[int, int, int]]:
    """(code, length, symbol) of a canonical Huffman table (JPEG C.2), refusing one whose codes
    overflow their length or take the all-ones code of a length."""
    out, code, k = [], 0, 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            out.append((code, length, symbols[k]))
            code += 1
            k += 1
        if code >= 1 << length:
            raise JpegError("a broken JPEG: a Huffman table is wrong")
        code <<= 1
    return out


def _extend(raw: int, size: int) -> int:
    """A coefficient's value from its `size` bits (JPEG F.2.2.1)."""
    return raw - (1 << size) + 1 if size and raw < 1 << (size - 1) else raw


class _DcTable:
    """For each 16 bits: the DC difference and the bits it takes, packed as difference * 32 + bits,
    when the code and its value fit in the 16; else length << 9 | size << 5 (low bits 0), for the
    slow way; 0 where no code starts (broken data)."""

    def __init__(self, counts: bytes, symbols: bytes) -> None:
        fast = [0] * 65536
        for code, length, size in _codes(counts, symbols):
            if size > 11:
                raise JpegError("a broken JPEG: a DC size past 11 bits")
            start, span = code << (16 - length), 1 << (16 - length)
            if length + size <= 16:
                rest = 16 - length - size
                for raw in range(1 << size):
                    at = start + (raw << rest)
                    fast[at:at + (1 << rest)] = [_extend(raw, size) * 32 + length + size] * (1 << rest)
            else:
                fast[start:start + span] = [length << 9 | size << 5] * span
        self.fast = fast


class _AcTable:
    """`fast`: for each 16 bits, the AC codes that fit in them, in a row, up to and including the
    block's end: (bits, advance, need). `advance` is how many coefficients they move on (plus
    _EOB_ADVANCE if they end the block); they may be taken only while the block is at
    coefficient `need` or before, so none runs past the 63rd. `need` is -1 where not even one
    code and its value fit: the slow way then, one code at a time with `single` (length << 8 |
    symbol, 0 where no code starts)."""

    def __init__(self, counts: bytes, symbols: bytes) -> None:
        single = [0] * 65536
        for code, length, symbol in _codes(counts, symbols):
            start, span = code << (16 - length), 1 << (16 - length)
            single[start:start + span] = [length << 8 | symbol] * span
        self.single = single
        none = (0, 0, 64)
        shared: dict[tuple[int, int, int], tuple[int, int, int]] = {none: none}
        # by_bits[n][v]: the codes that fit in the n bits v, built up from fewer bits
        by_bits: list[list[tuple[int, int, int]]] = [[none]]
        for n in range(1, 17):
            row = []
            for v in range(1 << n):
                entry = single[(v << (16 - n)) & 0xFFFF]
                length, rs = entry >> 8, entry & 255
                size = rs & 15
                if not entry or length + size > n:
                    row.append(none)
                    continue
                if rs == 0:  # the block's end
                    chunk = (length, _EOB_ADVANCE, 63)
                elif size == 0 and rs != 0xF0:  # no such code in a baseline JPEG: the slow way says so
                    row.append(none)
                    continue
                else:
                    step = 16 if rs == 0xF0 else (rs >> 4) + 1
                    used = length + size
                    bits, advance, need = by_bits[n - used][v & ((1 << (n - used)) - 1)]
                    chunk = (used + bits, step + advance, need - step)
                row.append(shared.setdefault(chunk, chunk))
            by_bits.append(row)
        self.fast = [entry if entry[0] else (0, 0, -1) for entry in by_bits[16]]


_TABLES: dict[bytes, _DcTable | _AcTable] = {}  # by their DHT bytes: a camera sends the same ones every frame

# The standard's example tables (T.81 K.3), which a camera's motion-JPEG frames use without
# carrying them (as libjpeg does, these stand in for a table a scan names that the file lacks):
# (DC or AC, number): (counts of each code length, symbols).
_STANDARD = {
    (0, 0): ("00010501010101010100000000000000", "000102030405060708090a0b"),
    (0, 1): ("00030101010101010101010000000000", "000102030405060708090a0b"),
    (1, 0): ("0002010303020403050504040000017d",
             "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a"
             "3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a9293949596"
             "9798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2"
             "f3f4f5f6f7f8f9fa"),
    (1, 1): ("00020102040403040705040400010277",
             "000102031104052131061241510761711322328108144291a1b1c109233352f0156272d10a162434e125f11718191a26272829"
             "2a35363738393a434445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a929394"
             "95969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9ea"
             "f2f3f4f5f6f7f8f9fa"),
}


def _standard(kind: int, number: int) -> _DcTable | _AcTable | None:
    found = _STANDARD.get((kind, number))
    return None if found is None else _table(kind, bytes.fromhex(found[0]), bytes.fromhex(found[1]))


def _table(kind: int, counts: bytes, symbols: bytes) -> _DcTable | _AcTable:
    key = bytes([kind]) + counts + symbols
    table = _TABLES.get(key)
    if table is None:
        if len(_TABLES) > 16:
            _TABLES.clear()
        table = _TABLES[key] = _DcTable(counts, symbols) if kind == 0 else _AcTable(counts, symbols)
    return table


# The coded data ---------------------------------------------------------------------------------


def _words(data: bytes) -> list[int]:
    """For each byte of `data`, the 32 bits from it on (1s past its end, as JPEG pads)."""
    n = len(data)
    padded = data + b"\xff" * 8
    words: list[int] = [0] * n
    for k in range(4):
        count = (n - k + 3) // 4
        if count <= 0:
            continue
        a = array("I")
        if a.itemsize != 4:  # pragma: no cover (every platform Python runs on today)
            a = array("L")
        a.frombytes(padded[k:k + 4 * count])
        if sys.byteorder == "little":
            a.byteswap()
        words[k::4] = a
    return words


def _slow_dc(words: list[int], p: int, entry: int) -> tuple[int, int]:
    if not entry:
        raise JpegError("a broken JPEG: no DC code there")
    p += entry >> 9
    size = (entry >> 5) & 15
    raw = (words[p >> 3] >> (32 - (p & 7) - size)) & ((1 << size) - 1)
    return p + size, _extend(raw, size)


def _slow_ac(words: list[int], p: int, k: int, single: list[int]) -> tuple[int, int]:
    entry = single[(words[p >> 3] >> (16 - (p & 7))) & 0xFFFF]
    if not entry:
        raise JpegError("a broken JPEG: no AC code there")
    p += entry >> 8
    rs = entry & 255
    if rs == 0:
        return p, 64
    if rs == 0xF0:
        k += 16
    elif rs & 15:
        k += (rs >> 4) + 1
        p += rs & 15
    else:
        raise JpegError("a broken JPEG: an AC code a baseline JPEG hasn't")
    if k > 64:
        raise JpegError("a broken JPEG: an AC run past the block's end")
    return p, k


def _decode_scan(words: list[int], starts: list[int], ends: list[int], restart: int, units: int,
                 plan: list[tuple[int, _DcTable, _AcTable]], count: int) -> list[list[int]]:
    """The DC values (not yet scaled) of each of the scan's `count` components, in the order its
    blocks come: `units` units, each `plan`'s blocks (component, DC table, AC table)."""
    outs: list[list[int]] = [[] for _ in range(count)]
    blocks = [(outs[c].append, c, dc.fast, ac.fast, ac.single) for c, dc, ac in plan]
    interval = restart or units
    pred = [0] * count
    segment = 0
    p = starts[0]
    try:
        for first in range(0, units, interval):
            if first:
                if p > ends[segment]:
                    raise JpegError("a broken JPEG: a restart interval's data ends too soon")
                segment += 1
                if segment == len(starts):
                    raise JpegError("a broken JPEG: a restart marker is missing")
                p = starts[segment]
                pred = [0] * count
            for _ in range(min(interval, units - first)):
                for put, c, dc, ac, single in blocks:
                    e = dc[(words[p >> 3] >> (16 - (p & 7))) & 0xFFFF]
                    t = e & 31
                    if t:
                        p += t
                        d = pred[c] + (e >> 5)
                    else:
                        p, diff = _slow_dc(words, p, e)
                        d = pred[c] + diff
                    pred[c] = d
                    put(d)
                    k = 1
                    while k < 64:
                        bits, advance, need = ac[(words[p >> 3] >> (16 - (p & 7))) & 0xFFFF]
                        if k <= need:
                            p += bits
                            k += advance
                        else:
                            p, k = _slow_ac(words, p, k, single)
    except IndexError:
        raise JpegError("a broken JPEG: its data ends too soon") from None
    if p > ends[segment]:
        raise JpegError("a broken JPEG: its data ends too soon")
    return outs


# The file ---------------------------------------------------------------------------------------


@dataclass
class _Component:
    id: int
    h: int
    v: int
    quant: int


def decode(data: bytes) -> Small:
    """The frame's blocks' averages (see `Small`). JpegError for what this doesn't decode."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"a JPEG is bytes, not {type(data).__name__}")
    data = bytes(data)
    if data[:2] != b"\xff\xd8":
        raise JpegError("not a JPEG")
    quant: dict[int, int] = {}
    tables: dict[tuple[int, int], _DcTable | _AcTable] = {}
    comps: list[_Component] = []
    width = height = restart = 0
    jfif, adobe = False, -1
    decoded: dict[int, list[int]] = {}  # component id: its DC values, raster order over its blocks
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            raise JpegError("a broken JPEG: lost its markers")
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xD9:
            break
        length = data[i + 2] << 8 | data[i + 3]
        if length < 2 or i + 2 + length > n:
            raise JpegError("a broken JPEG: a segment's length is wrong")
        seg = data[i + 4:i + 2 + length]
        i += 2 + length
        if marker == 0xDB:
            _quantisation(seg, quant)
        elif marker == 0xC4:
            _huffman(seg, tables)
        elif marker in _SEQUENTIAL:
            if comps:
                raise JpegError("a broken JPEG: two frame headers")
            width, height, comps = _frame(seg, quant)
        elif marker in _PROGRESSIVE:
            raise JpegError("a progressive JPEG: only a baseline (sequential) JPEG is read here")
        elif marker in _OTHER_FRAMES:
            raise JpegError("a lossless, hierarchical or arithmetic-coded JPEG: only a baseline one is read here")
        elif marker == 0xDD:
            if len(seg) != 2:
                raise JpegError("a broken JPEG: a restart interval's length is wrong")
            restart = seg[0] << 8 | seg[1]
        elif marker == 0xE0 and seg[:5] == b"JFIF\x00":
            jfif = True
        elif marker == 0xEE and seg[:5] == b"Adobe" and len(seg) >= 12:
            adobe = seg[11]
        elif marker == 0xDA:
            if not comps:
                raise JpegError("a broken JPEG: a scan before its frame header")
            _colours(comps, jfif, adobe)
            i = _scan(data, i, seg, width, height, comps, quant, tables, restart, decoded)
    if not comps or comps[0].id not in decoded:
        raise JpegError("a JPEG with no picture in it")
    return _small(width, height, comps, decoded)


def _quantisation(seg: bytes, quant: dict[int, int]) -> None:
    j = 0
    while j < len(seg):
        precision, table = seg[j] >> 4, seg[j] & 15
        end = j + 1 + (64 if precision == 0 else 128)
        if precision > 1 or table > 3 or end > len(seg):
            raise JpegError("a broken JPEG: a quantisation table is wrong")
        quant[table] = seg[j + 1] if precision == 0 else seg[j + 1] << 8 | seg[j + 2]
        if not quant[table]:
            raise JpegError("a broken JPEG: a quantisation step of 0")
        j = end


def _huffman(seg: bytes, tables: dict[tuple[int, int], _DcTable | _AcTable]) -> None:
    j = 0
    while j < len(seg):
        kind, number = seg[j] >> 4, seg[j] & 15
        counts = seg[j + 1:j + 17]
        total = sum(counts)
        symbols = seg[j + 17:j + 17 + total]
        if kind > 1 or number > 3 or len(counts) < 16 or total > 256 or len(symbols) < total:
            raise JpegError("a broken JPEG: a Huffman table is wrong")
        tables[(kind, number)] = _table(kind, counts, symbols)
        j += 17 + total


def _frame(seg: bytes, quant: dict[int, int]) -> tuple[int, int, list[_Component]]:
    count = seg[5] if len(seg) > 5 else 0
    if not count or len(seg) != 6 + 3 * count:
        raise JpegError("a broken JPEG: a frame header is wrong")
    if seg[0] != 8:
        raise JpegError(f"a {seg[0]}-bit JPEG: only an 8-bit one is read here")
    height, width = seg[1] << 8 | seg[2], seg[3] << 8 | seg[4]
    if not width or not height or width * height > _MOST_PIXELS:
        raise JpegError(f"a JPEG of {width} x {height} pixels: from 1 to 16 megapixels are read here")
    comps = []
    for k in range(count):
        cid, sampling, table = seg[6 + 3 * k], seg[7 + 3 * k], seg[8 + 3 * k]
        h, v = sampling >> 4, sampling & 15
        if not (1 <= h <= 4 and 1 <= v <= 4) or table > 3:
            raise JpegError("a broken JPEG: a component's sampling or table is wrong")
        comps.append(_Component(cid, h, v, table))  # its quantisation table's number, for now
    if len({c.id for c in comps}) != count:
        raise JpegError("a broken JPEG: two components with one id")
    return width, height, comps


def _colours(comps: list[_Component], jfif: bool, adobe: int) -> None:
    """As libjpeg reads colours: one component is grey; three are YCbCr unless marked RGB."""
    count, ids = len(comps), [c.id for c in comps]
    if count == 1 or (count == 3 and (jfif or adobe > 0 or (adobe < 0 and ids != [82, 71, 66]))):
        return
    kind = "an RGB one" if count == 3 else ("a CMYK or YCCK one" if count == 4 else f"one of {count} components")
    raise JpegError(f"only a grey or YCbCr JPEG is read here, not {kind}")


def _scan(data: bytes, start: int, seg: bytes, width: int, height: int, comps: list[_Component],
          quant: dict[int, int], tables: dict, restart: int, decoded: dict[int, list[int]]) -> int:
    """Decodes one scan whose coded data starts at `start`; returns where it ends."""
    count = seg[0] if seg else 0
    if not 1 <= count <= 4 or len(seg) != 4 + 2 * count:
        raise JpegError("a broken JPEG: a scan header is wrong")
    if (seg[-3], seg[-2], seg[-1]) != (0, 63, 0):
        raise JpegError("a progressive JPEG: only a baseline (sequential) JPEG is read here")
    by_id = {c.id: c for c in comps}
    most_h, most_v = max(c.h for c in comps), max(c.v for c in comps)
    members: list[_Component] = []
    plan: list[tuple[int, _DcTable, _AcTable]] = []
    for k in range(count):
        cid, selectors = seg[1 + 2 * k], seg[2 + 2 * k]
        comp = by_id.get(cid)
        if comp is None or comp in members:
            raise JpegError("a broken JPEG: a scan of a component its frame hasn't, or of one twice")
        if comp.quant not in quant:
            raise JpegError(f"a broken JPEG: no quantisation table {comp.quant}")
        dc = tables.get((0, selectors >> 4)) or _standard(0, selectors >> 4)
        ac = tables.get((1, selectors & 15)) or _standard(1, selectors & 15)
        if not isinstance(dc, _DcTable) or not isinstance(ac, _AcTable):
            raise JpegError("a broken JPEG: a scan's Huffman table is missing")
        members.append(comp)
        blocks = 1 if count == 1 else comp.h * comp.v
        plan += [(k, dc, ac)] * blocks
    if count > 1 and len(plan) > 10:
        raise JpegError("a broken JPEG: more than 10 blocks in a unit")
    if count == 1:
        comp = members[0]
        across = -(-(-(-width * comp.h // most_h)) // 8)
        down = -(-(-(-height * comp.v // most_v)) // 8)
    else:
        across, down = -(-width // (8 * most_h)), -(-height // (8 * most_v))
    # The coded data: to the next marker that isn't a restart, unstuffed, the restart intervals
    # one after another, each starting on a byte.
    found = _SCAN_END.search(data, start)
    end = found.start() if found else len(data)
    raw = data[start:end]
    parts = _RESTART.split(raw) if restart else [raw]
    parts = [part.replace(b"\xff\x00", b"\xff") for part in parts]
    starts, ends, at = [], [], 0
    for part in parts:
        starts.append(at * 8)
        at += len(part)
        ends.append(at * 8)
    outs = _decode_scan(_words(b"".join(parts)), starts, ends, restart, across * down, plan, count)
    for k, comp in enumerate(members):
        if count == 1:
            decoded[comp.id] = (outs[k], across, quant[comp.quant])
        else:
            decoded[comp.id] = (_raster(outs[k], across, down, comp.h, comp.v), across * comp.h, quant[comp.quant])
    return end


def _raster(values: list[int], across: int, down: int, h: int, v: int) -> list[int]:
    """An interleaved scan's values of one component (h x v blocks a unit, units row by row) in
    raster order over its blocks."""
    if h == v == 1:
        return values
    stride = across * h
    out = [0] * (stride * down * v)
    for by in range(v):
        for bx in range(h):
            seq = values[by * h + bx::h * v]
            for my in range(down):
                row = (my * v + by) * stride
                out[row + bx:row + stride:h] = seq[my * across:(my + 1) * across]
    return out


def _small(width: int, height: int, comps: list[_Component], decoded: dict[int, tuple[list[int], int, int]]) -> Small:
    """The brightness on its own blocks' grid, and the colour sampled to it."""
    most_h, most_v = max(c.h for c in comps), max(c.v for c in comps)
    luma = comps[0]
    across = -(-(-(-width * luma.h // most_h)) // 8)
    down = -(-(-(-height * luma.v // most_v)) // 8)

    def channel(comp: _Component) -> list[int]:
        values, stride, step = decoded[comp.id]
        xs = [x * comp.h // luma.h for x in range(across)]
        out: list[int] = []
        for y in range(down):
            start = (y * comp.v // luma.v) * stride
            row = values[start:start + stride]
            if comp is luma:
                out += row[:across]
            else:
                out += [row[x] for x in xs]
        return [0 if v < 0 else 255 if v > 255 else v for v in [(d * step + 4 >> 3) + 128 for d in out]]

    y = channel(luma)
    if len(comps) >= 3 and comps[1].id in decoded and comps[2].id in decoded:
        cb, cr = channel(comps[1]), channel(comps[2])
    else:
        cb = cr = [128] * len(y)
    return Small(across, down, y, cb, cr, (width, height))

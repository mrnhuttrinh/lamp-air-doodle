"""A QR code of the page's link, as text, so a phone's camera opens the pad: Python's standard
library only, as a program deployed on the lamp may use nothing else.

Byte mode, error correction level L, versions 1 to 10 (up to 271 bytes: a link fits in a few).
The steps are the QR standard's (ISO/IEC 18004): the bits, Reed-Solomon codewords per block,
interleaved, placed in the zigzag around the function patterns, then the mask with the lowest
penalty. tests/ compare the modules with another encoder's when it is installed.
"""

from __future__ import annotations

# Error correction level L, by version (index 0 unused)
_ECC_PER_BLOCK = [0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18]
_BLOCKS = [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4]
_L_FORMAT = 1  # level L's two format bits


def matrix(text: str, mask: int | None = None) -> list[list[bool]]:
    """The modules, rows top to bottom, True for dark."""
    data = text.encode()
    version = next((v for v in range(1, 11) if 4 + _count_bits(v) + 8 * len(data) <= _data_codewords(v) * 8), None)
    if version is None:
        raise ValueError(f"too long for a small QR code: {len(data)} bytes")
    code = _Code(version)
    code.place(_interleaved(_codewords(data, version), version))
    masks = range(8) if mask is None else [mask]
    best = min(masks, key=code.penalty_with)
    return code.masked(best)


def text_lines(text: str, quiet: int = 4) -> list[str]:
    """The code as lines of block characters, two rows of modules a line, the light modules
    drawn (a terminal's text is light on dark): most phones' cameras read it off the screen."""
    modules = matrix(text)
    size = len(modules) + 2 * quiet

    def light(x: int, y: int) -> bool:
        x, y = x - quiet, y - quiet
        inside = 0 <= x < len(modules) and 0 <= y < len(modules)
        return not (inside and modules[y][x])

    lines = []
    for y in range(0, size, 2):
        row = []
        for x in range(size):
            top, bottom = light(x, y), y + 1 < size and light(x, y + 1)
            row.append("█" if top and bottom else "▀" if top else "▄" if bottom else " ")
        lines.append("".join(row))
    return lines


# The data -------------------------------------------------------------------------------------


def _count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def _raw_modules(version: int) -> int:
    """The modules left for data and its error correction, all function patterns taken out."""
    result = (16 * version + 128) * version + 64
    if version >= 2:
        aligns = version // 7 + 2
        result -= (25 * aligns - 10) * aligns - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version: int) -> int:
    return _raw_modules(version) // 8 - _ECC_PER_BLOCK[version] * _BLOCKS[version]


def _codewords(data: bytes, version: int) -> list[int]:
    bits: list[int] = []

    def put(value: int, length: int) -> None:
        bits.extend((value >> i) & 1 for i in reversed(range(length)))

    put(0b0100, 4)  # byte mode
    put(len(data), _count_bits(version))
    for byte in data:
        put(byte, 8)
    capacity = _data_codewords(version) * 8
    put(0, min(4, capacity - len(bits)))  # the terminator
    put(0, -len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < capacity // 8:
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    return words


def _gf_times(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_times(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_times(root, 0x02)
    return result


def _remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coefficient in enumerate(divisor):
            result[i] ^= _gf_times(coefficient, factor)
    return result


def _interleaved(data: list[int], version: int) -> list[int]:
    blocks_n, ecc_n = _BLOCKS[version], _ECC_PER_BLOCK[version]
    raw = _raw_modules(version) // 8
    short_n = blocks_n - raw % blocks_n
    short_len = raw // blocks_n
    divisor = _divisor(ecc_n)
    blocks, k = [], 0
    for i in range(blocks_n):
        part = data[k:k + short_len - ecc_n + (0 if i < short_n else 1)]
        k += len(part)
        ecc = _remainder(part, divisor)
        if i < short_n:
            part = part + [0]  # a place holder, so the blocks line up; never sent
        blocks.append(part + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, block in enumerate(blocks):
            if i != short_len - ecc_n or j >= short_n:
                out.append(block[i])
    return out


# The symbol -----------------------------------------------------------------------------------


class _Code:
    def __init__(self, version: int) -> None:
        self.version = version
        self.size = version * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]
        self._function_patterns()

    def _set(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x] = dark
        self.fixed[y][x] = True

    def _function_patterns(self) -> None:
        size = self.size
        for i in range(size):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < size and 0 <= y < size:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        places = self._alignment_places()
        last = len(places) - 1
        for i, ax in enumerate(places):
            for j, ay in enumerate(places):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue  # the finders are there
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self._format(0)  # reserved now, drawn for real with the chosen mask
        if self.version >= 7:
            remainder = self.version
            for _ in range(12):
                remainder = (remainder << 1) ^ ((remainder >> 11) * 0x1F25)
            bits = self.version << 12 | remainder
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = size - 11 + i % 3, i // 3
                self._set(a, b, bit)
                self._set(b, a, bit)

    def _alignment_places(self) -> list[int]:
        if self.version == 1:
            return []
        aligns = self.version // 7 + 2
        step = (self.version * 8 + aligns * 3 + 5) // (aligns * 4 - 4) * 2
        return sorted([self.size - 7 - i * step for i in range(aligns - 1)] + [6])

    def _format(self, mask: int) -> None:
        data = _L_FORMAT << 3 | mask
        remainder = data
        for _ in range(10):
            remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
        bits = (data << 10 | remainder) ^ 0x5412
        bit = [(bits >> i) & 1 == 1 for i in range(15)]
        size = self.size
        for i in range(6):
            self._set(8, i, bit[i])
        self._set(8, 7, bit[6])
        self._set(8, 8, bit[7])
        self._set(7, 8, bit[8])
        for i in range(9, 15):
            self._set(14 - i, 8, bit[i])
        for i in range(8):
            self._set(size - 1 - i, 8, bit[i])
        for i in range(8, 15):
            self._set(8, size - 15 + i, bit[i])
        self._set(8, size - 8, True)  # the dark module

    def place(self, words: list[int]) -> None:
        size, i = self.size, 0
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vertical in range(size):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = size - 1 - vertical if upward else vertical
                    if not self.fixed[y][x] and i < len(words) * 8:
                        self.dark[y][x] = (words[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def masked(self, mask: int) -> list[list[bool]]:
        rule = _MASKS[mask]
        self._format(mask)
        return [[self.dark[y][x] ^ (not self.fixed[y][x] and rule(x, y)) for x in range(self.size)] for y in range(self.size)]

    def penalty_with(self, mask: int) -> int:
        return _penalty(self.masked(mask))


_MASKS = [
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]

_FINDER_LIKE = ([True, False, True, True, True, False, True, False, False, False, False],
                [False, False, False, False, True, False, True, True, True, False, True])


def _penalty(modules: list[list[bool]]) -> int:
    """The standard's four penalties: runs of five or more, 2x2 blocks, finder look-alikes and
    an uneven share of dark."""
    size, score = len(modules), 0
    lines = modules + [list(column) for column in zip(*modules)]
    for line in lines:
        run = 1
        for a, b in zip(line, line[1:]):
            if a == b:
                run += 1
            else:
                score += run - 2 if run >= 5 else 0
                run = 1
        score += run - 2 if run >= 5 else 0
        for i in range(size - 10):
            if line[i:i + 11] in _FINDER_LIKE:
                score += 40
    for y in range(size - 1):
        for x in range(size - 1):
            if modules[y][x] == modules[y][x + 1] == modules[y + 1][x] == modules[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, modules))
    total = size * size
    score += 10 * (abs(dark * 20 - total * 10) // total)
    return score

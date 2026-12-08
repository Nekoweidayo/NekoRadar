"""Tiny QR code encoder (byte mode, error correction level M, versions 1-10).

Enough for Steam sign-in links (~40 characters). Stdlib only; returns an SVG.
"""
from __future__ import annotations

# (ec codewords per block, [(block count, data codewords per block), ...]) for level M
_BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
          7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}

# GF(256) with the QR polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def rs_ecc(data: list[int], n: int) -> list[int]:
    """Reed-Solomon error correction codewords."""
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _mul(g, _EXP[i])
        gen = nxt
    rem = list(data) + [0] * n
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _mul(gen[j], coef)
    return rem[len(data):]


def _bch(value: int, poly: int, bits: int) -> int:
    v = value << bits
    top = poly.bit_length() - 1
    while v.bit_length() > top:
        v ^= poly << (v.bit_length() - poly.bit_length())
    return (value << bits) | v


def format_bits(mask: int) -> int:
    """15-bit format information for level M (indicator 00) and the given mask."""
    return _bch((0b00 << 3) | mask, 0x537, 10) ^ 0x5412


def _codewords(data: bytes, version: int) -> list[int]:
    ec, groups = _BLOCKS[version]
    capacity = sum(c * d for c, d in groups)
    bits: list[int] = []

    def put(value: int, length: int) -> None:
        bits.extend((value >> i) & 1 for i in range(length - 1, -1, -1))

    put(0b0100, 4)
    put(len(data), 8 if version < 10 else 16)
    for b in data:
        put(b, 8)
    put(0, min(4, capacity * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    while len(words) < capacity:
        words.append(pad[(len(words) - len(bits) // 8) % 2])
    blocks, pos = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[pos:pos + size])
            pos += size
    eccs = [rs_ecc(b, ec) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec):
        out += [e[i] for e in eccs]
    return out


_MASKS = [
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0, lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _base(version: int):
    n = 17 + 4 * version
    m = [[None] * n for _ in range(n)]  # None = data module, True/False = function module

    def finder(r0, c0):
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < n and 0 <= cc < n:
                    m[rr][cc] = (0 <= r <= 6 and 0 <= c <= 6 and
                                 (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)))
    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)
    for i in range(8, n - 8):
        m[6][i] = m[i][6] = i % 2 == 0
    pos = _ALIGN[version]
    for r in pos:
        for c in pos:
            if (r, c) in ((pos[0], pos[0]), (pos[0], pos[-1]), (pos[-1], pos[0])):
                continue  # these overlap the finder patterns
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    m[r + dr][c + dc] = max(abs(dr), abs(dc)) != 1
    # reserve format areas (filled later) and the dark module
    for i in range(9):
        if m[8][i] is None:
            m[8][i] = False
        if m[i][8] is None:
            m[i][8] = False
    for i in range(8):
        m[8][n - 1 - i] = False
        m[n - 1 - i][8] = False
    m[n - 8][8] = True
    if version >= 7:
        v = _bch(version, 0x1F25, 12)
        for i in range(18):
            bit = (v >> i) & 1 == 1
            m[i // 3][n - 11 + i % 3] = bit
            m[n - 11 + i % 3][i // 3] = bit
    return m


def _place(m, codewords: list[int], version: int):
    n = len(m)
    bits = [(w >> (7 - i)) & 1 for w in codewords for i in range(8)] + [0] * _REMAINDER[version]
    data = [[False] * n for _ in range(n)]
    is_data = [[m[r][c] is None for c in range(n)] for r in range(n)]
    k, up, col = 0, True, n - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for c in (col, col - 1):
                if is_data[r][c]:
                    data[r][c] = k < len(bits) and bits[k] == 1
                    k += 1
        up = not up
        col -= 2
    return data, is_data


def _apply(m, data, is_data, mask: int):
    n = len(m)
    out = [[data[r][c] ^ _MASKS[mask](r, c) if is_data[r][c] else bool(m[r][c]) for c in range(n)]
           for r in range(n)]
    _write_format(out, format_bits(mask))
    return out


def _write_format(out, f: int) -> None:
    n = len(out)
    bit = lambda i: (f >> i) & 1 == 1  # noqa: E731
    for i in range(6):
        out[i][8] = bit(i)
    out[7][8] = bit(6)
    out[8][8] = bit(7)
    out[8][7] = bit(8)
    for i in range(9, 15):
        out[8][14 - i] = bit(i)
    for i in range(8):
        out[8][n - 1 - i] = bit(i)
    for i in range(8, 15):
        out[n - 15 + i][8] = bit(i)
    out[n - 8][8] = True


def _penalty(m) -> int:
    n = len(m)
    score = 0
    for grid in (m, [list(x) for x in zip(*m)]):
        for row in grid:
            run, prev = 0, None
            for v in row:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run, prev = 1, v
            if run >= 5:
                score += run - 2
            s = "".join("1" if v else "0" for v in row)
            score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for r in range(n - 1):
        for c in range(n - 1):
            if m[r][c] == m[r + 1][c] == m[r][c + 1] == m[r + 1][c + 1]:
                score += 3
    dark = sum(v for row in m for v in row)
    score += abs(dark * 20 - n * n * 10) // (n * n) * 10
    return score


def encode(text: str) -> list[list[bool]]:
    data = text.encode("utf-8")
    for version in range(1, 11):
        if len(data) + 2 + (version >= 10) <= sum(c * d for c, d in _BLOCKS[version][1]):
            break
    else:
        raise ValueError("文字太長，無法產生 QR Code")
    base = _base(version)
    data_bits, is_data = _place(base, _codewords(data, version), version)
    options = [_apply(base, data_bits, is_data, mask) for mask in range(8)]
    return min(options, key=_penalty)


def svg(text: str, scale: int = 6, border: int = 4, dark: str = "#000", light: str = "#fff") -> str:
    m = encode(text)
    n = len(m) + border * 2
    path = "".join(f"M{c + border},{r + border}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" height="{n * scale}" '
            f'shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="{light}"/>'
            f'<path d="{path}" fill="{dark}"/></svg>')

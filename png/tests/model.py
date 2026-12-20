#!/usr/bin/env python3
"""A second implementation of the decoder's rules, in Python.

It was written to try the tests before the Rattle compiler was built, and follows the first draft of
the Rattle sources function by function. The Rattle code has since been reshaped for its proofs
(chunks by index, a row at a time), so this is no longer a mirror of it, only of the same rules.
compare.py should report 0 failures for it too.

It reads a PNG file on standard input and writes a PAM file, with pngdec's exit statuses.
"""

import sys
import zlib

SIGNATURE = bytes([137, 80, 78, 71, 13, 10, 26, 10])
IHDR, PLTE, IDAT, IEND = 0x49484452, 0x504C5445, 0x49444154, 0x49454E44
GRAY, RGB, PALETTE, GRAY_ALPHA, RGBA = 0, 2, 3, 4, 6
MOST_RATIO = 1032


# crc32/src/lib.rt
def shift(value):
    return (value // 2) ^ 0xEDB88320 if value % 2 == 1 else value // 2


def step(crc, byte):
    value = crc ^ byte
    for _ in range(8):
        value = shift(value)
    return value


def crc32(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc = step(crc, byte)
    return crc ^ 0xFFFFFFFF


# chunks.rt
def big_endian(data, at):
    return data[at] << 24 | data[at + 1] << 16 | data[at + 2] << 8 | data[at + 3]


def next_chunk(rest):
    """Gives (kind, data, rest), or None."""
    if len(rest) < 12:
        return None
    length = big_endian(rest, 0)
    if length >= 1 << 31 or length > len(rest) - 12:
        return None
    kind = big_endian(rest, 4)
    data = rest[8:8 + length]
    if crc32(rest[4:8 + length]) != big_endian(rest, 8 + length):
        return None
    return kind, data, rest[12 + length:]


def is_ancillary(kind):
    return kind // (1 << 29) % 2 == 1


# header.rt
def pixel_bytes(color):
    return {RGB: 3, GRAY_ALPHA: 2, RGBA: 4}.get(color, 1)


def parse_header(data):
    """Gives (width, height, color), or None."""
    if len(data) != 13:
        return None
    width, height = big_endian(data, 0), big_endian(data, 4)
    if width == 0 or width >= 1 << 31 or height == 0 or height >= 1 << 31:
        return None
    depth, color, compression, filtering, interlace = data[8], data[9], data[10], data[11], data[12]
    if depth != 8 or compression != 0 or filtering != 0 or interlace != 0:
        return None
    if color not in (GRAY, RGB, PALETTE, GRAY_ALPHA, RGBA):
        return None
    return width, height, color


# unfilter.rt
def distance(x, y):
    return y - x if x < y else x - y


def paeth(left, up, corner):
    to_left = distance(up, corner)
    to_up = distance(left, corner)
    to_corner = distance(left + up, 2 * corner)
    if to_left <= to_up and to_left <= to_corner:
        return left
    if to_up <= to_corner:
        return up
    return corner


def restore(filtering, stored, left, up, corner):
    if filtering == 0:
        return stored
    if filtering == 1:
        return (stored + left) % 256
    if filtering == 2:
        return (stored + up) % 256
    if filtering == 3:
        return (stored + (left + up) // 2) % 256
    return (stored + paeth(left, up, corner)) % 256


def unfilter(filtered, row_bytes, pixel):
    rows = len(filtered) // (1 + row_bytes)
    out = bytearray()
    for row in range(rows):
        start = row * (1 + row_bytes)
        filtering = filtered[start]
        if filtering > 4:
            return None
        for x in range(row_bytes):
            left = out[len(out) - pixel] if x >= pixel else 0
            up = out[len(out) - row_bytes] if row > 0 else 0
            corner = out[len(out) - row_bytes - pixel] if x >= pixel and row > 0 else 0
            out.append(restore(filtering, filtered[start + 1 + x], left, up, corner))
    return out


# palette.rt
def expand(indices, palette):
    pixels = bytearray()
    for index in indices:
        at = index * 3
        if at + 2 >= len(palette):
            return None
        pixels += palette[at:at + 3]
    return pixels


# lib.rt
def body(rest, color):
    """Gives (palette, stream, rest), or None."""
    palette, stream, stage = b"", b"", 0
    while True:
        chunk = next_chunk(rest)
        if chunk is None:
            return None
        kind, data, rest = chunk
        if kind == IEND:
            if len(data) != 0 or stage == 0:
                return None
            if color == PALETTE and len(palette) == 0:
                return None
            return palette, stream, rest
        elif kind == IDAT:
            if stage == 2:
                return None
            stage = 1
            stream += data
        elif kind == PLTE:
            if stage != 0 or len(palette) != 0 or color not in (RGB, PALETTE, RGBA):
                return None
            entries = len(data) // 3
            if len(data) % 3 != 0 or entries == 0 or entries > 256:
                return None
            palette += data
        elif is_ancillary(kind):
            if stage == 1:
                stage = 2
        else:
            return None


def inflate(stream, size):
    """The zlib example's `decompress` into exactly `size` bytes: it refuses bytes after the stream."""
    if size // MOST_RATIO > len(stream):
        return None
    try:
        engine = zlib.decompressobj()
        data = engine.decompress(stream, size + 1)
    except zlib.error:
        return None
    if not engine.eof or engine.unused_data or engine.unconsumed_tail or len(data) != size:
        return None
    return data


def decode(file):
    """Gives (width, height, channels, pixels), or None."""
    if len(file) < 8 or file[:8] != SIGNATURE:
        return None
    first = next_chunk(file[8:])
    if first is None or first[0] != IHDR:
        return None
    header = parse_header(first[1])
    if header is None:
        return None
    width, height, color = header
    found = body(first[2], color)
    if found is None or len(found[2]) != 0:
        return None
    palette, stream, _ = found
    pixel = pixel_bytes(color)
    row_bytes = width * pixel
    filtered = inflate(stream, height * (1 + row_bytes))
    if filtered is None:
        return None
    samples = unfilter(filtered, row_bytes, pixel)
    if samples is None:
        return None
    if color != PALETTE:
        return width, height, pixel, samples
    pixels = expand(samples, palette)
    if pixels is None:
        return None
    return width, height, 3, pixels


# pngdec/src/main.rt
def pam(width, height, channels, pixels):
    kinds = {1: b"GRAYSCALE", 2: b"GRAYSCALE_ALPHA", 3: b"RGB"}
    return b"P7\nWIDTH %d\nHEIGHT %d\nDEPTH %d\nMAXVAL 255\nTUPLTYPE %s\nENDHDR\n" % (
        width, height, channels, kinds.get(channels, b"RGB_ALPHA")) + bytes(pixels)


if __name__ == "__main__":
    image = decode(sys.stdin.buffer.read())
    if image is None:
        sys.exit(2)
    sys.stdout.buffer.write(pam(*image))

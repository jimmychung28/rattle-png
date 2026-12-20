#!/usr/bin/env python3
"""Tests a pngdec binary against Pillow on a folder of PNG files, and on damaged copies of them.

    python3 -I compare.py PNGDEC FOLDER [--mutations N] [--seed S]

For each file it works out from IHDR whether the decoder's scope covers it (8 bits, no interlacing).
- A file in scope that Pillow reads has to decode, with exit status 0, to Pillow's pixels.
- A file out of scope, or one that PngSuite marks as corrupt (its name starts with x), has to be refused with 2.
With --mutations it also damages files, mends the checksums of half of them, and checks that the decoder
never crashes and that whatever it accepts has Pillow's pixels.
"""

import argparse
import io
import pathlib
import random
import struct
import subprocess
import sys
import zlib

from PIL import Image

SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}
MODES = {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}
TUPLE_TYPES = {1: b"GRAYSCALE", 2: b"GRAYSCALE_ALPHA", 3: b"RGB", 4: b"RGB_ALPHA"}


def in_scope(data):
    """Whether IHDR names an image that the decoder takes, and if so its (width, height, channels)."""
    if len(data) < 33 or data[:8] != SIGNATURE or data[12:16] != b"IHDR":
        return None
    width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", data[16:29])
    if depth != 8 or color not in CHANNELS or compression or filtering or interlace:
        return None
    return width, height, CHANNELS[color]


def run(program, data):
    done = subprocess.run([program], input=data, capture_output=True, timeout=120)
    return done.returncode, done.stdout


def parse_pam(output):
    """Gives (width, height, channels, pixels), or raises ValueError."""
    end = output.find(b"ENDHDR\n")
    if not output.startswith(b"P7\n") or end < 0:
        raise ValueError("not a PAM file")
    fields = dict(line.split(b" ", 1) for line in output[3:end].splitlines())
    width, height, depth = int(fields[b"WIDTH"]), int(fields[b"HEIGHT"]), int(fields[b"DEPTH"])
    if fields[b"MAXVAL"] != b"255" or fields[b"TUPLTYPE"] != TUPLE_TYPES.get(depth):
        raise ValueError("unexpected PAM header")
    pixels = output[end + 7:]
    if len(pixels) != width * height * depth:
        raise ValueError("PAM has %d bytes of pixels for %dx%dx%d" % (len(pixels), width, height, depth))
    return width, height, depth, pixels


def reference(data, channels):
    """Pillow's pixels in the decoder's layout, or None if Pillow refuses the file."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return image.size[0], image.size[1], image.convert(MODES[channels]).tobytes()
    except Exception:
        return None


def check(program, name, data, must_agree_on_refusal):
    """Gives a list of complaints about one input."""
    status, output = run(program, data)
    if status not in (0, 2):
        return ["%s: exit status %d" % (name, status)]
    scope = in_scope(data)
    if status == 2:
        if output:
            return ["%s: refused, but wrote %d bytes" % (name, len(output))]
        if must_agree_on_refusal and scope and reference(data, scope[2]):
            return ["%s: refused a file in scope that Pillow reads" % name]
        return []
    if not scope:
        return ["%s: accepted a file out of scope" % name]
    try:
        width, height, depth, pixels = parse_pam(output)
    except (ValueError, KeyError) as error:
        return ["%s: %s" % (name, error)]
    expected = reference(data, scope[2])
    if expected is None:
        # Pillow is stricter in places (and laxer in others), so this is only a note.
        print("note: %s: accepted, but Pillow refuses it" % name)
        return []
    if (width, height, depth) != (expected[0], expected[1], scope[2]):
        return ["%s: decoded as %dx%dx%d, expected %dx%dx%d" % (name, width, height, depth, expected[0], expected[1], scope[2])]
    if pixels != expected[2]:
        differing = sum(1 for a, b in zip(pixels, expected[2]) if a != b)
        return ["%s: %d of %d bytes differ from Pillow" % (name, differing, len(pixels))]
    return []


def mend_checksums(data):
    """Rewrites each chunk's CRC, as far as the chunks can be followed."""
    out = bytearray(data)
    at = 8
    while at + 12 <= len(out):
        length = struct.unpack(">I", out[at:at + 4])[0]
        end = at + 8 + length
        if end + 4 > len(out):
            break
        out[end:end + 4] = struct.pack(">I", zlib.crc32(out[at + 4:end]))
        at = end + 4
    return bytes(out)


def mutate(rng, data):
    out = bytearray(data)
    choice = rng.randrange(4)
    if choice == 0:  # change a few bytes
        for _ in range(rng.randint(1, 4)):
            out[rng.randrange(len(out))] = rng.randrange(256)
    elif choice == 1:  # cut the end off
        del out[rng.randrange(len(out)):]
    elif choice == 2:  # remove a run
        start = rng.randrange(len(out))
        del out[start:start + rng.randint(1, 16)]
    else:  # repeat a run
        start = rng.randrange(len(out))
        out[start:start] = out[start:start + rng.randint(1, 16)]
    return mend_checksums(bytes(out)) if rng.random() < 0.5 else bytes(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("program")
    parser.add_argument("folder")
    parser.add_argument("--mutations", type=int, default=0)
    parser.add_argument("--seed", type=int, default=1)
    options = parser.parse_args()

    files = sorted(pathlib.Path(options.folder).glob("*.png"))
    if not files:
        sys.exit("no .png files in " + options.folder)
    complaints, accepted, refused = [], 0, 0
    for path in files:
        data = path.read_bytes()
        corrupt = path.name.startswith("x")
        status, _ = run(options.program, data)
        accepted += status == 0
        refused += status == 2
        if corrupt and status != 2:
            complaints.append("%s: a corrupt file got exit status %d" % (path.name, status))
        complaints += check(options.program, path.name, data, must_agree_on_refusal=not corrupt)
    print("%d files: %d accepted, %d refused" % (len(files), accepted, refused))

    if options.mutations:
        rng = random.Random(options.seed)
        seeds = [path for path in files if in_scope(path.read_bytes())]
        took = 0
        for number in range(options.mutations):
            path = rng.choice(seeds)
            data = mutate(rng, path.read_bytes())
            name = "%s (mutation %d, seed %d)" % (path.name, number, options.seed)
            found = check(options.program, name, data, must_agree_on_refusal=False)
            complaints += found
            took += not found and run(options.program, data)[0] == 0
        print("%d mutations: %d still accepted" % (options.mutations, took))

    for complaint in complaints:
        print("FAIL: " + complaint)
    print("%d failures" % len(complaints))
    sys.exit(1 if complaints else 0)


if __name__ == "__main__":
    main()

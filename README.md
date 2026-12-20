# A verified PNG decoder in Rattle

`pngdec` reads a PNG file on standard input and writes the image as a PAM file on standard output.
It is written in [Rattle](https://github.com/anthropics/rattle), and the build proves that the
executable does what a short specification says. It reuses the verified zlib from Rattle's examples.

## What is proved

`bazel build //...` exits with 0 only if every proof checks. No axioms are used, and no module is left unproved.

- **The program** (`png/pngdec`): if no read or write fails, it reads all of standard input. If that
  decodes, it exits with 0 and standard output is exactly the PAM file of the decoded image. If not,
  it exits with 2 and writes nothing. A failed read or write gives 1. It never panics.
  `png/pngdec/proofs/Guarantee.antt` pins this claim.
- **The decoder** (`png/png_decode`): `decode(file)` returns exactly `specs.decode file`, for every
  input. It is total: it has no out-of-bounds access or overflow, and it always ends.
- **CRC-32** (`png/crc32`): `crc32(bytes)` is the bit-at-a-time definition of PNG's Annex D.

What has to be read and trusted is the specification, about 340 lines of AnTT:

| File | Says |
|---|---|
| `png/png_decode/specs/Png.antt` | What a whole file decodes to |
| `png/png_decode/specs/Chunks.antt` | Chunks, their checksums and their order |
| `png/png_decode/specs/Header.antt` | IHDR |
| `png/png_decode/specs/Unfilter.antt` | The five row filters, with Paeth |
| `png/png_decode/specs/Palette.antt` | Palette images |
| `png/crc32/specs/Lib.antt` | CRC-32 |
| `png/pngdec/specs/Lib.antt` | The PAM file |

It also rests on Rattle's own specification of zlib (`examples/zlib/format/specs`), on its claims
about system calls, and on the Rattle compiler and the AnTT checker, which no theorem covers.

## Scope

It takes images of 8 bits per sample without interlacing, in all five color types: gray, RGB,
palette, gray with alpha, and RGB with alpha. It checks every chunk's CRC and the order of the chunks.

It refuses, by specification: bit depths 1, 2, 4 and 16, Adam7 interlacing, unknown critical chunks,
and bytes after IEND. Ancillary chunks are skipped, so a palette's transparency (tRNS) is lost.

## How it decodes

A PNG file is eight fixed bytes and then a series of chunks. A chunk is a length in four bytes, a
type of four letters, that many bytes of data, and a CRC-32 of the type and the data in four more
bytes. Numbers are stored with the highest byte first. The decoder uses four types of chunk:

| Type | Holds |
|---|---|
| `IHDR` | The image's size and the layout of a pixel |
| `PLTE` | A palette: up to 256 colors of three bytes each |
| `IDAT` | The pixel data, compressed with zlib, and possibly split over several chunks |
| `IEND` | Nothing; it ends the file |

`decode` in `png/png_decode/src/lib.rt` is the whole decoder, one line for each stage:

```rust
pub fn decode(file: &[u8]) -> Option<Image>
    ensures { result ≡ twin.decode file.now }
{
    if !is_signed(file) {
        return None;
    }
    let (kind, size) = next_chunk(file, 8)?;
    if kind != IHDR {
        return None;
    }
    let (width, height, color) = parse_header(&file[16..16 + size])?;
    let (palette, stream) = body(file, 20 + size, color)?;
    let shades = samples(&stream, height, row_bytes(width, color), pixel_bytes(color))?;
    image(width, height, color, &palette, shades)
}
```

A stage that fails gives `None`, so the decoder says that it refuses a file but not why.

### 1. The signature

`is_signed` checks that the file starts with the bytes 137 80 78 71 13 10 26 10.

### 2. One chunk, with its checksum

`next_chunk(file, at)` in `src/chunks.rt` reads the chunk at an offset. It refuses a file that has
fewer than 12 bytes left, a length of 2^31 or more, or a length that runs past the end of the file.
Then it computes the CRC-32 of the type and the data and compares it with the four stored bytes.
It gives the chunk's type and the length of its data.

Every chunk goes through `next_chunk`, also the ones that are skipped later. So a file with a damaged
chunk of any type is refused.

The CRC-32 is its own crate, `png/crc32`. It works a bit at a time, as the standard defines it: a
byte is xor-ed into the running value, and then eight times the value is halved, and xor-ed with
`0xEDB88320` if the bit that fell off was 1. The value starts as all ones and is inverted at the
end. There is no lookup table.

### 3. IHDR

The first chunk has to be `IHDR`, with 13 bytes of data: the width and the height in four bytes
each, and a byte each for the bit depth, the color type, and the methods of compression, filtering
and interlacing. `parse_header` in `src/header.rt` takes it only if the width and the height are
from 1 to 2^31 - 1, the bit depth is 8, the color type is one of the five below, and the three
methods are 0. This is where images of 16 bits per sample and interlaced images are refused.

| Color type | Meaning | Bytes of a pixel in the file | Bytes of a pixel in the result |
|---|---|---|---|
| 0 | Gray | 1 | 1 |
| 2 | RGB | 3 | 3 |
| 3 | Index into the palette | 1 | 3 |
| 4 | Gray with alpha | 2 | 2 |
| 6 | RGB with alpha | 4 | 4 |

### 4. The other chunks, in order

`body` in `src/chunks.rt` is a loop over the chunks after `IHDR`. It collects the palette and the
compressed stream, and keeps a `stage`: 0 before the first `IDAT`, 1 among them, and 2 after the last.

| Chunk | What the loop does |
|---|---|
| `IDAT` | Adds its data to the stream and sets the stage to 1. Refused at stage 2, so the `IDAT` chunks have to follow one another. |
| `PLTE` | Becomes the palette. Refused unless it is the first one, it comes before any `IDAT`, the color type is 2, 3 or 6, and it holds 1 to 256 entries of three bytes. |
| `IEND` | Ends the loop with the palette and the stream. Refused unless it has no data, it ends exactly at the end of the file, an `IDAT` came before it, and a palette image has its `PLTE`. |
| Any other | Skipped if it is ancillary, which moves stage 1 to 2. Refused if it is critical; a second `IHDR` is refused this way. |

A chunk is ancillary if the first letter of its type is lowercase, which is bit 5 of that byte.

### 5. Decompression

The stream has to hold exactly `height * (1 + row_bytes)` bytes, where `row_bytes` is the width
times the bytes of a pixel, and the 1 is a filter type before each row. `inflated` in `src/lib.rt`
makes a buffer of that size and calls `zip::decompress` from Rattle's verified zlib, which checks the
zlib header, inflates the data, and checks its Adler-32. A stream that is invalid, or gives fewer
or more bytes than that, is refused.

The header is checked before the data, so a small file could claim an image of 2^31 by 2^31
pixels. To avoid asking for that much memory, `inflated` first refuses if
`size / 1032 > stream.len()`. Deflate can't give more than 1032 bytes for each byte of its input,
which Rattle's zlib proves as a lemma, so this test never refuses a file that would have decoded.
So that buffer is at most about 1032 times the size of the `IDAT` data. The restored rows take as
much again, and the pixels of a palette image three times as much.

### 6. The filters

Before compression, an encoder replaces each byte of a row by its difference from a guess, so
that the data compresses better. The guess is made from three bytes that a decoder already has:
`left` is the same sample of the pixel before, `up` is the byte above, and `corner` is the byte
above `left`. Each row says which guess it used. The decoder adds the guess back, modulo 256:

| Filter type | Name | The byte is `stored` plus |
|---|---|---|
| 0 | None | nothing |
| 1 | Sub | `left` |
| 2 | Up | `up` |
| 3 | Average | `(left + up) / 2`, rounded down |
| 4 | Paeth | whichever of `left`, `up` and `corner` is nearest to `left + up - corner` |

A neighbor outside the image counts as 0: the row above the first row, and the pixel before the
first pixel of a row. A filter type above 4 is refused. On a tie, Paeth takes `left` before `up`,
and `up` before `corner`. Its three distances are computed as `|up - corner|`, `|left - corner|`
and `|left + up - 2 * corner|`, which are the standard's `pa`, `pb` and `pc` without negative numbers.

In `src/unfilter.rt`, `unfilter` goes through the rows, keeping the row above in `prior`. `row`
restores one row byte by byte, and `restore` and `paeth` are the table above.

### 7. The palette

For color type 3, each restored byte is an index. `expand` in `src/palette.rt` replaces it by the
three bytes of its entry in `PLTE`, and refuses an index that the palette doesn't have. For the
other color types, the restored bytes are the pixels.

### 8. The program around it

`main` in `png/pngdec/src/main.rt` reads all of standard input, calls `decode`, and writes a PAM
file: a header of text and then the pixels as they are. For a 32 by 32 image with alpha, the
header is:

```
P7
WIDTH 32
HEIGHT 32
DEPTH 4
MAXVAL 255
TUPLTYPE RGB_ALPHA
ENDHDR
```

The exit status is 0, or 2 for a file that doesn't decode, or 1 if a read or a write failed.
Reading and writing use the `cli` crate of Rattle's zlib example.

## How the proof works

### A specification beside each function

A crate has three folders: `src/` is the Rattle code, `specs/` is the specification, and `proofs/`
is what the checker needs to see that the two agree. What has to be read is `specs/` and the
contracts of `decode` and `main` that name it. The checker refuses a wrong proof, so `proofs/`
doesn't have to be read.

The specification is plain functions in AnTT over natural numbers and lists of them. It has no
buffers, no machine integers and no loops, only recursion. Each Rattle function names the
specification's function that it has to equal. This is Paeth in `specs/Unfilter.antt`:

```
paeth left up corner =
    let to_left = distance up corner in
    let to_up = distance left corner in
    let to_corner = distance (left + up) (2 * corner) in
    cond (leb to_left to_up && leb to_left to_corner) left (cond (leb to_up to_corner) up corner)
```

And this is the contract of the code in `src/unfilter.rt`, where `twin` is that file:

```rust
fn paeth(left: u8, up: u8, corner: u8) -> u8
    ensures { result ≡ twin.paeth left up corner }
```

In a contract, `file.now` is the content of a slice as a list of numbers.

For each function the compiler makes a list of goals: on every path the result is what `ensures`
says, every index is in bounds, no arithmetic overflows, every call meets the callee's `requires`,
and every loop keeps its invariant and ends. A default tactic, set in each crate's
`proofs/Lib.antt`, tries every goal. In this project 26 goals needed a written answer. The build
fails if any goal is left open.

### Loops

Every loop has an invariant in `proofs/Invariants.antt`, and all six have the same form: the
specification, run on what is left from the loop's present state, gives the same as the
specification run on everything from the start. This is the one for CRC-32's loop over the bytes:

```
foldl spec.step now.crc now.byte-iterator ≡ foldl spec.step 0xFFFFFFFF now.bytes.now
```

Before the loop the two sides are the same. After it nothing is left, so the left side is the
loop's state, and that state is therefore the specification's answer.

The specification's functions carry their results along for this reason: `row … line`,
`rows … prior filtered out`, `expand … out` and `body … palette stage stream … at` each take what a
loop has so far as arguments.

### The chunk loop

The chunk loop has no bound in the code, so the proof has to show that it ends. Its measure is
`length file - at`, which falls by 12 or more with each chunk.

AnTT accepts a recursive function only if an argument gets smaller. So `body` in
`specs/Chunks.antt` takes a number of `turns` that it counts down, and gives nothing at zero.
`decode` passes the length of the file, which is more turns than the file has chunks. The lemma
`enough` in `proofs/Chunks.antt` shows that this number doesn't matter: any two numbers of turns
that are at least the bytes left give the same result. The lemma `turn` then unrolls one step of
`body` with the number unchanged, which is one pass of the loop.

### Decompression

`zip::decompress` comes with this contract, against Rattle's specification of zlib:

```rust
ensures {
    elim result [
      | Ok n ↦ (n ≤ length out.new) × (twin.decode stream.now ≡ Some (take n out.new))
      | Err Error.Invalid ↦ twin.decode stream.now ≡ None
      | Err Error.TooSmall ↦ (all : List ℕ) → twin.decode stream.now ≡ Some all → length out.new < length all
    ]
}
```

`specs/Png.antt` asks for the stream's data if it is exactly `size` bytes. The proof of `inflated`
matches the cases: `Ok` with the full length is that data, `Ok` with a shorter length and
`TooSmall` are data of another size, and `Invalid` is no data. The early refusal of small streams
is the lemma `too_few`, from zlib's `most_ratio`.

### The whole file

The specification of `decode` is seven steps, each of which may give nothing, and the code has a
return for each. `proofs/Png.antt` has a lemma for each place where it can stop (`unsigned`,
`no_chunk`, `other_first`, `no_header`, `no_body`, `no_samples`, `decoded`). Each one rewrites the
specification with what the code has found out by then.

### No crashes

`png_decode` and `crc32` are marked `#![total]`: no function may panic, read out of bounds,
overflow, or run forever. `decode` has no `requires`, so this holds for any bytes at all.

This found one real gap. `row` reads the byte a pixel back, at `x - pixel_bytes`. With a
`pixel_bytes` of 0 that is the byte at `x` itself, which isn't there yet. `decode` only ever
passes 1 to 4, but the function on its own was wrong, and the checker refused it until `row` and
its callers got `requires { 0 < pixel_bytes }`.

### The program's claim

The contract of `main` is about the log of the program's system calls. It has two parts:

- **At any time**: the program has written nothing, or it has read a whole PNG file and what it
  has written is the start of that file's PAM file.
- **At the end**: if no call failed, it has read all of the input. If that decodes, the status is
  0 and the output is the PAM file. If not, the status is 2 and there is no output. If a call
  failed, the status is 1.

`png/pngdec/proofs/Guarantee.antt` writes out the theorem that the build's verdict covers, and
shows that it is exactly this. If `main` lost a clause, that file would no longer check. The
program is built with `whole_program` and `o3`, and the verdict covers that executable.

### Sizes

| | Lines |
|---|---|
| Rattle code (`src/`) | 550 |
| Specification (`specs/`) | 340 |
| Proofs (`proofs/`) | 530 |

## Building

Rattle runs only on x86-64 Linux. On this Mac everything runs in a Docker container under Rosetta.

```sh
env/dev.sh --build                      # once: the image
env/dev.sh                              # a shell in the container
cd /proj/png
bazel build //...                       # proves everything; the program is bazel-bin/pngdec/pngdec
bazel run //png_decode:png_decode.dev   # quick check while editing, with the open goals
tests/fetch_pngsuite.sh                 # once: the PngSuite images
python3 -I tests/compare.py bazel-bin/pngdec/pngdec tests/pngsuite --mutations 3000
```

The container needs Rattle's compiler, bootstrapped once in `/work/rattle-src/rattle` with
`./bootstrap.sh`. That took 2 hours 47 minutes here. A full proof of this project then takes
seconds, after a first build of about 5 minutes for the standard library and zlib.

## Tests

The proofs say that the program matches the specification. The tests ask whether the specification
matches PNG as others read it, by comparing with Pillow:

- All 176 files of PngSuite: the 54 in scope decode to Pillow's pixels, and the other 122 are refused.
- Thousands of damaged files (changed, removed and repeated bytes, with and without mended
  checksums): none crashes, and whatever is still accepted has Pillow's pixels.

Eighteen bugs were planted to see whether the build refuses them: a skipped CRC check, a wrong CRC
polynomial, wrong Paeth tie-breaks, an off-by-one row stride, a missing interlace check, a wrong exit
status, and others. It refused seventeen. The other, `<` for `<=` between Paeth's left and up distances, turned out not to
be a bug: when those two tie, both versions give the same byte.

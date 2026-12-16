#!/usr/bin/env python3
"""Locate uncompressed D3D9 pixel shaders by the host renderer's word hash."""

import argparse
import mmap
from pathlib import Path
import struct


def signature(value):
    try:
        fingerprint, words = value.split(":")
        key, count = int(fingerprint, 16), int(words)
        if 0 <= key <= 0xffffffff and 2 <= count <= 16384:
            return key, count
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use HEX_HASH:WORD_COUNT")


def word_hash(code):
    value = 2166136261
    for (word,) in struct.iter_unpack("<I", code):
        value = ((value ^ word) * 16777619) & 0xffffffff
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signature", action="append", required=True, type=signature)
    parser.add_argument("archives", type=Path, nargs="+")
    args = parser.parse_args()
    remaining = set(args.signature)
    for path in args.archives:
        if not remaining:
            break
        if not path.stat().st_size:
            continue
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            # Little-endian D3D9 ps_3_0 version and END tokens.
            offset = data.find(b"\x00\x03\xff\xff")
            while offset >= 0 and remaining:
                for key, words in tuple(remaining):
                    end = offset + words * 4
                    if end <= len(data) and data[end - 4:end] == b"\xff\xff\x00\x00":
                        if word_hash(data[offset:end]) == key:
                            print(f"{path.name}+{offset:#x}  {key:08x}:{words}")
                            remaining.remove((key, words))
                offset = data.find(b"\x00\x03\xff\xff", offset + 4)
    for key, words in sorted(remaining):
        print(f"No uncompressed match for {key:08x}:{words}")


if __name__ == "__main__":
    main()

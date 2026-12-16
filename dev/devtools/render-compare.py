#!/usr/bin/env python3
"""Compare bright regions or make a contact sheet from game-window captures."""

import argparse
from pathlib import Path
import subprocess as sp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path, nargs="+")
    parser.add_argument("--crop", help="ImageMagick region, for example 520x270+250+125")
    parser.add_argument("--threshold", type=int, default=235, help="Minimum value in each RGB channel")
    parser.add_argument("--sheet", type=Path, help="Optional contact sheet output")
    args = parser.parse_args()
    if not 0 <= args.threshold <= 255:
        parser.error("--threshold must be between 0 and 255")
    frames = [path.resolve(strict=True) for path in args.frames]
    for path in frames:
        crop = ["-crop", args.crop, "+repage"] if args.crop else []
        pixels = sp.check_output([
            "magick", "-quiet", path, *crop, "-alpha", "off", "-depth", "8", "rgb:-",
        ])
        bright = sum(
            min(red, green, blue) >= args.threshold
            for red, green, blue in zip(pixels[::3], pixels[1::3], pixels[2::3])
        )
        print(f"{path.name}\t{bright}\t{len(pixels) // 3}")
    if args.sheet:
        if args.sheet.exists():
            parser.error("--sheet must be an unused path")
        sp.run(["magick", "montage", "-quiet", *frames, "-tile", "2x", "-geometry", "440x260+2+2",
                args.sheet.resolve()], check=True)


if __name__ == "__main__":
    main()

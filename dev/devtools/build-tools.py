#!/usr/bin/env python3
"""Build the local Vancouver QA executables and interposers."""

import argparse
import os
from pathlib import Path
import subprocess as sp


HERE = Path(__file__).resolve().parent
DEPS = Path(os.environ.get("PCNATIVE_DEPS_ROOT", "/Volumes/Swap/Recomp-Stuff/PCNative"))
DEFAULT_OUTPUT = DEPS / "builds/vancouver-2010/devtools"
TARGET = "arm64-apple-macos26.6"


def run(*arguments):
    sp.run([str(value) for value in arguments], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True, help="Built Vancouver app supplying the SDL libraries")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--sdl2-include", type=Path, default=Path("/opt/homebrew/opt/sdl2-compat/include"))
    parser.add_argument("--sdl3-include", type=Path, default=DEPS / "native-deps/install/include")
    parser.add_argument("--port-source", type=Path, default=HERE.parent, help="Vancouver port directory containing VancouverImport.swift")
    args = parser.parse_args()
    output = args.out.resolve()
    frameworks = args.app.resolve() / "Contents/Frameworks"
    importer = args.port_source.resolve() / "VancouverImport.swift"
    sdl2 = frameworks / "libSDL2-2.0.0.dylib"
    sdl3 = frameworks / "libSDL3.0.dylib"
    for path in (importer, sdl2, sdl3, args.sdl2_include / "SDL2/SDL.h", args.sdl3_include / "SDL3/SDL.h"):
        if not path.is_file():
            parser.error(f"Required build input not found: {path}")

    output.mkdir(parents=True, exist_ok=True)
    native = HERE / "native"
    for name in ("game-window", "game-key", "launcher-click", "name-type", "display-rates", "ocr"):
        run("/usr/bin/xcrun", "swiftc", "-O", "-target", TARGET, native / f"{name}.swift", "-o", output / name)
    run("/usr/bin/xcrun", "swiftc", "-O", "-target", TARGET, native / "import-check.swift", importer,
        "-o", output / "import-check")

    run("/usr/bin/xcrun", "clang", "-O2", "-frounding-math", "-target", TARGET, native / "check-rounding.c",
        "-o", output / "check-rounding")

    for name, source, flags in (
        ("gamepad-smoke", "gamepad-smoke.c", ["-I", args.sdl2_include / "SDL2", sdl2]),
        ("audio-capture", "audio-capture.c", ["-I", args.sdl3_include, sdl3]),
        ("voice-tone-test", "voice-tone-test.m", ["-I", args.sdl2_include, sdl2, "-framework", "AVFoundation", "-lobjc"]),
    ):
        library = output / f"{name}.dylib"
        run("/usr/bin/xcrun", "clang", "-O2", "-target", TARGET, "-dynamiclib", native / source,
            *flags, "-o", library)
        run("/usr/bin/codesign", "--force", "--sign", "-", library)
    print(output)


if __name__ == "__main__":
    main()

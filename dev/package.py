#!/usr/bin/env python3
"""Package the Vancouver 2010 ARM64 build and its launcher."""

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from build import BASE_DATA, BINARY, DEPS, DISC_HASH, PORT, TITLE, VOICE_DATA, digest

sys.path.insert(0, str(PORT.parent / "disney-planes"))
from package_app import copy_frameworks, run, tool


# The pinned DVD stores the local-game title under the same text ID in
# ten tables, including the US and UK English variants.
LOCAL_PLAY_TEXT_ID = 0xDCC0075C
TEXT_ARCHIVE_OFFSET = 0x93308000
TEXT_ARCHIVE_SIZE = 0x196054
TEXT_ARCHIVE_SHA256 = "20fc7bfcd4a4dd75ecb7f25d794520e2bbe3dcc326b883499ac70ff835ba8621"
LOCAL_PLAY_LABELS = (
    (0x930, 0xA454, "Play On This Mac"),
    (0xAC0, 0x45454, "Play On This Mac"),
    (0xC28, 0x7C454, "このMacでプレイ"),
    (0xD04, 0x8AC54, "Jouer sur ce Mac"),
    (0xE94, 0xC7C54, "Spiele auf diesem Mac"),
    (0x1024, 0x102C54, "Gioca su questo Mac"),
    (0x11B4, 0x13D454, "Jugar en este Mac"),
    (0x1330, 0x175454, "ИГРАТЬ НА ЭТОМ MAC"),
    (0x140C, 0x182454, "HRÁT NA TOMTO MACU"),
    (0x14D4, 0x18EC54, "GRAJ NA TYM MACU"),
)


def patch_local_play_labels(path):
    with path.open("r+b") as archive:
        archive.seek(TEXT_ARCHIVE_OFFSET)
        text = bytearray(archive.read(TEXT_ARCHIVE_SIZE))
        if hashlib.sha256(text).hexdigest() != TEXT_ARCHIVE_SHA256:
            raise ValueError("Unexpected Vancouver localization archive")

        for directory, entry, label in LOCAL_PLAY_LABELS:
            group, _, first_sector, end_sector, _ = struct.unpack_from("<5I", text, directory)
            start, end = first_sector + 0x800, end_sector + 0x800
            stored_size, unpacked_size = struct.unpack_from("<2I", text, start)
            text_id, = struct.unpack_from("<I", text, entry)
            if group != 0xDC800031 or text_id != LOCAL_PLAY_TEXT_ID or stored_size != unpacked_size:
                raise ValueError(f"Unexpected Vancouver local-play text record at {entry:#x}")

            # Add the longer string in this table's sector padding and
            # redirect only its relative text pointer.
            encoded = (label + "\0").encode("utf-16le")
            encoded += bytes(-len(encoded) % 4)
            destination = start + stored_size
            if destination + len(encoded) > end or any(text[destination:destination + len(encoded)]):
                raise ValueError(f"Insufficient Vancouver text padding at {destination:#x}")
            text[destination:destination + len(encoded)] = encoded
            size = stored_size + len(encoded)
            struct.pack_into("<2I", text, start, size, size)
            pointer = entry + 16
            struct.pack_into("<I", text, pointer, destination - pointer)

        archive.seek(TEXT_ARCHIVE_OFFSET)
        archive.write(text)


def build_icon(source, resources, temp):
    magick = shutil.which("magick")
    if not magick:
        raise ValueError("ImageMagick is required to convert the original DVD icon")
    iconset = temp / "Vancouver.iconset"
    iconset.mkdir()
    dimensions = run(magick, "identify", "-format", "%w\n", source).splitlines()
    largest = str(max(range(len(dimensions)), key=lambda index: int(dimensions[index])))
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = "@2x" if scale == 2 else ""
            pixels = size * scale
            run(magick, f"{source}[{largest}]", "-resize", f"{pixels}x{pixels}",
                iconset / f"icon_{size}x{size}{suffix}.png")
    run("/usr/bin/iconutil", "-c", "icns", iconset, "-o", resources / "Vancouver.icns")


def build_keycaps(resources, artwork):
    magick = shutil.which("magick")
    if not magick:
        raise ValueError("ImageMagick is required to package the controller keycaps.")
    if artwork is not None:
        playstation = artwork / "playstation.png"
        switch = artwork / "switch.png"
        for sheet in (playstation, switch):
            if run(magick, "identify", "-format", "%wx%h", sheet).strip() != "1774x887":
                raise ValueError(f"Expected a 1774 × 887 controller keycap sheet: {sheet}")

    def tile(sheet, box):
        return subprocess.check_output([
            magick, sheet, "-crop", box, "+repage", "-resize", "60x60",
            "-background", "none", "-gravity", "center", "-extent", "64x64",
            "-alpha", "on", "-depth", "8", "BGRA:-",
        ])

    def label(text, dark):
        fill, outline, foreground = (
            ("#28282a", "#686869", "#ffffff") if dark else ("#dadbe0", "#747781", "#242522")
        )
        return subprocess.check_output([
            magick, "-size", "64x64", "xc:none", "-fill", fill,
            "-stroke", outline, "-strokewidth", "2", "-draw", "roundrectangle 4,8 59,55 10,10",
            "-stroke", "none", "-fill", foreground,
            "-font", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "-gravity", "center", "-pointsize", "26", "-annotate", "+0+0", text,
            "-depth", "8", "BGRA:-",
        ])

    def page(faces, back, start, shoulder_labels, dark=False):
        lb, rb, lt, rt = [label(text, dark) for text in shoulder_labels]
        return b"".join([*faces, lb, rb, back, start, label("L3", dark), label("R3", dark), lt, rt])

    # The first four cells represent the physical south, east, west and north buttons.
    if artwork is None:
        ps = page([label(mark, False) for mark in ("×", "○", "□", "△")],
                  label("−", False), label("+", False), ("L1", "R1", "L2", "R2"))
        ns = page([label(mark, True) for mark in ("B", "A", "Y", "X")],
                  label("−", True), label("+", True), ("L", "R", "ZL", "ZR"), dark=True)
    else:
        ps = page([tile(playstation, f"386x390+{x}+39") for x in (1351, 911, 471, 31)],
                  tile(playstation, "206x400+116+471"), tile(playstation, "206x400+558+471"),
                  ("L1", "R1", "L2", "R2"))
        ns = page([tile(switch, f"366x366+{x}+43") for x in (1367, 924, 481, 38)],
                  tile(switch, "374x150+33+595"), tile(switch, "358x361+485+493"),
                  ("L", "R", "ZL", "ZR"), dark=True)
    (resources / "VancouverKeycaps.bgra").write_bytes(ps + ps + ns)


def package_importer(bundle, resources, images, unshield, unshield_license):
    helpers = bundle / "Contents/Helpers"
    helpers.mkdir()
    helper = helpers / "unshield"
    shutil.copyfile(unshield, helper)
    helper.chmod(0o755)
    shutil.copyfile(unshield_license, resources / "Unshield-LICENSE.txt")
    assets = [
        {"name": image["name"], "sha256": image["sha256"],
         "mappedSHA256": image["mapped_sha256"], "loadBase": int(image["load_base"], 16),
         "group": "Executable" if image["name"] == "Vancouver.exe" else "Support", "inData": False}
        for image in images
    ]
    catalogue = (
        ("FILELIST.000", "Core", "f7461fe83b72fb666b49b21d96a1ae3872c4a8346a071d8133fcfa421d612f36", True),
        ("FILELIST.BIN", "Core", "79e4037d4ec83479058b38e3c3e9cc21dbb3a3bfd9c543fa7af3449841676b76", True),
        ("File_COM.000", "Core", "8b19ba53307ad13558109aa9b41d96b4b8a5e9547c1d6fb47fecc8ea4edc3ec6", True),
        ("File_COM.bin", "Core", "c81e7a60546ad7d2bf9f3da7accd7a74c2f2609753900b1e0159394f7c943130", True),
        ("File_USA.000", "English", "1eb74a492b90289674cd0d0c024ed95ea376f33c974d4f1e19a783d123b5ed48", True),
        ("File_USA.bin", "English", "32a03c3fcb836a36e892aabaab7c0ed996a38a08e7c043fcf1da51e2d706d287", True),
        ("EV.INF", "Support", "d3fe650d34301542bc929f372e3f2f27011bcf0e5a3f5d3f8e00cd4fbdc2b4b7", False),
        ("Vancouver.exe.cat", "GFWLFiles", "3dcacc37a6c79504347ad1abac69a7ae178cc264af4ca699092bccd1fd9a09a8", False),
        ("Vancouver.exe.cfg", "GFWLFiles", "580a6a94fca3f83f584566e0b2acaab7366dc303f684938eca6f009f26953dec", False),
    )
    assets += [{"name": name, "group": group, "sha256": digest, "inData": in_data}
               for name, group, digest, in_data in catalogue]
    manifest = {
        "discSHA256": DISC_HASH,
        "assets": assets,
        "labels": {
            "offset": TEXT_ARCHIVE_OFFSET, "size": TEXT_ARCHIVE_SIZE, "sha256": TEXT_ARCHIVE_SHA256,
            "entries": [{"directory": directory, "entry": entry, "text": text}
                        for directory, entry, text in LOCAL_PLAY_LABELS],
        },
    }
    (resources / "VancouverImport.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return helper


def check_library_target(library):
    commands = run(tool("otool"), "-arch", "arm64", "-l", library)
    versions = re.findall(r"^\s*minos (\d+\.\d+)(?:\.\d+)?$", commands, re.MULTILINE)
    versions += re.findall(r"cmd LC_VERSION_MIN_MACOSX\n\s*cmdsize \d+\n\s*version (\d+\.\d+)",
                           commands)
    if not versions or max(tuple(map(int, value.split("."))) for value in versions) > (26, 6):
        raise ValueError(f"Unexpected macOS deployment target for {library.name}: {versions}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=DEPS / "builds/vancouver-2010")
    parser.add_argument("--runtime-frameworks", type=Path, required=True)
    parser.add_argument("--library-prefix", type=Path, default=Path("/opt/homebrew/lib"))
    parser.add_argument("--strict-runtime-target", action="store_true",
                        help="Verify every bundled dependency targets macOS 26.6 or earlier")
    parser.add_argument("--artwork", type=Path, help="Local PlayStation and Switch controller sheets")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--diagnostic", action="store_true", help="Use a separate test profile and muted audio")
    parser.add_argument("--wrapper", action="store_true", help="Import game files outside the app")
    parser.add_argument("--unshield", type=Path, help="Native Unshield executable for ISO import")
    parser.add_argument("--unshield-license", type=Path, help="License for the bundled Unshield executable")
    args = parser.parse_args()
    if args.wrapper and (not args.unshield or not args.unshield_license or args.diagnostic):
        parser.error("--wrapper needs --unshield and --unshield-license and cannot be combined with --diagnostic")
    output = args.output.resolve()
    if output.suffix != ".app" or output.exists() or args.output.is_symlink():
        parser.error("Choose an unused .app destination")
    build = args.build.resolve()
    compiled = build / BINARY
    manifest = json.loads((build / "native-d3d9-build.json").read_text())
    if (manifest["architecture"] != "arm64" or manifest["interpreter"] or manifest["jit"]
            or manifest["binary_sha256"] != digest(compiled)):
        raise ValueError("Expected the verified native ARM64 host")
    library = Path(manifest["d3d9_diagnostic"]["libraries"][0])
    aliases = {"libSDL3.dylib": "libSDL3.0.dylib", "libvulkan.dylib": "libvulkan.1.dylib"}
    libraries = {path.name: path for path in args.runtime_frameworks.glob("*.dylib")
                 if path.name not in aliases}
    libraries[library.name] = library
    stage = build / "stage"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vancouver-", dir=output.parent) as temp_dir:
        temp = Path(temp_dir)
        bundle = temp / output.name
        contents = bundle / "Contents"
        mac, resources, frameworks = (contents / name for name in ("MacOS", "Resources", "Frameworks"))
        game = resources / "GameData"
        for directory in (mac, resources, frameworks):
            directory.mkdir(parents=True)
        host = mac / "VancouverGame"
        shutil.copy2(compiled, host)
        copy_frameworks(host, frameworks, DEPS, include_d3d9=False, include_pcnative_defaults=False,
                        extra_libraries=libraries, library_prefix=args.library_prefix)
        for alias, target in aliases.items():
            (frameworks / alias).symlink_to(target)
        images = json.loads((PORT / "profile.json").read_text())["images"]
        if args.wrapper:
            helper = package_importer(bundle, resources, images, args.unshield, args.unshield_license)
        else:
            game.mkdir()
            for image in images:
                name = image["name"]
                if digest(stage / name) != image["mapped_sha256"]:
                    raise ValueError(f"Stale staged image: {name}")
                shutil.copyfile(stage / name, game / name)
            data = game / "data"
            data.mkdir()
            for name in (*BASE_DATA, *VOICE_DATA):
                filename = name.upper()
                shutil.copyfile(stage / "data" / filename, data / filename)
            patch_local_play_labels(data / "FILELIST.000")
            for name in ("EV.INF", "Vancouver.exe.cfg", "Vancouver.exe.cat"):
                shutil.copyfile(stage / name, game / name)
            (game / ".pcnative-vancouver-assets").write_text("PCNative Vancouver 2010 bundle assets\n")
        (resources / "MoltenVK_icd.json").write_text(json.dumps({
            "file_format_version": "1.0.0",
            "ICD": {"library_path": "../Frameworks/libMoltenVK.dylib",
                    "api_version": "1.4.0", "is_portability_driver": True},
        }) + "\n")
        shutil.copytree(PORT / "launcher-localizations", resources, dirs_exist_ok=True)
        notices = args.runtime_frameworks / "Notices"
        if notices.is_dir():
            shutil.copytree(notices, resources / "ThirdPartyNotices")
        if not args.wrapper:
            artwork = args.artwork
            if artwork is None and (build / "keycap-artwork").is_dir():
                artwork = build / "keycap-artwork"
            build_keycaps(resources, artwork)
        shutil.copyfile(PORT.parents[1] / "LICENSE", resources / "PCNative-LICENSE.txt")
        build_icon(build / "disc/Autorun.ico", resources, temp)
        shutil.copyfile(DEPS / "native-deps/vancouver-opus/COPYING", resources / "Opus-LICENSE.txt")
        bundle_id = "org.pcnative.vancouver-2010"
        info = {
            "CFBundleName": TITLE,
            "CFBundleDisplayName": f"{TITLE} Diagnostic" if args.diagnostic else TITLE,
            "CFBundleIdentifier": f"{bundle_id}.diagnostic" if args.diagnostic else bundle_id,
            "CFBundleExecutable": "VancouverLauncher", "CFBundlePackageType": "APPL",
            "CFBundleIconFile": "Vancouver.icns",
            "CFBundleShortVersionString": "1.0.0", "CFBundleVersion": "1.0.0",
            "LSArchitecturePriority": ["arm64"], "LSMinimumSystemVersion": "26.6",
            "CFBundleDevelopmentRegion": "en", "CFBundleLocalizations": ["de", "en", "fr", "it", "es", "pl"],
            "NSHighResolutionCapable": True, "PCNativeGameVersion": "1.0.0.1",
            "NSMicrophoneUsageDescription": (
                "Vancouver 2010 uses the microphone for in-game voice chat during LAN sessions."
            ),
            "NSLocalNetworkUsageDescription": (
                "Vancouver 2010 uses the local network to find and host LAN games."
            ),
            "PCNativeGameExecutable": "Vancouver.exe", "PCNativeDiagnostic": args.diagnostic,
        }
        if args.wrapper:
            info["CFBundleIdentifier"] = f"{bundle_id}.wrapper"
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        swift_cache = build / "swift-cache"
        swift_cache.mkdir(exist_ok=True)
        launcher = PORT.parent / "rtl-ski-jumping-2007" / "Launcher.swift"
        swift_sources = [launcher]
        swift_flags = []
        if args.wrapper:
            entry = temp / "main.swift"
            shutil.copyfile(launcher, entry)
            swift_sources = [entry, PORT / "VancouverImport.swift"]
            swift_flags = ["-D", "VANCOUVER_WRAPPER"]
        run(tool("swiftc"), "-O", "-target", "arm64-apple-macos26.6",
            "-sdk", run("/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path").strip(),
            "-module-cache-path", swift_cache, "-Xlinker", "-rpath", "-Xlinker",
            "@executable_path/../Frameworks", *swift_flags, *swift_sources, "-o", mac / "VancouverLauncher")
        for dylib in frameworks.glob("*.dylib"):
            if args.strict_runtime_target and not dylib.is_symlink():
                check_library_target(dylib)
            if not dylib.is_symlink() and dylib.name != library.name:
                subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", dylib], check=True)
        if args.wrapper:
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", helper], check=True)
        for item in (host, bundle):
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", item], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", bundle], check=True)
        bundle.rename(output)
    print(output)


if __name__ == "__main__":
    main()

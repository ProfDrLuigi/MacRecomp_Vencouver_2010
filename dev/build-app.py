#!/usr/bin/env python3
"""Build a redistributable Vancouver wrapper or a private full game app."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile


PORT = Path(__file__).resolve().parent
SHARED = PORT.parent / "cnc-remastered"
PINS = json.loads((PORT / "dependencies.json").read_text())
DEPLOYMENT = "26.6"


def run(*command, env=None, capture=False, log=None):
    command = [str(part) for part in command]
    if log is not None:
        print(f"Building {log.stem} ({log})", flush=True)
        with log.open("w") as stream:
            result = subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f"Command failed with status {result.returncode}. See {log}")
        return
    return subprocess.run(command, env=env, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def pinned_source(workspace, archive_name):
    downloads = workspace / "downloads"
    downloads.mkdir(exist_ok=True)
    spec = PINS["archives"][archive_name]
    archive = downloads / archive_name
    if not archive.is_file():
        with tempfile.TemporaryDirectory(dir=downloads) as temporary:
            partial = Path(temporary) / archive_name
            run("/usr/bin/curl", "--fail", "--location", "--retry", "2", "--output", partial, spec["url"])
            with partial.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
                    raise ValueError(f"Download hash mismatch: {archive_name}")
            partial.rename(archive)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError(f"Archive hash mismatch: {archive}")
    if archive.suffix == ".zst":
        with tempfile.TemporaryDirectory(dir=downloads) as temporary:
            decompressed = Path(temporary) / "source.tar"
            run("zstd", "--quiet", "--decompress", archive, "-o", decompressed)
            return unpack_source(workspace, decompressed, archive_name)
    return unpack_source(workspace, archive, archive_name)


def unpack_source(workspace, archive, archive_name):
    with tarfile.open(archive, "r:*") as package:
        members = package.getmembers()
        top = {Path(member.name).parts[0] for member in members if Path(member.name).parts}
        if len(top) != 1 or next(iter(top)) in ("/", ".."):
            raise ValueError(f"Expected a single source directory in {archive_name}")
        sources = workspace / "sources"
        sources.mkdir(exist_ok=True)
        name = next(iter(top))
        source = sources / name
        if not source.exists():
            with tempfile.TemporaryDirectory(dir=sources) as temporary:
                package.extractall(temporary, members=members, filter="data")
                (Path(temporary) / name).rename(source)
    return source


def pcrecomp(workspace, env):
    destination = workspace / "sources/pcrecomp"
    expected = PINS["pcrecomp"]
    if not destination.exists():
        destination.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            temporary = Path(temp) / "pcrecomp"
            run("git", "init", "-q", temporary, env=env)
            run("git", "-C", temporary, "remote", "add", "origin", expected["url"], env=env)
            run("git", "-C", temporary, "fetch", "--depth=1", "origin", expected["revision"], env=env)
            run("git", "-C", temporary, "checkout", "--detach", expected["revision"], env=env)
            temporary.rename(destination)
    head = run("git", "-C", destination, "rev-parse", "HEAD", env=env, capture=True).strip()
    if head != expected["revision"]:
        raise ValueError(f"Expected PCRecomp at {expected['revision']} in {destination}")
    run("git", "-C", destination, "diff", "--quiet", "HEAD", env=env)
    return destination


def prepare_dependencies(workspace, brew, jobs, env):
    prefix = workspace / "native"
    logs = workspace / "logs"
    logs.mkdir(exist_ok=True)
    sdk = run("/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path", capture=True).strip()
    flags = f"-arch arm64 -mmacosx-version-min={DEPLOYMENT}"
    env.update(MACOSX_DEPLOYMENT_TARGET=DEPLOYMENT, CFLAGS=flags, CXXFLAGS=flags, LDFLAGS=flags,
               CMAKE_PREFIX_PATH=str(prefix), PKG_CONFIG_PATH=os.pathsep.join(
                   (str(prefix / "lib/pkgconfig"), str(brew / "lib/pkgconfig"))))

    def cmake(name, archive, *options, target=None, install=prefix):
        source = pinned_source(workspace, archive)
        build = workspace / "dependency-builds" / name
        run("cmake", "-S", source, "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_INSTALL_PREFIX={install}", "-DCMAKE_INSTALL_LIBDIR=lib",
            "-DCMAKE_OSX_ARCHITECTURES=arm64", f"-DCMAKE_OSX_DEPLOYMENT_TARGET={DEPLOYMENT}",
            f"-DCMAKE_OSX_SYSROOT={sdk}", "-DCMAKE_INSTALL_NAME_DIR=@rpath",
            "-DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF", *options,
            env=env, log=logs / f"{name}-configure.log")
        if target:
            run("cmake", "--build", build, "--parallel", jobs, "--target", target,
                env=env, log=logs / f"{name}-build.log")
        else:
            run("cmake", "--build", build, "--parallel", jobs, "--target", "install",
                env=env, log=logs / f"{name}-build.log")
        return source, build

    sdl3, _ = cmake("sdl3", "SDL3-3.4.20.tar.gz", "-DSDL_STATIC=OFF", "-DSDL_TESTS=OFF",
                    "-DSDL_TEST_LIBRARY=OFF")
    sdl2, _ = cmake("sdl2-compat", "sdl2-compat-2.32.74.tar.gz", "-DSDL2COMPAT_TESTS=OFF")
    audio, _ = cmake("faudio", "FAudio-26.11.tar.gz", "-DBUILD_SDL3=ON",
                     f"-DSDL3_DIR={prefix / 'lib/cmake/SDL3'}")
    headers, _ = cmake("vulkan-headers", "Vulkan-Headers-1.4.363.0.tar.gz",
                       "-DVULKAN_HEADERS_ENABLE_TESTS=OFF")
    loader, _ = cmake("vulkan-loader", "Vulkan-Loader-1.4.363.0.tar.gz",
                      f"-DVULKAN_HEADERS_INSTALL_DIR={prefix}", "-DBUILD_TESTS=OFF",
                      "-DUPDATE_DEPS=OFF", "-DLOADER_CODEGEN=OFF", "-DCMAKE_BUILD_WITH_INSTALL_NAME_DIR=ON")
    unshield_source, unshield_build = cmake("unshield", "unshield-1.6.2.tar.gz",
                                            "-DBUILD_STATIC=ON", "-DUSE_OUR_OWN_MD5=ON",
                                            target="unshield")
    unshield = unshield_build / "src/unshield"

    font_source = pinned_source(workspace, "harfbuzz-15.2.0.tar.xz")
    font_build = workspace / "dependency-builds/harfbuzz"
    disabled = ("glib", "graphite2", "gobject", "cairo", "chafa", "png", "zlib", "icu",
                "fontations", "harfrust", "kbts", "wasm", "raster", "vector", "gpu", "gpu_demo",
                "subset", "tests", "introspection", "docs", "utilities", "benchmark")
    setup = ["meson", "setup", font_build, font_source, "--prefix", prefix, "--libdir", "lib",
             "--buildtype", "release", "--wrap-mode", "nodownload", "-Dfreetype=enabled", "-Dcoretext=enabled",
             *(f"-D{feature}=disabled" for feature in disabled)]
    if (font_build / "build.ninja").exists():
        setup.append("--reconfigure")
    run(*setup, env=env, log=logs / "harfbuzz-configure.log")
    run("ninja", "-C", font_build, "-j", jobs, "install", env=env, log=logs / "harfbuzz-build.log")

    opus = Path(run("brew", "--prefix", "opus", capture=True).strip())
    opus_output = workspace / "native-deps/vancouver-opus"
    (opus_output / "lib").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(opus / "lib/libopus.a", opus_output / "lib/libopus.a")
    shutil.copytree(opus / "include/opus", opus_output / "include/opus", dirs_exist_ok=True)
    shutil.copyfile(opus / "COPYING", opus_output / "COPYING")

    # The lifter's shared bootstrap searches SDL's include and lib paths together.
    ttf = Path(run("brew", "--prefix", "sdl2_ttf", capture=True).strip())
    shutil.copyfile(ttf / "lib/libSDL2_ttf-2.0.0.dylib", prefix / "lib/libSDL2_ttf-2.0.0.dylib")
    shutil.copyfile(ttf / "include/SDL2/SDL_ttf.h", prefix / "include/SDL2/SDL_ttf.h")
    ttf_link = prefix / "lib/libSDL2_ttf.dylib"
    if not ttf_link.exists():
        ttf_link.symlink_to("libSDL2_ttf-2.0.0.dylib")
    molten = pinned_source(workspace, "moltenvk-v3.1.1-macos.3-universal.tar.zst")
    shutil.copyfile(molten / "libMoltenVK.dylib", prefix / "lib/libMoltenVK.dylib")
    for library in (prefix / "lib").glob("*.dylib"):
        if not library.is_symlink() and library.name.startswith(("libSDL", "libFAudio", "libvulkan", "libharfbuzz", "libMoltenVK")):
            check_library(library)

    graphics = workspace / "graphics"
    needs_source = not (graphics / "deps/dxvk-native-9a98c132/.git").exists()
    run(sys.executable, "-B", SHARED / "graphics/prepare_backend.py", "--output", graphics,
        "--jobs", jobs, *(["--fetch"] if needs_source else []), env=env, log=logs / "dxvk.log")
    licenses = prefix / "lib/Notices"
    licenses.mkdir(exist_ok=True)
    for name, folder in {
        "SDL3": sdl3, "SDL2-compat": sdl2, "FAudio": audio, "Vulkan-Headers": headers,
        "Vulkan-Loader": loader, "HarfBuzz": font_source, "MoltenVK": molten, "SDL2_ttf": ttf,
        "DXVK": graphics / "deps/dxvk-native-9a98c132", "PCRecomp": pcrecomp(workspace, env),
    }.items():
        for notice in sorted(folder.iterdir()):
            if notice.is_file() and notice.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                shutil.copyfile(notice, licenses / f"{name}-{notice.name}")
    return prefix, graphics, unshield, unshield_source / "LICENSE"


def check_library(library):
    otool = run("/usr/bin/xcrun", "--find", "otool", capture=True).strip()
    commands = run(otool, "-arch", "arm64", "-l", library, capture=True)
    versions = [tuple(map(int, words[-1].split("."))) for line in commands.splitlines()
                if (words := line.split()) and words[0] == "minos"]
    if not versions or max(versions)[:2] > (26, 6):
        raise ValueError(f"Library requires macOS newer than {DEPLOYMENT} or has no deployment target: {library}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disc", type=Path, help="Original multilingual retail DVD ISO")
    parser.add_argument("--output", type=Path, help="New .app path")
    parser.add_argument("--workspace", type=Path, help="Private caches, sources and generated output")
    parser.add_argument("--full", action="store_true", help="Package game data for local use")
    parser.add_argument("--artwork", type=Path, help="Optional local controller image sheets for --full")
    parser.add_argument("--prepare-only", action="store_true", help="Download and build dependencies without game files")
    parser.add_argument("--host-only", action="store_true", help="Relink with the existing lifted guest archives")
    parser.add_argument("--jobs", type=int, default=min(10, os.cpu_count() or 4))
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        parser.error("Use native arm64 Python on Apple silicon")
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be 1..32")
    if not args.prepare_only and (args.output is None or (args.disc is None and not args.host_only)):
        parser.error("Provide --output and --disc for a clean build")
    if args.output is not None and (args.output.suffix != ".app" or args.output.exists() or args.output.is_symlink()):
        parser.error("Choose an unused .app destination")
    if args.artwork is not None and not args.full:
        parser.error("--artwork applies to --full")
    for name in ("brew", "cmake", "meson", "ninja", "pkg-config", "glslangValidator", "magick", "zstd"):
        if not shutil.which(name):
            parser.error(f"Required command missing from PATH: {name}")
    try:
        if not args.prepare_only:
            import capstone
            if capstone.__version__ != "5.0.7":
                raise ValueError("Install the packages listed in requirements-build.txt")
        from_env = os.environ.get("PCNATIVE_DEPS_ROOT")
        default = (Path("/Volumes/Swap/Recomp-Stuff/PCNative") if Path("/Volumes/Swap").is_dir()
                   else Path.home() / "Library/Caches/PCNative")
        base = args.workspace or (Path(from_env) if from_env else default) / "vancouver-build"
        workspace = base.expanduser().absolute()
        if workspace.is_symlink() or workspace == workspace.parent:
            raise ValueError("Choose a dedicated private build directory")
        workspace.mkdir(parents=True, exist_ok=True)
        workspace = workspace.resolve(strict=True)
        env = os.environ | {"PCNATIVE_DEPS_ROOT": str(workspace),
                            "PCNATIVE_PRIVATE_BUILD_ROOT": str(workspace),
                            "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"}
        brew = Path(run("brew", "--prefix", env=env, capture=True).strip())
        prefix, graphics, unshield, unshield_license = prepare_dependencies(workspace, brew, args.jobs, env)
        if args.prepare_only:
            print(f"Dependencies ready in {workspace}")
            return
        icu = Path(run("brew", "--prefix", "icu4c", capture=True).strip())
        build = workspace / "game"
        guest_input = ["--host-only"] if args.host_only else ["--disc", args.disc.resolve(strict=True), "--unshield", unshield]
        run(sys.executable, "-B", PORT / "build.py", "--build", build, "--graphics", graphics,
            "--jobs", args.jobs, "--sdl-prefix", prefix, "--icu-include", icu / "include", "--faudio-include", prefix / "include",
            "--faudio-library", (prefix / "lib/libFAudio.0.dylib").resolve(strict=True), *guest_input, env=env)
        runtime = workspace / "framework-inputs"
        runtime.mkdir(exist_ok=True)
        shutil.copytree(prefix / "lib/Notices", runtime / "Notices", dirs_exist_ok=True)
        for library in ("libSDL3.0.dylib", "libSDL2-2.0.0.dylib", "libSDL2_ttf-2.0.0.dylib",
                        "libFAudio.0.dylib", "libharfbuzz.0.dylib", "libvulkan.1.dylib",
                        "libMoltenVK.dylib"):
            shutil.copyfile(prefix / "lib" / library, runtime / library)
        variant = [] if args.full else ["--wrapper", "--unshield", unshield, "--unshield-license", unshield_license]
        artwork = ["--artwork", args.artwork.resolve(strict=True)] if args.artwork else []
        run(sys.executable, "-B", PORT / "package.py", "--build", build, "--runtime-frameworks", runtime,
            "--library-prefix", brew / "lib", "--strict-runtime-target", "--output", args.output.absolute(), *variant, *artwork, env=env)
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

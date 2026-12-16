# Build Vancouver 2010 on Apple silicon

Use a complete PCNative checkout and run the commands below from its root. The Vancouver folder contains the retail input profile, the game-specific instruction adaptations, the macOS platform and voice code, the installer import code, and the launcher localizations. The shared PE32 lifter, native runtime and launcher source are in the same repository.

## Prerequisites

- An Apple silicon Mac with Xcode selected in `xcode-select` and a macOS SDK of at least 26.6. Use native ARM64 Python 3.12 or later.
- Homebrew build tools and the native runtime ingredients listed below. The package checks that the libraries copied into the app have an ARM64 slice and target macOS 26.6 or earlier.
- A personal copy of the multilingual retail DVD ISO with SHA-256 `88d7e1c07ebc1aaffde51fb9c619048dc63d99b357f529cd4b55cee86e4e6436`. The DVD supplies the Windows images, data, and icon. The [profile](profile.json) verifies the four original PE images individually.
- At least 20 GB free for extracted game data, native dependencies, intermediate code, and app output. Initial dependency downloads and the first static lift can take several minutes.

```sh
brew install cmake meson ninja pkgconf glslang imagemagick sevenzip opus sdl2_ttf freetype icu4c zstd
python3 -m venv "$HOME/.venvs/pcnative-vancouver"
vancouver_python="$HOME/.venvs/pcnative-vancouver/bin/python"
"$vancouver_python" -m pip install -r ports/vancouver-2010/requirements-build.txt
```

## Build the wrapper

```sh
"$vancouver_python" -B ports/vancouver-2010/build-app.py \
  --disc "/path/to/Vancouver 2010.iso" \
  --output "$HOME/Downloads/Vancouver 2010 Wrapper.app"
```

The wrapper contains the precompiled ARM64 program, macOS launcher, Unshield, and the native libraries. Players can use their supported DVD ISO, extracted installer folder, or original Windows install in the launcher’s **Game Files** tab. Players use the built app directly. The workspace holds extracted data and intermediate build products.

The build driver fetches the [pinned sources](dependencies.json), builds the SDL stack, FAudio, HarfBuzz, Vulkan Loader and Unshield, and prepares [the pinned DXVK backend](../cnc-remastered/graphics/prepare_backend.py). The graphics stack uses the pinned patched MoltenVK companion package from the DXVK release. SDL2_ttf, FreeType, and the static Opus archive come from installed Homebrew formulas. The ICU headers are used to compile against macOS’s system ICU. The DXVK build needs its pinned Git submodules. Homebrew is also used to locate those runtimes on the developer’s machine. If a bottle targets a newer macOS release, supply a compatible build of that dependency through the underlying packager.

## Build the full app locally

```sh
"$vancouver_python" -B ports/vancouver-2010/build-app.py \
  --disc "/path/to/Vancouver 2010.iso" --full \
  --output "$HOME/Downloads/Vancouver 2010.app"
```

The full app contains the original data for local use. It generates controller labels from system fonts. Pass `--artwork /path/to/private/controller-sheets` with local `playstation.png` and `switch.png` sheets at 1774 × 887 if you have the custom controller artwork.

## Build paths and diagnostics

- `--workspace /path/to/private-build` selects the local build and download workspace. The default is `$PCNATIVE_DEPS_ROOT/vancouver-build` when that environment variable is set, `/Volumes/Swap/Recomp-Stuff/PCNative/vancouver-build` on a machine with that volume, and `~/Library/Caches/PCNative/vancouver-build` otherwise.
- `--prepare-only` provisions native dependencies without a disc, and `--host-only` relinks after a host or launcher change with the existing lifted guest archives. Run a fresh full build after changing the game image, lift profile, or instruction adaptation.
- Use `--jobs` to limit parallel build jobs. Dependency logs are in the workspace’s `logs` directory. Extracted game files and lift reports are in `game`.
- For offline provisioning with an available dependency cache, put the SHA-256-verified archives named in `dependencies.json` in the workspace’s `downloads` directory. A checkout of the pinned PCRecomp revision belongs at `sources/pcrecomp` and the pinned DXVK checkout with all submodules belongs at `graphics/deps/dxvk-native-9a98c132`.
- The lower-level [build driver](build.py) and [packager](package.py) also accept explicit inputs. See [development notes](DEVELOPMENT.md) for the diagnostic fixtures and private runtime layout.
- Verify a produced bundle with `codesign --verify --deep --strict "/path/to/Vancouver 2010 Wrapper.app"`. Packaging ad-hoc signs with the local toolchain. Distribution signing and notarization use the publisher’s own Apple Developer credentials.

## Verified build

The private build fetched and compiled the pinned native dependencies and
statically translated all four original PE images from the multilingual
retail ISO. A fresh checkout of `main` linked the ARM64 host and produced
both ad-hoc-signed bundles. Both passed strict signature verification. The
wrapper contained its native executable and no bundled game data. Its
InstallShield folder import produced 14 files that matched the equivalent
files in the full app byte for byte. The full app reached the German main
menu on an M4 Max running macOS 27.3 with Metal HUD and dummy audio.

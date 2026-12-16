# Vancouver 2010 development notes

The [build guide](BUILD.md) covers a clean build from a PCNative checkout. The current release uses game version **1.0.0.1** and app version **1.0.0**. Runtime checks were performed on an M4 Max with macOS 27.3. The deployment target is macOS 26.6 on Apple silicon.

The [development tools](devtools/README.md) include the reusable QA, input, audio, import, rendering, and performance probes.

## Build and packaging

- The build accepts the hash-pinned multilingual retail DVD. It lifts the PE32 game executable and three support DLLs to native ARM64. PCXMLParser is rebased to its pinned guest load address. Keep the DVD, extracted payload, generated C, native binaries, build caches, screenshots, and player data outside Git.
- Use `PCNATIVE_DEPS_ROOT=/Volumes/Swap/Recomp-Stuff/PCNative` for dependencies and build output. Vancouver uses a validated DXVK and MoltenVK stack shared with RTL Ski Jumping 2007, FAudio for XAudio2, and an arm64 Opus archive for voice. The clean build prepares the dependencies in its own workspace and downloads the pinned MoltenVK companion package. The full build uses 7-Zip and Unshield to extract the disc. Packaging uses the disc icon for both variants and can use local controller artwork for the full app.
- A change in the lifted instruction adapter in `build.py` requires a fresh lift. `--host-only` reuses the already-lifted archives and is enough for host C, Objective-C, renderer, or platform changes. Launcher and importer Swift changes require repackaging.
- The full app at `/Volumes/Swap/Vancouver 2010.app` contains staged game files and writes saves, settings, and caches under `~/Library/Application Support/PCNative/Vancouver 2010`.
- The wrapper at `/Volumes/Swap/Vancouver 2010 Wrapper.app` ships the compiled ARM64 game program, launcher, native libraries, Unshield, and the same app icon. It imports the original game files from the supported DVD ISO, an extracted Setup folder, or an installed Windows copy. The Setup folder needs `data1.cab`, `data1.hdr`, and `data2.cab`.
- The wrapper verifies the selected input and builds its data tree in staging. It applies the PCXMLParser relocation and the localized “Play On This Mac” strings to the copy. A successful import lands at `~/Library/Application Support/Vancouver 2010/GameData`. The wrapper keeps writable game state in the sibling `State` directory. The launcher’s **Game Files** tab opens GameData in Finder once the import is complete.

For manual rebuilds against an existing workspace, run the lower-level commands with paths to the private inputs and the verified runtime.

```sh
export PCNATIVE_DEPS_ROOT=/Volumes/Swap/Recomp-Stuff/PCNative

python3 -B ports/vancouver-2010/build.py \
  --disc "$vancouver_iso" --unshield "$vancouver_unshield"

python3 -B ports/vancouver-2010/package.py \
  --runtime-frameworks "$runtime_frameworks" --output "$vancouver_app"

python3 -B ports/vancouver-2010/package.py --wrapper \
  --runtime-frameworks "$runtime_frameworks" \
  --unshield "$vancouver_unshield" --unshield-license "$unshield_license" \
  --output "$wrapper_app"
```

Package to an unused staging destination, then check the candidate with `codesign --verify --deep --strict`. Verify that the wrapper contains the native executable and has no `Contents/Resources/GameData` directory.

## Fixes and regression checks

| Symptom | Fix and regression check |
| --- | --- |
| Brown or blue patches and abrupt color changes in Super-G | Rebind the HDR and LDR baked lightmaps on samplers 11 and 14 across material changes. Correct the Alpine snowbank and snow-covered rock atlases. Skip the specific gate-shadow passes that project stretched rectangles onto the snow. Compare the entire course, especially the first curve, painted rings, red gates, and the section after the split. |
| A moving blue shadow block in men’s downhill | Rebind the cascaded shadow map on sampler 8 only for materials that use it. Check early and later course sections. Confirm that snow detail and rider and tree shadows remain visible. |
| Brown snow at the women’s freestyle aerials venue | Refresh sampler 10 for the four night projection shaders. Compare the approach and the lip of the jump under the floodlights. Check bobsleigh lighting for regressions. |
| Harsh blue glare in the two-man bobsleigh preview and white spots on the ice | Reduce the additive lens-glow sprites for the identified shader and call sites. Compare the starting shed in the preview and the early covered curve during a run. Keep the underlying piste lighting and nearby geometry visible. |
| LIVE prompts interrupt offline play | Suppress the LIVE guide prompt. Disable the LIVE play row and leaderboards. Training, Challenges, and Olympic Games follow their normal acknowledgement and transition without showing the LIVE warning. Verify navigation across the disabled leaderboards in both directions. |
| “Reconfigure Keyboard” closes the game | Provide the Unicode `GetKeyNameTextW` and `VkKeyScanW` paths using the existing scan-code and key-label tables. Verify that assigning a key works and that reopening the panel shows the new binding. |
| Intermittent audio under load | Use the larger PCM ring and let the lifted refill routine catch up after a delayed update. Use a silent SDL driver for window and graphics checks. |
| Startup delays with Skip Intro | Skip both the logo videos and the copyright-card delay, then run the ordinary title and menu transition. Exercise both settings. |

## LAN and voice

The PCNative network layer maps the original system-link datagrams onto UDP. The LAN client searches using a limited broadcast to `255.255.255.255`. Discovery, session traffic, and voice use different ports.

| UDP port | Role |
| ---: | --- |
| 12756 | LAN lobby discovery |
| 45039 | LAN session and game traffic |
| 5000 | LAN voice chat |

Local discovery, hosting, lobby joins, and the voice path were checked with two controlled game instances. For a play test, use matching builds, allow microphone access, enable voice chat in the game, and select the input and playback devices independently in the launcher. Distinct per-instance player IDs let the voice layer distinguish peers.

A router port forward alone cannot carry the local discovery broadcast. The game has no direct-IP join field. A virtual LAN that carries broadcasts is a possible remote-play setup. Internet play and VPN interface selection still need a separate test. The current network code selects the first eligible broadcast-capable IPv4 interface. [RFC 919](https://datatracker.ietf.org/doc/html/rfc919#section-7)

## Validation recorded during development

- The loop through the German offline Olympic Games opened all 14 events through the preview, start, and early competition. Men’s Super-G was also driven to the finish, with periodic frames checked for visible discoloration and rectangles. That capture cannot rule out flashes between samples.
- The targeted later checks covered men’s downhill, the women’s freestyle take-off, and the two-man bobsleigh preview and early curves. They were run with `MTL_HUD_ENABLED=1` and muted runtime audio.
- On the tested M4 Max, the earlier 1100 × 720 windowed Super-G benchmark with a 120 FPS cap and VSync off measured 119.7 internal presents per second with a warm cache after the corrections. The cold-cache run recorded a longer frame interval during the initial load. The selectable 25, 30, 50, 60, 75, 90, and 120 FPS caps were checked independently.
- Verified that “Left” could be reassigned from A to F, observed after reopening the panel, and set back to A. The local Olympic Games and LAN selections opened from the signed bundle without a LIVE warning.
- The DVD ISO and Windows installation inputs produced 14 byte-identical imported files. The extracted Setup folder was checked against the full release’s GameData. An incomplete Setup folder missing `data2.cab` reported the missing file and preserved the previous import. The signed wrapper started with the imported files. The Finder button opened GameData, and the registered icon matched the full app’s icon byte for byte.

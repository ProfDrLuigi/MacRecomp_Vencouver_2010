# Vancouver 2010

Use the [build guide](BUILD.md) to compile the native wrapper or a private full app from the original multilingual DVD. See the [development notes](DEVELOPMENT.md) for regression checks, LAN ports, and wrapper import behavior.

This PCNative target statically translates the 32-bit Windows retail release 1.0.0.1. The input is the original multilingual DVD image. Game data and generated sources stay in the external build directory. The profile pins the SHA-256 digests of the executable and the three lifted support DLLs.

The bundle targets arm64 and macOS 26.6. It shares the RTL launcher with game and input tabs. The launcher follows the macOS language preference and includes translations for all five game languages. The D3D9 renderer runs through DXVK and MoltenVK, and XAudio2 2.1 runs through FAudio. VSync is enabled by default and synchronizes presentation with the selected display. The frame rate defaults to automatic. The launcher also offers fixed targets of 25, 30, 50, 60, 75, 90 and 120 FPS. Skip Intro skips the startup movie and the timed copyright screen, then opens the title screen. All five language groups on the validated DVD contain the same voice archives.

The runtime batches render calls and caches checked guest memory permissions with invalidation on remap. Frequent guest call targets use a per-thread lookup cache. Lifted SSE operations preserve the MXCSR rounding mode and skip redundant native rounding changes. DXVK shaders and MoltenVK pipelines persist in the game's private Application Support cache.

When a Shader Model 3 material uses both baked lightmaps, the renderer rebinds the HDR irradiance and LDR colour/visibility textures on samplers 11 and 14. This restores the original lighting across course sections that otherwise sampled black after material changes. Shaders that sample the cascaded shadow map also rebind sampler 8. This prevents a false shadow from covering the foreground in the men’s downhill. The renderer skips the gate meshes in the shadow passes that project stretched rectangles onto the slope. The visible gates, skier shadows and baked tree shadows remain. The four nighttime projection shaders rebind their gobo texture on sampler 10 to restore the lighting on the Freestyle course and take-off ramps.

The native build omits the DVD check. It starts with a local Games for Windows LIVE profile. The launcher can change the display name, which defaults to Player. The local profile ID remains stable. Vancouver stores Windows game options in the app's private Application Support directory. The guest Documents folder is redirected there for saved games.

The game renders in a 16:9 canvas fitted within the launcher resolution. The radial speed effect is disabled. The game uses the supplied controller artwork when a PlayStation or Nintendo controller is selected or detected.

The audio mixer uses a larger circular PCM buffer and catches up when the guest audio thread resumes after a delay. LAN voice chat uses the game's Voice-Chat setting and sends Opus over the game's LAN voice channel. Use the same PCNative build on both sides and allow microphone access to transmit. The launcher’s Voice Chat page selects the microphone and the playback device for voice independently. The game assigns a separate player ID per running app for LAN so each participant can be heard independently.

The app was signed and tested on an M4 Max running macOS 27.3 with the ISO ejected. The German offline route through Olympic Games and local play reached all fourteen disciplines. The render check covered course previews and early active competition, including take-off in Freestyle. The controller test used an SDL virtual gamepad. Runtime audio tests used the silent SDL driver.

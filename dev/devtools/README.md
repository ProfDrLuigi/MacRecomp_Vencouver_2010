# Vancouver development tools

The source here supports the local [development notes](../DEVELOPMENT.md). Use the Vancouver branch for the port itself. The build host is Apple silicon with Xcode command-line tools, Python 3, ImageMagick, SDL2-compatible headers, and SDL3 headers. The QA tools link against the SDL libraries from a built Vancouver app.

Build the probes into the external PCNative dependency tree. If the current checkout contains only the notes and tools, pass `--port-source` with the Vancouver port directory from its source checkout.

```sh
export PCNATIVE_DEPS_ROOT=/Volumes/Swap/Recomp-Stuff/PCNative
tools="$PCNATIVE_DEPS_ROOT/builds/vancouver-2010/devtools"
full_app="/Volumes/Swap/Vancouver 2010.app"
wrapper="/Volumes/Swap/Vancouver 2010 Wrapper.app"

python3 -B ports/vancouver-2010/devtools/build-tools.py --app "$full_app"
"$tools/check-rounding"
"$tools/display-rates"
```

The rounding probe compares result bits, exception flags, and restoration of the host rounding mode across the four guest modes. The display probe reports the active refresh rate and the screen’s maximum refresh rate.

## Runtime QA

Use a desktop session where the test terminal can capture the game’s window. The runner uses the German UI, `MTL_HUD_ENABLED=1`, the dummy audio driver, and the separate `Diagnostics` profile. The destination directory for a run must be new.

```sh
python3 -B ports/vancouver-2010/devtools/qa.py --app "$full_app" \
  --mode startup --out "$tools/startup"

python3 -B ports/vancouver-2010/devtools/qa.py --app "$full_app" \
  --mode menus --out "$tools/menus"

python3 -B ports/vancouver-2010/devtools/qa.py --app "$full_app" \
  --mode events --event 1 --event 7 --event 12 --samples 30 \
  --out "$tools/render-check"

python3 -B ports/vancouver-2010/devtools/qa.py --app "$full_app" \
  --mode benchmark --event 2 --samples 10 --out "$tools/super-g-benchmark"
```

The event runner numbers the disciplines in menu order. Omitting `--event` in events mode covers all fourteen. The benchmark defaults to 120 FPS with VSync off. It reports game CPU time, the median internal present rate, the longest frame interval in the sample, and time to the course preview. Choose a fresh or warmed diagnostic cache before a comparison and record which you used.

Manual mode starts the game and reports the child PID, input-file path, and log. It is suitable for the longer ski-jump save and shutdown checks and for keyboard remapping. The virtual SDL controller reads the first word of the per-run input file. Write commands such as `a`, `dpdown`, `start`, or `left`, then clear the file to release the input. The supplied `game-key PID KEYCODE` and `name-type PID TEXT` helpers target a Vancouver process. The latter replaces the active player-name field with text. The Swift helper `launcher-click PID X Y` clicks normalized window coordinates, and `game-window PID` returns the game’s window number. The standalone `ocr IMAGE` reads a capture in German or English.

Run LAN mode on separate machines on the same LAN. It opens the LAN menu and gives testers time to host, discover, and join. Set `HLE_NETTRACE=1` for the socket log. With `--voice-tone host` on one machine and `--voice-tone client` on the other, the dummy audio harness generates 440 Hz and 660 Hz tones and reports receiving the other tone. The helper is limited to the dummy audio driver. The optional `VAN_TEST_DEVICE_ROUTING=1` check expects device selections named **Test Microphone** and **Test Speakers**. The separate `audio-capture.dylib` records only SDL3 float32 playback buffers to the file specified by `VANCOUVER_CAPTURE_AUDIO`. The process must have write access to that file within its diagnostic state directory.

## Import and rendering probes

```sh
"$tools/import-check" "$source" "$tools/import-check-result" "$wrapper"

python3 -B ports/vancouver-2010/devtools/render-compare.py \
  --crop 520x270+250+125 --threshold 220 "$before_frame" "$after_frame"

python3 -B ports/vancouver-2010/devtools/shader-signatures.py \
  --signature 71036ff3:108 "$private_filelist" "$private_common_data"
```

The import check invokes the launcher’s importer with a separate output directory. Use it with the original DVD ISO, the folder containing the three Setup cabinets, or the Windows installation folder. A missing or mismatched file should fail before replacing an existing successful import.

The frame comparison reports the count of pixels with all three RGB channels at or above the threshold. Compare the same camera and race time for before-and-after checks. Use `--sheet` for a contact sheet. The signature scanner reports offsets for matching uncompressed Shader Model 3 pixel shaders. It uses the same word hash as the renderer and reads local archives without copying their contents.

Only the build and test sources are tracked. Keep development binaries, game images and payloads, generated guest code, temporary patch snapshots, saves, captures, PCM recordings, and raw network logs in the external development tree. Earlier ad hoc scripts for each event, launcher build, or binary probe are represented here by the shared runner and small native helpers.

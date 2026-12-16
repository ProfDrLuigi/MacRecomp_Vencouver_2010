#!/usr/bin/env python3
"""Exercise the German Vancouver menus and events with an isolated game profile."""

import argparse
import os
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess as sp
import time

DEPS = Path(os.environ.get("PCNATIVE_DEPS_ROOT", "/Volumes/Swap/Recomp-Stuff/PCNative"))
DEFAULT_TOOLS = DEPS / "builds/vancouver-2010/devtools"
EVENTS = (
    "abfahrt", "super-g", "riesenslalom", "slalom", "skispringen", "ski-cross", "freestyle-springen",
    "parallel-riesenslalom", "snowboardcross", "500m", "1500m", "zweierbob", "skeleton", "rodeln",
)
DIAGNOSTICS = Path.home() / "Library/Application Support/PCNative/Vancouver 2010/Diagnostics"


class Session:
    def __init__(self, app, tools, output, fps, vsync, voice_role):
        self.app = app
        self.tools = tools
        self.output = output
        self.fps = fps
        self.vsync = vsync
        self.voice_role = voice_role
        self.command = output / "input"
        self.process = None
        self.log = None
        self.window = ""

    def __enter__(self):
        self.output.mkdir()
        DIAGNOSTICS.mkdir(parents=True, exist_ok=True)
        self.command.write_text("")
        contents = self.app / "Contents"
        self.log = (self.output / "game.log").open("w")
        libraries = [self.tools / "gamepad-smoke.dylib"]
        if self.voice_role:
            libraries.append(self.tools / "voice-tone-test.dylib")
        environment = os.environ | {
            "DYLD_INSERT_LIBRARIES": ":".join(map(str, libraries)),
            "VANCOUVER_TEST_PAD": str(self.command),
            "MTL_HUD_ENABLED": "1",
            "CNC_TRACE_PRESENT_RATE": "1",
            "PCNATIVE_VANCOUVER_SKIP_INTRO": "1",
            "PCNATIVE_VANCOUVER_FPS": str(self.fps),
            "PCNATIVE_VANCOUVER_VSYNC": str(int(self.vsync)),
            "PCNATIVE_VANCOUVER_LANGUAGE": "de",
            "PCNATIVE_RTL_KEYCAPS_ATLAS": str(contents / "Resources/VancouverKeycaps.bgra"),
            "SDL_AUDIODRIVER": "dummy",
            "SDL_AUDIO_DRIVER": "dummy",
            "SDL_VIDEO_HIGHDPI_DISABLED": "1",
            "MVK_CONFIG_BINARY_ARCHIVE": "0",
            "VK_DRIVER_FILES": str(contents / "Resources/MoltenVK_icd.json"),
            "SDL_VULKAN_LIBRARY": str(contents / "Frameworks/libvulkan.1.dylib"),
        }
        if self.voice_role:
            environment["VAN_TEST_LOCAL_LINK_ROLE"] = self.voice_role
        try:
            self.process = sp.Popen([
                contents / "MacOS/VancouverGame", contents / "Resources/GameData/Vancouver.exe",
                "--permissive", "--d3d9-window", "--vancouver-state", DIAGNOSTICS,
                "--d3d9-window-size", "1100x720", "--d3d9-library", contents / "Frameworks/libdxvk_d3d9.0.dylib",
            ], env=environment, stdout=self.log, stderr=sp.STDOUT)
        except BaseException:
            self.log.close()
            raise
        return self

    def __exit__(self, *_):
        try:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=4)
                except sp.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        finally:
            self.log.close()

    def check_running(self):
        if self.process.poll() is not None:
            raise RuntimeError(f"Vancouver exited with status {self.process.returncode}. See {self.log.name}.")

    def press(self, button, pause=0.28, held=0.18):
        self.check_running()
        self.command.write_text(button + "\n")
        time.sleep(held)
        self.command.write_text("")
        time.sleep(pause)

    def capture(self, label, recognize=False):
        self.check_running()
        if not self.window:
            self.window = sp.check_output(
                [self.tools / "game-window", str(self.process.pid)], text=True,
            ).strip()
        if not self.window:
            return ""
        filename = self.output / f"{label}.png"
        sp.run(["/usr/sbin/screencapture", "-x", "-o", "-l", self.window, filename], check=True)
        if recognize:
            return sp.check_output([self.tools / "ocr", filename], text=True).casefold()
        return ""

    def require_screen(self, label, *words, timeout=16):
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            last = self.capture(label, recognize=True)
            if any(word in last for word in words) and "achtung" not in last:
                return last
            time.sleep(0.55)
        raise RuntimeError(f"Expected {', '.join(words)}. Last screen: {last.strip()}")

    def main_menu(self):
        time.sleep(12)
        self.press("start", 2.8, .35)
        self.require_screen("main-menu", "hauptmen", "haupt men", timeout=12)
        self.press("y", .75, .35)
        self.require_screen("main-menu-after-live", "hauptmen", "haupt men", timeout=5)

    def olympic_modes(self):
        self.press("dpdown", .65, .25)
        self.press("a", 1.65, .25)
        self.require_screen("olympic-modes", "spiele auf diesem mac", "spiele im lan")

    def disciplines(self):
        self.olympic_modes()
        for pause in (1.4, 1.4, 1.4, .8):
            self.press("a", pause, .35)
        for button in ("start", "a", "start", "start"):
            self.press(button, .85, .35)
            if "disziplinauswahl" in self.capture("disciplines", recognize=True):
                return
        self.require_screen("disciplines", "disziplinauswahl", timeout=9)

    def selected_row(self, label):
        self.capture(label)
        rgb = sp.check_output([
            "magick", "-quiet", self.output / f"{label}.png", "-resize", "100x100!", "-alpha", "off", "-depth", "8", "rgb:-",
        ])
        values = []
        for index in range(len(EVENTS)):
            row = round(31.99 + 3.546 * index)
            values.append(sum(rgb[3 * (column + 100 * row)] for column in range(64, 68)) / 4)
        if max(values) < 185:
            raise RuntimeError("The white discipline selection highlight was unreadable.")
        return values.index(max(values))

    def event(self, number, sample_seconds, benchmark):
        target = number - 1
        name = f"{number:02d}-{EVENTS[target]}"
        for _ in range(4):
            current = self.selected_row(f"{name}-selection")
            if current == target:
                break
            for _ in range(abs(target - current)):
                self.press("dpdown" if current < target else "dpup", .32, .17)
        if self.selected_row(f"{name}-selection") != target:
            raise RuntimeError(f"Unable to select {name}.")

        started = time.monotonic()
        self.press("a", 3.0, .30)
        self.require_screen(f"{name}-preview", "anleitung")
        print(f"{name} preview reached in {time.monotonic() - started:.1f} seconds", flush=True)
        self.press("a", 1.8)
        self.capture(f"{name}-start")
        for pause in (2.6, 1.9, 1.2):
            self.press("a", pause)
        if number in (5, 7, 10, 11, 12, 13, 14):
            self.press("a", .22, .65)
            self.press("up", .6)
            self.press("a", .3)
        self.capture(f"{name}-motion")
        log_offset = Path(self.log.name).stat().st_size
        cpu_before = self.cpu_seconds() if benchmark else 0
        started = time.monotonic()
        if number in (1, 2, 3, 4, 6, 8, 9):
            self.press("left", .25, 1.4)
            self.press("right", .25, 1.4)
        for second in range(2, sample_seconds + 1, 2):
            time.sleep(max(0, started + second - time.monotonic()))
            self.capture(f"{name}-race-{second:02d}s")
        if benchmark:
            with Path(self.log.name).open() as stream:
                stream.seek(log_offset)
                rates = re.findall(r"Present rate ([\d.]+) fps, longest interval ([\d.]+) ms", stream.read())
            if not rates:
                raise RuntimeError("No present-rate lines recorded during the race sample.")
            print(f"{name} median {median(float(rate) for rate, _ in rates):.2f} presents/s, "
                  f"longest {max(float(delay) for _, delay in rates):.2f} ms ({len(rates)} samples), "
                  f"{self.cpu_seconds() - cpu_before:.2f} game CPU seconds")

    def cpu_seconds(self):
        value = sp.check_output(
            ["/bin/ps", "-o", "time=", "-p", str(self.process.pid)], text=True,
        ).strip()
        seconds = 0.0
        for part in value.split(":"):
            seconds = seconds * 60 + float(part)
        return seconds

    def manual(self, seconds):
        print(f"PID {self.process.pid}, virtual controller command file {self.command}, log {self.log.name}", flush=True)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                if self.process.returncode:
                    self.check_running()
                print("Vancouver exited successfully.")
                return
            time.sleep(.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True, help="Bundled-data or diagnostic Vancouver app")
    parser.add_argument("--tools", type=Path, default=DEFAULT_TOOLS)
    parser.add_argument("--out", type=Path, required=True, help="Unused output directory for this run")
    parser.add_argument("--mode", choices=("startup", "menus", "events", "benchmark", "lan", "manual"), default="startup")
    parser.add_argument("--event", type=int, action="append", choices=range(1, len(EVENTS) + 1), help="Discipline number; repeat for several")
    parser.add_argument("--samples", type=int, default=10, help="Seconds of the active section to capture every two seconds")
    parser.add_argument("--seconds", type=int, default=180, help="How long manual and LAN sessions stay open")
    parser.add_argument("--fps", type=int, choices=(25, 30, 50, 60, 75, 90, 120))
    parser.add_argument("--no-vsync", action="store_true")
    parser.add_argument("--voice-tone", choices=("host", "client"), help="Replace capture with a synthetic tone on the dummy driver")
    args = parser.parse_args()
    args.app, args.tools, args.out = args.app.resolve(), args.tools.resolve(), args.out.resolve()
    if args.out.exists():
        parser.error("--out must be a new directory")
    if args.samples < 2 or args.seconds < 1:
        parser.error("Use --samples of at least two seconds and a positive --seconds")
    if not (args.app / "Contents/Resources/GameData/Vancouver.exe").is_file():
        parser.error("--app must supply the bundled game files")
    if args.mode in ("events", "benchmark") and not shutil.which("magick"):
        parser.error("ImageMagick is required for discipline selection")
    tools = ["game-window", "ocr", "gamepad-smoke.dylib"]
    if args.voice_tone:
        tools.append("voice-tone-test.dylib")
    for tool in tools:
        if not (args.tools / tool).is_file():
            parser.error(f"Missing helper: {args.tools / tool}")
    args.out.mkdir(parents=True)
    benchmark = args.mode == "benchmark"
    fps = args.fps or (120 if benchmark else 60)

    def session(name):
        return Session(args.app, args.tools, args.out / name, fps,
                       not (args.no_vsync or benchmark), args.voice_tone)

    if args.mode in ("events", "benchmark"):
        for number in args.event or ([2] if benchmark else range(1, len(EVENTS) + 1)):
            with session(f"{number:02d}-{EVENTS[number - 1]}") as game:
                game.main_menu()
                game.disciplines()
                game.event(number, args.samples, benchmark)
    elif args.mode == "menus":
        for row, name in ((0, "training"), (2, "challenges")):
            with session(name) as game:
                game.main_menu()
                for _ in range(row):
                    game.press("dpdown", .48, .23)
                game.press("a", 1.8, .22)
                game.require_screen(f"{name}-country", "länderwahl", "land auswählen")
    else:
        with session(args.mode) as game:
            if args.mode != "manual":
                game.main_menu()
            if args.mode in ("startup", "lan"):
                game.olympic_modes()
            if args.mode == "lan":
                game.press("dpdown", .55, .25)
                game.press("a", 1.6, .25)
                game.capture("lan")
            if args.mode in ("lan", "manual"):
                game.manual(args.seconds)
    print(f"Vancouver QA finished. Output saved to {args.out}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Recompile the pinned Vancouver 2010 DVD to a private ARM64 diagnostic."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

PORT = Path(__file__).resolve().parent
sys.path.insert(0, str(PORT.parent / "cnc-remastered"))
import build_bootstrap
import build_recomp

DEPS = Path(os.environ.get("PCNATIVE_DEPS_ROOT", "/Volumes/Swap/Recomp-Stuff/PCNative"))
TITLE = "Vancouver 2010"
BINARY = "vancouver-2010-native"
DISC_HASH = "88d7e1c07ebc1aaffde51fb9c619048dc63d99b357f529cd4b55cee86e4e6436"
BASE_DATA = ("FILELIST.000", "FILELIST.BIN", "File_COM.000", "File_COM.bin")
VOICE_DATA = ("File_USA.000", "File_USA.bin")
LANGUAGES = ("English", "German", "French", "Italian", "Spanish")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract_disc(source, root, unshield, language):
    if digest(source) != DISC_HASH:
        raise ValueError("This Vancouver 2010 DVD revision is not supported.")
    disc = root / "disc"
    original = root / "original"
    disc.mkdir(exist_ok=True)
    original.mkdir(exist_ok=True)
    expected = ("data1.cab", "data1.hdr", "data2.cab", "Autorun.ico")
    seven_zip = shutil.which("7zz") or shutil.which("7z")
    if not seven_zip:
        raise ValueError("Install 7-Zip (7zz or 7z) and add it to PATH.")
    subprocess.run([seven_zip, "x", "-y", f"-o{disc}", source, *expected], check=True)
    for group in ("Executable", "Support", "Core", "GFWLFiles", language):
        subprocess.run([unshield, "-d", original, "-g", group, "x", disc / "data1.cab"], check=True)


def stage_game(profile, root, language):
    stage = root / "stage"
    stage.mkdir(exist_ok=True)
    assets = [root / "original/Core" / name for name in BASE_DATA]
    assets.extend(root / "original" / language / name for name in VOICE_DATA)
    data = stage / "data"
    data.mkdir(exist_ok=True)
    for asset in assets:
        shutil.copyfile(asset, data / asset.name.upper())
    for name in ("Vancouver.exe.cfg", "Vancouver.exe.cat"):
        shutil.copyfile(root / "original/GFWLFiles" / name, stage / name)
    shutil.copyfile(root / "original/Support/EV.INF", stage / "EV.INF")
    for image in profile["images"]:
        name = image["name"]
        mapped = root / image["output"] / "mapped" / name
        if digest(mapped) != image["mapped_sha256"]:
            raise ValueError(f"Stale mapped image: {name}")
        shutil.copyfile(mapped, stage / name)
    (stage / ".pcnative-cnc-stage").write_text("PCNative cnc-remastered private runtime\n")


def engine_seed_args(source):
    # The retail EXE strips its relocations. The x87 exp record stores four
    # unaligned absolute targets that the generic discovery pass cannot see.
    targets = (0x9b4961, 0x9b167d, 0x9b1682, 0x9b4aa1)
    expected = b"".join(target.to_bytes(4, "little") for target in targets)
    with source.open("rb") as stream:
        stream.seek(0x6ed25a)
        if stream.read(len(expected)) != expected:
            raise ValueError("Unexpected Vancouver x87 dispatch table")
    return [word for target in targets for word in ("--seed", hex(target))]


def adapt_engine(bodies):
    # These cdecl copy routines dispatch into unrolled MMX/SSE tails. The
    # pinned routines return the destination and preserve callee-saved GPRs.
    entries = {0x930770, 0x930830}
    # The lifted SSE operations already read the native rounding mode.
    # Avoid writing FPCR when it already matches the instruction's MXCSR.
    rounding = re.compile(
        r"(int old_round = fegetround\(\); int modes\[\] = "
        r"\{FE_TONEAREST,FE_DOWNWARD,FE_UPWARD,FE_TOWARDZERO\}; )"
        r"fesetround\(modes\[\(c->mxcsr >> 13\) & 3\]\);"
        r"([^\n]*?)fesetround\(old_round\);"
    )
    # The radial speed effect is enabled both by the loaded render preset and
    # by its live setting. Keep the preset's other post-processing effects.
    radial_blur_writes = {
        0x7e6fd0: ("007E6FD4", "ecx", "(uint8_t)c->eax"),
        0x963db0: ("00963E3F", "esi", "(uint8_t)c->ebx"),
    }
    audio_ring_samples = 8192
    audio_ring_stride = 2 * audio_ring_samples
    audio_ring_anchors = {
        0x990040: {
            "0098FE8B: lea ebx, [edi + 0x4c]": (
                "(uint32_t)((uint32_t)(c->edi + 0x4Cu))",
                f"cnc_vancouver_audio_ring({6 * audio_ring_stride}u)"),
            "0098FF31: mov dword ptr [esp + 0x38], 0x2000": (
                "0x2000u", f"{audio_ring_stride}u"),
            "0098FF5E: add ebx, 0x2000": ("0x2000u", f"{audio_ring_stride}u"),
        },
        0x98f750: {
            "0098FA23: lea edi, [edx + ecx*2 + 0x4c]": (
                "(c->edx + c->ecx * 2 + 0x4Cu)",
                f"(cnc_vancouver_audio_ring({6 * audio_ring_stride}u) + c->ecx * 2)"),
            "0098FA5D: add edi, 0x2000": ("0x2000u", f"{audio_ring_stride}u"),
        },
    }
    audio_refill_body = 0x98fdf0
    audio_refill_applied = False
    quit_return_applied = False
    legal_screen_hook_applied = False
    local_menu_notice_patch_applied = False
    rounded_operations = 0
    render_hooks = {
        0x669ef0: (
            "    /* 00669FAF: fldcw word ptr [esp + 0x1c] */",
            "    extern uint32_t cnc_vancouver_launch_size(void);\n"
            "    uint32_t canvas = cnc_vancouver_launch_size();\n"
            "    if (canvas) {\n"
            "        M16(c->esi + 0xau) = (uint16_t)canvas;\n"
            "        M16(c->esi + 0xcu) = (uint16_t)(canvas >> 16);\n"
            "    }\n",
        ),
    }
    for i, (address, name, body) in enumerate(bodies):
        body, changes = rounding.subn(
            r"\1const int target_round = modes[(c->mxcsr >> 13) & 3]; "
            r"if (old_round != target_round) fesetround(target_round);"
            r"\2if (old_round != target_round) fesetround(old_round);",
            body,
        )
        if changes:
            bodies[i] = (address, name, body)
            rounded_operations += changes
        if address in radial_blur_writes:
            offset, object_register, source = radial_blur_writes.pop(address)
            marker = (f"    M8((uint32_t)(c->{object_register} + 0x23Du)) = "
                      f"(uint8_t)({source});")
            if body.count(marker) != 1 or f"/* {offset}: mov byte ptr" not in body:
                raise ValueError(f"Unrecognized Vancouver radial blur write {address:#x}")
            bodies[i] = (address, name, body.replace(
                marker, f"    M8(c->{object_register} + 0x23du) = 0;"))
            continue
        if address in render_hooks:
            marker, extension = render_hooks.pop(address)
            if body.count(marker) != 1:
                raise ValueError(f"Unrecognized Vancouver render initializer {address:#x}")
            bodies[i] = (address, name, body.replace(marker, extension + marker))
            continue
        if address in audio_ring_anchors:
            for marker, (original, patched) in audio_ring_anchors.pop(address).items():
                line = f"    /* {marker} */\n"
                prefix, match, code = body.partition(line)
                instruction, newline, rest = code.partition("\n")
                if not match or instruction.count(original) != 1:
                    raise ValueError(f"Unrecognized Vancouver audio ring instruction {marker}")
                body = prefix + match + instruction.replace(original, patched) + newline + rest
            declaration = "    extern uint32_t cnc_vancouver_audio_ring(uint32_t);\n"
            head, newline, tail = body.partition("\n")
            bodies[i] = (address, name, head + newline + declaration + tail)
            continue
        if address == audio_refill_body:
            # The lifter groups the refill entry at 0x98fce0 into the
            # same body as the jump entry at 0x98fdf0.
            # The guest writes 512-sample blocks into six looping PCM channels.
            # Fill several blocks after a delayed update and resume ahead of
            # the playback cursor when it has passed the old write position.
            start = "    /* 0098FD74: jg 0x98fdaa */"
            end = "L_0098FDAA:;\n"
            if body.count(start) != 1 or body.count(end) != 1:
                raise ValueError("Unrecognized Vancouver audio refill loop")
            before, refill = body.split(start, 1)
            original_refill, after = refill.split(end, 1)
            if "/* 0098FD8B: and ecx, 0xfff */" not in original_refill:
                raise ValueError("Unrecognized Vancouver audio refill ring mask")
            mixer = """    {
        const uint64_t played = (uint64_t)M32(0xb75918u)
            + ((uint64_t)M32(0xb7591cu) << 32)
            + M32(0xb75910u) + ((uint64_t)M32(0xb75914u) << 32);
        uint64_t cursor = M32(0xaec8d0u) | ((uint64_t)M32(0xaec8d4u) << 32);
        const uint64_t block = 512;
        if (cursor < played)
            cursor = (played + 2 * block - 1) & ~(block - 1);
        while (cursor < played + TARGET_SAMPLES) {
            c->esp -= 4; M32(c->esp) = 0x0098FD85u; f_009A1C20(c);
            c->esp -= 4; M32(c->esp) = (uint32_t)(cursor & RING_MASK);
            c->ecx = c->edi;
            c->esp -= 4; M32(c->esp) = 0x0098FD99u; f_0098F750(c);
            cursor += block;
        }
        M32(0xaec8d0u) = (uint32_t)cursor;
        M32(0xaec8d4u) = (uint32_t)(cursor >> 32);
    }
"""
            mixer = mixer.replace("RING_MASK", f"{audio_ring_samples - 1}u").replace(
                "TARGET_SAMPLES", f"{audio_ring_samples * 3 // 4}u")
            bodies[i] = (address, name, before + mixer + after)
            audio_refill_applied = True
            continue
        if address == 0x671d50:
            # The normal game-loop shutdown returns the result of its final
            # cleanup call to WinMain. Return success after that cleanup.
            exit_return = "    /* 006720CB: mov ecx, dword ptr [esp + 0x1c] */"
            if body.count(exit_return) != 1 or "006720C6: call 0x671a70" not in body:
                raise ValueError("Unrecognized Vancouver game-loop shutdown")
            bodies[i] = (address, name, body.replace(exit_return, "    c->eax = 0;\n" + exit_return))
            quit_return_applied = True
            continue
        if address == 0x40b230:
            # This initializer configures the main loop period. The same
            # constant is also referenced by the video decoder.
            original = """    /* 0040B255: fld qword ptr [0xa20f48] */
    { double v = MF64((uint32_t)(0xA20F48u)); x87_push(c, v); }"""
            if body.count(original) != 1:
                raise ValueError("Unrecognized Vancouver frame period initializer")
            bodies[i] = (address, name, body.replace(original,
                         "    extern double cnc_vancouver_frame_period(void);\n"
                         "    x87_push(c, cnc_vancouver_frame_period());"))
            continue
        if address == 0x5b4f80:
            # At 15, XGameflowBoot starts the logo movie. At 17, it enters
            # the title-screen scheme. Keep the normal boot setup intact.
            state = "    /* 005B4FA9: mov eax, dword ptr [edi + 0x88] */"
            if body.count(state) != 1:
                raise ValueError("Unrecognized Vancouver intro state")
            bodies[i] = (address, name, body.replace(state,
                         "    extern int cnc_vancouver_skip_intro(void);\n"
                         "    if (M32(c->edi + 0x88u) == 15 && cnc_vancouver_skip_intro())\n"
                         "        M32(c->edi + 0x88u) = 17;\n" + state))
            continue
        if address == 0x59ee40:
            # Use the normal loading transition and release only the
            # three-second minimum display time of the copyright card.
            legal_card = "    /* 0059F028: fld dword ptr [0xa27c60] */"
            if (body.count(legal_card) != 1
                    or "0059F04D: mov dword ptr [esi + 0x2c4], 0xe7300067" not in body
                    or "0059F057: mov dword ptr [esp + 0x24], 0xc100006f" not in body
                    or body.count("L_0059EF17:;") != 1):
                raise ValueError("Unrecognized Vancouver copyright screen transition")
            bodies[i] = (address, name, body.replace(legal_card,
                         "    extern int cnc_vancouver_skip_intro(void);\n"
                         "    if (cnc_vancouver_skip_intro()) {\n"
                         "        MF32(c->esi + 0x2d0u) = 0.0f;\n"
                         "        goto L_0059EF17;\n"
                         "    }\n" + legal_card))
            legal_screen_hook_applied = True
            continue
        if address == 0x629f30:
            # Training, Olympics and Challenges can proceed offline.
            # Skip their LIVE notices and run the original acknowledgement.
            branch = "    /* 00629FD5: push 0xe6300005 */"
            if (body.count(branch) != 1
                    or "0062A00B: call 0x63c9f0" not in body
                    or body.count("L_0062A010:;") != 1):
                raise ValueError("Unrecognized Vancouver local menu sign-in notice")
            bypass = """    const uint32_t menu_action = M32(c->esi + 4u);
    const uint32_t notice = M32(c->esi + 0xcu);
    if ((menu_action == 1 && notice == 0xdcc00893u)
        || (menu_action == 2 && notice == 0xdcc007d3u)
        || (menu_action == 3 && notice == 0xdcc00f8bu))
        goto L_0062A010;
"""
            bodies[i] = (address, name, body.replace(branch, bypass + branch))
            local_menu_notice_patch_applied = True
            continue
        if address == 0x97e930:
            # Disable the LIVE-only rows when the game initializes the
            # main menu and the Olympics play-mode menu.
            entry = "    /* 0097E930: sub esp, 0x28 */"
            if body.count(entry) != 1:
                raise ValueError("Unrecognized Vancouver menu node styling")
            bodies[i] = (address, name, body.replace(entry,
                "    const uint32_t menu = M32(c->esp + 4);\n"
                "    const uint32_t scheme = M32(menu + 0x1f0);\n"
                "    const uint32_t row = M32(c->ecx + 0x10);\n"
                "    if ((scheme == 0x19000011u && row == 3)\n"
                "        || (scheme == 0x1900000cu && row == 2))\n"
                "        M8(c->ecx + 0x40) = 1;\n" + entry))
            continue
        if address == 0x590870:
            # Leave the menu event registrations in place. The update
            # callback only checks the DVD when this module handle is set.
            start = "    /* 005908A5: push 0xa44d10 */"
            end = "L_005908C9:;\n"
            if body.count(start) != 1 or body.count(end) != 1:
                raise ValueError("Unrecognized Vancouver DVD initialization")
            before, load = body.split(start,1)
            _, finish = load.split(end,1)
            bodies[i] = (address, name, before +
                         "    M32(c->esi + 0x78u) = 0;\n" + finish)
            continue
        if address == 0x9aa58c:
            if "/* 009AA5D1: mov edx, 0xaed24a */" not in body:
                raise ValueError("Unrecognized Vancouver _CIexp")
            bodies[i] = (address, name, """void f_009AA58C(Cpu *c) {
    extern uint32_t cnc_vancouver_exp_import(void);
    dispatch(c, cnc_vancouver_exp_import());
}""")
            continue
        if address not in entries:
            continue
        prefix = f"/* {address:08X}: push ebp */"
        if body.count(prefix) != 1:
            raise ValueError(f"Unrecognized byte-copy routine at {address:#x}")
        source = f"""void f_{address:08X}(Cpu *c) {{
    uint8_t *const G = guest_base();
    extern void cnc_vancouver_copy(uint32_t, uint32_t, uint32_t);
    uint32_t destination = M32(c->esp + 4);
    cnc_vancouver_copy(destination, M32(c->esp + 8), M32(c->esp + 12));
    c->eax = destination;
    c->df = 0;
    c->esp += 4;
}}"""
        bodies[i] = (address, name, source)
        entries.remove(address)
    if not legal_screen_hook_applied:
        raise ValueError("Missing Vancouver copyright screen transition")
    if not local_menu_notice_patch_applied:
        raise ValueError("Missing Vancouver local menu sign-in notice transition")
    if not quit_return_applied:
        raise ValueError("Missing Vancouver game-loop shutdown")
    if not audio_refill_applied:
        raise ValueError(f"Missing Vancouver audio refill body {audio_refill_body:#x}")
    if audio_ring_anchors:
        raise ValueError(f"Missing Vancouver audio ring functions: {audio_ring_anchors.keys()}")
    if radial_blur_writes:
        raise ValueError(f"Missing Vancouver radial blur writes: {radial_blur_writes.keys()}")
    if render_hooks:
        raise ValueError(f"Missing Vancouver render initializers: {render_hooks.keys()}")
    if entries:
        raise ValueError(f"Missing byte-copy routines: {entries}")
    if not rounded_operations:
        raise ValueError("No matching Vancouver SSE rounding sequences")
    return bodies, {"conditional_sse_rounding_operations": rounded_operations,
                    "native_copy_entrypoints": ["0x930770", "0x930830"],
                    "native_exp_entrypoint": "0x9aa58c",
                    "audio_ring_samples": audio_ring_samples,
                    "audio_refill_body": hex(audio_refill_body),
                    "disabled_dvd_initialization": "0x590870",
                    "skipped_local_menu_live_notices": "0x629fd5"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disc", type=Path)
    parser.add_argument("--unshield", type=Path)
    parser.add_argument("--build", type=Path, default=DEPS / "builds/vancouver-2010")
    parser.add_argument("--graphics", type=Path, default=DEPS / "builds/rtl-ski-jumping-2007/graphics")
    parser.add_argument("--language", choices=LANGUAGES, default="English")
    parser.add_argument("--sdl-prefix", type=Path)
    parser.add_argument("--icu-include", type=Path)
    parser.add_argument("--faudio-include", type=Path)
    parser.add_argument("--faudio-library", type=Path)
    parser.add_argument("--jobs", type=int, default=10)
    parser.add_argument("--host-only", action="store_true")
    args = parser.parse_args()
    root = build_bootstrap.swap_path(args.build)
    root.mkdir(parents=True, exist_ok=True)
    profile_path = PORT / "profile.json"
    profile = json.loads(profile_path.read_text())
    if not args.host_only:
        if args.disc is None or args.unshield is None:
            parser.error("--disc and --unshield are required to prepare the original files")
        extract_disc(args.disc, root, args.unshield, args.language)
        for image in profile["images"]:
            name = image["name"]
            is_engine = name == "Vancouver.exe"
            folder = "Executable" if is_engine else "Support"
            source = root / "original" / folder / name
            build_recomp.main([
                "--input", str(source), "--module", name,
                "--profile", str(profile_path), "--output", str(root / image["output"]),
                "--jobs", str(args.jobs), "--allow-partial",
            ] + (engine_seed_args(source) if is_engine else []),
                instruction_adapter=adapt_engine if is_engine else None)
        stage_game(profile, root, args.language)
    host_args = ["--output", str(root), "--jobs", str(args.jobs)]
    for option in ("sdl_prefix", "icu_include", "faudio_include", "faudio_library"):
        value = getattr(args, option)
        if value is not None:
            host_args += ["--" + option.replace("_", "-"), str(value)]
    build_bootstrap.main(
        host_args,
        diagnostic_profile=profile, diagnostic_d3d9_root=args.graphics,
        binary_name=BINARY, diagnostic_title=TITLE, diagnostic_low_dpi=True,
        diagnostic_vancouver=True,
    )


if __name__ == "__main__":
    main()

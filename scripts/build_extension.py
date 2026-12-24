#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate and build the installable AtelierSL Blender 5.2+ extension .zip archive.

Usage:
    python scripts/build_extension.py [--blender PATH_TO_BLENDER]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_SRC = os.path.join(REPO_ROOT, "atelier_sl")
DIST_DIR = os.path.join(REPO_ROOT, "dist")


def find_blender(explicit: str | None = None) -> str:
    if explicit and os.path.isfile(explicit):
        return explicit
    env_bin = os.environ.get("BLENDER_EXE")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    which_bin = shutil.which("blender")
    if which_bin:
        return which_bin
    for cand in (
        r"X:\Apps\Blender\blender-5.3.1-windows-x64\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
    ):
        if os.path.isfile(cand):
            return cand
    raise FileNotFoundError("Could not find Blender executable. Pass --blender <path>.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build AtelierSL Blender extension .zip")
    parser.add_argument("--blender", default=None, help="Path to Blender 5.2+ executable")
    args = parser.parse_args()

    blender = find_blender(args.blender)
    os.makedirs(DIST_DIR, exist_ok=True)

    print(f"Using Blender: {blender}")
    print("1/2 Validating atelier_sl/blender_manifest.toml ...")
    res_val = subprocess.run(
        [blender, "--command", "extension", "validate", EXT_SRC],
        cwd=REPO_ROOT,
    )
    if res_val.returncode != 0:
        return res_val.returncode

    print(f"2/2 Building extension package into {DIST_DIR} ...")
    res_bld = subprocess.run(
        [
            blender,
            "--command",
            "extension",
            "build",
            "--source-dir",
            EXT_SRC,
            "--output-dir",
            DIST_DIR,
        ],
        cwd=REPO_ROOT,
    )
    if res_bld.returncode != 0:
        return res_bld.returncode

    zips = sorted(f for f in os.listdir(DIST_DIR) if f.endswith(".zip"))
    print("Built extension archive(s):")
    for z in zips:
        zp = os.path.join(DIST_DIR, z)
        print(f"  {zp} ({os.path.getsize(zp):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Sandbox entrypoint for the options entry.

The grader runs this file offline, twice, and compares the output
byte for byte. It copies PREDICTED.json — found beside this file, in
/bot, or in the working directory — into MAKEFUN_OUTPUT_DIR (default
/output) without altering a byte.
"""

import json
import os
import shutil
import sys


def locate_bind_file():
    beside = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
    for path in (beside, "/bot/PREDICTED.json",
                 os.path.join(os.getcwd(), "PREDICTED.json")):
        if os.path.isfile(path):
            return path
    return None


def main():
    source = locate_bind_file()
    if source is None:
        print("PREDICTED.json not found", file=sys.stderr)
        return 1
    with open(source, "rb") as handle:
        json.loads(handle.read().decode("utf-8"))
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "PREDICTED.json")
    if os.path.abspath(source) != os.path.abspath(target):
        shutil.copyfile(source, target)
    print(f"copied {source} -> {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

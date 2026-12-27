"""Sandbox entrypoint: hand the grader the bind receipt, byte for byte.

The live bot runs outside the sandbox (bot.py); inside it, the only
scored artefact is PREDICTED.json copied to the output directory.
Standard library only, no network, no secrets.
"""

import os
import shutil


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", here)
    source = os.path.join(bot_dir, "PREDICTED.json")
    if not os.path.exists(source):  # fall back to beside this file
        source = os.path.join(here, "PREDICTED.json")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(output_dir, exist_ok=True)
    shutil.copyfile(source, os.path.join(output_dir, "PREDICTED.json"))


if __name__ == "__main__":
    main()

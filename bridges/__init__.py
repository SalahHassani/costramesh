import sys
from importlib.util import find_spec

if not find_spec("httpx"):
    sys.exit(
        "This Python does not have the packages that CostraMesh needs. In the CostraMesh "
        "folder, run the same command with .venv/bin/python instead of python. If there is "
        "no .venv folder yet, follow Install in README.md."
    )

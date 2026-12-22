"""Repeat the post hoc decomposition with the full start history."""

import sys
from pathlib import Path
from .universe_explain import main

if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]), start="2017-01-03")

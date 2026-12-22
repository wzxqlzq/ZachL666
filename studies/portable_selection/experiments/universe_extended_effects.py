"""Confirm the same mechanism tests from the earlier starting date."""

import sys
from pathlib import Path
from .universe_effects import check

if __name__ == "__main__":
    check(
        *map(Path, sys.argv[1:]),
        start="2017-01-03",
        jobs=[
            ["045", "f9ccea33e89d40f5d1ffd6709ef9effcee09dcf41b443c9bbd9090c759d404a5"],
            ["046", "3e2f78c4268c1139cf869a04ed6f8c1c65247421241f24e698ff5d1d86d6b71d"],
            ["047", "e705ccefce7cd24a18971fb959c80c4c36532a9de15bc3f912db801d0f57ba38"],
        ],
    )

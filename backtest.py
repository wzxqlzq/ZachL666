from __future__ import annotations

from pathlib import Path


# This file is both the CLI entrypoint and the import anchor for `backtest.*`.
__path__ = [str(Path(__file__).with_suffix(""))]


def main() -> None:
    from backtest.cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()

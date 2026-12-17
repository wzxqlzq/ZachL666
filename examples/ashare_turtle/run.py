"""Start the headless A-share service without the console entry point."""

from vnpy_ashare.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["service"]))

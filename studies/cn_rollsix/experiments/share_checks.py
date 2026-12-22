from ..strategies.share_checks import EXTRA, ExtraEngine
from .share_replay import run, get_args

if __name__ == "__main__":
    run(get_args(), plans=EXTRA, engine=ExtraEngine)

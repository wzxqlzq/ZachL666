from .positive_run import run, get_args
from ..strategies.positive_payout import PayoutEngine, PULSE

if __name__ == "__main__":
    run(get_args(), plans=PULSE, engine=PayoutEngine)

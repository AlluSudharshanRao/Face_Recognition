from __future__ import annotations

import signal
import threading
from typing import Any

from fr_worker.worker import run


def main() -> None:
    stop = threading.Event()

    def finish_and_stop(signum: int, _frame: Any) -> None:
        stop.set()
        signal.signal(signum, signal.SIG_DFL)  # a second signal stops the worker at once

    signal.signal(signal.SIGTERM, finish_and_stop)
    signal.signal(signal.SIGINT, finish_and_stop)
    run(stop=stop)


if __name__ == "__main__":
    main()

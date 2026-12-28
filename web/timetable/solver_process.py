"""Runs in a separate process, so a search can be stopped at any time. No Django here."""


def run(school, seconds, workers, previous, queue):
    from lad_solver import solve

    try:
        queue.put(solve(school, seconds=seconds, workers=workers, previous=previous))
    except Exception as error:  # The parent reports it; a silent child would look like a hang.
        queue.put(error)
        raise

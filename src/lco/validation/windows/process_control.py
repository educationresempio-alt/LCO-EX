import os


class ProcessObservation:
    def __init__(self, pid: int | None = None):
        self.pid = pid or os.getpid()

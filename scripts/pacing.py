import threading
import time


class RequestPacer:
    """One shared request clock for every worker in this process."""

    def __init__(self, interval=5.0):
        if interval < 0:
            raise ValueError("Request interval must be nonnegative")
        self.interval = interval
        self.next_request = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            delay = max(0.0, self.next_request - time.monotonic())
            while delay > 0:
                time.sleep(min(delay, 1.0))
                delay = max(0.0, self.next_request - time.monotonic())
            self.next_request = time.monotonic() + self.interval


class PacedClient:
    def __init__(self, client, pacer):
        self.client, self.pacer = client, pacer

    def generate(self, contents, tools, prompt):
        self.pacer.wait()
        return self.client.generate(contents, tools, prompt)

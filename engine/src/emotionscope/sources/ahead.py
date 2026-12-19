"""Read ahead a bounded amount of file media, never reorder audio and video."""

from __future__ import annotations

from collections import deque
from threading import Thread, Condition
from time import perf_counter


class DecodeAhead:
    """The decoding thread owns its iterator, file and hardware context through close.

    Only the consumer can advance processing/checkpoints. A pause lets at most
    the queue and one in-flight sample accumulate. Closing a full queue always
    wakes the producer, including after a downstream model failure.
    """

    def __init__(self, source, byte_limit=64 * 2**20, count_limit=96):
        if byte_limit < 1 or count_limit < 1:
            raise ValueError("Invalid prefetch limit")
        self._source = source
        self._budget = byte_limit
        self._limit = count_limit
        self._size = 0
        self._queue = deque()
        self._condition = Condition()
        self._stop = False
        self._done = False
        self._error = None
        self.decode_seconds = 0.0
        self._thread = Thread(target=self._read, name="media-decode", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        with self._condition:
            self._stop = True
            self._queue.clear()
            self._condition.notify_all()
        self._thread.join()

    def _read(self):
        try:
            try:
                while not self._stop:
                    begin = perf_counter()
                    sample = next(self._source, None)
                    seconds = perf_counter() - begin
                    if sample is None:
                        break
                    n = sample.value.nbytes
                    with self._condition:
                        self._condition.wait_for(
                            lambda: (
                                self._stop
                                or not self._queue
                                or (self._size + n <= self._budget and len(self._queue) < self._limit)
                            )
                        )
                        if self._stop:
                            break
                        self._queue.append((sample, seconds))
                        self._size += n
                        self._condition.notify()
            finally:
                self._source.close()
        except BaseException as exc:
            self._error = exc
        finally:
            with self._condition:
                self._done = True
                self._condition.notify_all()

    def __iter__(self):
        return self

    def __next__(self):
        with self._condition:
            self._condition.wait_for(lambda: self._queue or self._done)
            if self._queue:
                sample, self.decode_seconds = self._queue.popleft()
                self._size -= sample.value.nbytes
                self._condition.notify()
                return sample
            if self._error is not None:
                raise self._error
            self.decode_seconds = 0.0
            raise StopIteration

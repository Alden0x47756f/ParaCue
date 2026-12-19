import threading
import numpy as np
import pytest

from emotionscope.sources.file import Sample
from emotionscope.sources.ahead import DecodeAhead


def test_interleaved_decode_keeps_exact_delivery_order_and_ownership():
    owner = []

    def source():
        owner.append(threading.get_ident())
        try:
            for i in range(100):
                yield Sample("visual" if i % 4 == 0 else "audio", i * 32000, np.zeros(i + 1))
        finally:
            owner.append(threading.get_ident())

    # Even a sample larger than the budget may proceed on its own.
    with DecodeAhead(source(), byte_limit=200, count_limit=3) as media:
        assert [(s.kind, s.us) for s in media] == [
            ("visual" if i % 4 == 0 else "audio", i * 32000) for i in range(100)
        ]
    assert len(owner) == 2 and owner[0] == owner[1] and owner[0] != threading.get_ident()


def test_early_cancel_full_prefetch_stops_and_releases():
    closed = threading.Event()
    full = threading.Event()
    produced = []

    def source():
        try:
            for i in range(100):
                produced.append(i)
                if i == 2:
                    full.set()
                yield Sample("audio", i, np.zeros(16))
        finally:
            closed.set()

    with DecodeAhead(source(), count_limit=2) as prepared:
        assert full.wait(3) and produced == [0, 1, 2]
    assert closed.is_set() and not prepared._thread.is_alive()


def test_prefetch_propagates_decoder_fault_after_good_samples():
    def broken():
        yield Sample("audio", 7, np.zeros(4))
        raise OSError("damaged")

    with DecodeAhead(broken()) as items:
        assert next(items).us == 7
        with pytest.raises(OSError, match="damaged"):
            next(items)

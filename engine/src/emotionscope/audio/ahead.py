"""Pre-analyse a bounded part of a file's audio before synchronous playback."""

from __future__ import annotations

from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from heapq import heappop, heappush
from itertools import count

from ..core.events import Draft
from ..sources.file import Sample

# Leave a little over one second of *completed* audio in reserve, even if
# the next VAD interval is one long utterance. The clock gate, not this
# lookahead, determines what gets published to the current playback segment.
RESERVE_MS = 1400


@dataclass(slots=True)
class AnalysedAudio(Sample):
    rows: list[Draft] = field(default_factory=list)
    recognition_ms: float = 0.0


def prepare_audio(source, audio, check):
    """Yield packets on the original clock, with late ASR results moved to their onset.

    One worker owns the decoder, VAD and recognizer. Audio.checkpoint clamps
    the frontier to the earliest unfinished detection, including possible
    sound events. Only the consuming thread can commit rows or feed fusion.
    """
    packets = deque()
    rows = []
    order = count()

    def collect(drafts):
        for row in drafts:
            heappush(rows, (row.start, next(order), row))

    def release(until):
        while packets and packets[0].until <= until:
            packet = packets.popleft()
            while rows and (rows[0][0] < packet.until or (not packets and until == float("inf"))):
                packet.rows.append(heappop(rows)[2])
            yield packet

    with closing(source):
        for sample in source:
            check()
            before = audio.cost["speech_ms"]
            collect(audio.step(sample))
            packet = AnalysedAudio(sample.kind, sample.us, sample.value, sample.gap)
            packet.recognition_ms = audio.cost["speech_ms"] - before
            packets.append(packet)
            yield from release(audio.checkpoint(sample.until) - RESERVE_MS)
        check()
        before = audio.cost["speech_ms"]
        collect(audio.finish())
        if packets:
            packets[-1].recognition_ms += audio.cost["speech_ms"] - before
        yield from release(float("inf"))

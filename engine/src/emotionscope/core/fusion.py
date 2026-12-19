"""Agreement can be reported without inventing a confidence for a categorical voice label."""

from collections import deque

from ..vision.temporal import preferred
from .events import Draft


class Fusion:
    def __init__(self, request, segment):
        self.segment = segment
        self.visual = "visual" in request.channels
        self.audio = "audio" in request.channels
        self.confirmed = (
            request.attribution == "confirmed_single"
            and self.visual
            and self.audio
            and request.subject == "single"
        )
        self.enabled = "state.expression" in request.modules
        self.faces = deque(maxlen=2100)
        self.clips = deque(maxlen=12)

    def _state(self, face, clip=None, rev=1):
        data = preferred(face.data)
        top = data["top"]
        scores = data["scores"]
        sources = [face.id(self.segment)]
        attribution = "unknown" if self.audio else "visual"
        conflict = False
        if clip is not None:
            sources.append(clip.id(self.segment))
            attribution = "confirmed_single"
            label = clip.data["label"]
            if label != top:
                conflict = True
                top = None
                scores = {}
            elif clip.data.get("scores"):
                voice = clip.data["scores"]
                if set(voice) == set(scores) and abs(sum(voice.values()) - 1) < 0.001:
                    weight = max(0.01, (face.quality or 0.5))
                    age = max(0, (clip.end - face.start) / 1000)
                    v_weight = (clip.quality or 0.5) / (1 + age * 0.06)
                    scores = {
                        k: (s * weight + voice[k] * v_weight) / (weight + v_weight)
                        for k, s in scores.items()
                    }
                    top = max(scores, key=scores.get)
            else:
                # Only the top label is shared. Distribution stays on the original visual event.
                scores = {}
        return Draft(
            "state.expression",
            face.start,
            dict(top=top, scores=scores, basis=sources, attribution=attribution, conflict=conflict),
            track=face.track,
            source="evidence-1",
            quality=face.quality,
            status="ambiguous" if conflict else "ok",
            reason="source_conflict" if conflict else None,
            rev=rev,
        )

    def feed(self, item):
        if not self.enabled:
            return []
        if item.reason in {"scene_cut", "multiple_faces", "select_face", "track_changed", "audio_gap"}:
            self.confirmed = False
            self.faces.clear()
            self.clips.clear()
        if item.topic == "face.expression":
            if item.status != "ok":
                self.faces.clear()
                return []
            if self.confirmed and (item.quality or 0) > 0.45:
                for clip in reversed(self.clips):
                    if clip.start <= item.start < clip.end:
                        return [self._state(item, clip)]
                self.faces.append(item)
                while self.faces and item.start - self.faces[0].start > 16000:
                    self.faces.popleft()
            return [self._state(item)]
        if (
            item.topic == "audio.expression"
            and item.status == "ok"
            and item.data.get("label") not in (None, "unknown")
        ):
            if not self.visual:
                return [
                    Draft(
                        "state.expression",
                        item.start,
                        dict(
                            top=item.data["label"],
                            scores={},
                            basis=[item.id(self.segment)],
                            attribution="audio",
                            conflict=False,
                        ),
                        item.end,
                        "a1",
                        "evidence-1",
                    )
                ]
            if self.confirmed:
                self.clips.append(item)
                return [
                    self._state(face, item, 2)
                    for face in self.faces
                    if item.start <= face.start < item.end
                ]
        return []

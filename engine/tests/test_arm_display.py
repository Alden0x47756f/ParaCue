from emotionscope.views import Projection


def test_movement_is_a_display_summary_not_a_pose_or_an_inference():
    p = Projection("test", None, None, multi=True)

    def motion(start, end, speed, track="f1", segment=0):
        p.append(
            {
                "topic": "body.motion",
                "event_id": f"{segment}-{track}-{end}",
                "seq": end,
                "start_ms": end,
                "end_ms": end,
                "track_id": track,
                "segment_id": segment,
                "status": "ok",
                "data": {"from_ms": start, "arm_speed": speed, "joints": 1},
            }
        )

    def read(track="f1"):
        result = p.view(60000, 63000, 100, "AU12", "happy", False, track)
        assert result["events"] == []
        return [(v["start_ms"], v["end_ms"]) for v in result["arm_movements"]]

    motion(60520, 60760, 0.2)
    assert read() == []
    motion(60760, 61000, 2.92454)
    motion(61000, 61280, 0.81602)
    motion(61280, 61520, 1.04132)
    motion(61520, 61760, 1.0, "f2")
    motion(61520, 61760, 1.0, segment=1)
    motion(61760, 62000, 1.0)
    assert read() == [(60760, 61520)]
    assert read("f2") == []
    motion(62000, 62250, 2, "f2")
    assert read("f2") == [(62000, 62250)]
    assert read() == [(60760, 61520)]

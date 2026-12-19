"""Optional held-object veto. The detector is stateless and shared by the worker pool."""

import cv2
import numpy as np

FILE = "efficientdet_lite0.tflite"
COMMON = ("bottle", "cup", "wine glass", "cell phone")
OTHER = (
    "fork",
    "knife",
    "spoon",
    "bowl",
    "toothbrush",
    "remote",
    "sandwich",
    "banana",
    "apple",
    "orange",
    "donut",
    "pizza",
    "hot dog",
)


class HeldObjects:
    def __init__(self, registry):
        import mediapipe as mp

        self.mp = mp
        options = mp.tasks.vision.ObjectDetectorOptions(
            base_options=mp.tasks.BaseOptions(model_asset_buffer=registry.get(FILE).read_bytes()),
            score_threshold=0.16,
            category_allowlist=list(COMMON + OTHER),
            max_results=10,
        )
        self.model = mp.tasks.vision.ObjectDetector.create_from_options(options)

    def close(self):
        self.model.close()

    def held(self, rgb, box, hand):
        height, width = rgb.shape[:2]
        x, y, w, h = np.asarray(box) * [width, height, width, height]
        cx, cy, s = x + 0.5 * w, y + 0.62 * h, max(w, h)
        left, top = max(0, round(cx - 1.42 * s)), max(0, round(cy - 1.42 * s))
        crop = rgb[top : round(cy + 1.42 * s), left : round(cx + 1.42 * s)]
        if not crop.size:
            return False
        dx, dy = crop.shape[1] / 320, crop.shape[0] / 320
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=cv2.resize(crop, (320, 320)))
        pts = hand[:, :2] * [w, h] + [x, y]
        for item in self.model.detect(image).detections:
            label = item.categories[0]
            if round(float(label.score), 4) < (0.35 if label.category_name in COMMON else 0.45):
                continue
            b = item.bounding_box
            u, v = left + b.origin_x * dx, top + b.origin_y * dy
            right, bottom = u + b.width * dx, v + b.height * dy
            if (
                x - 0.13 * s <= right
                and u <= x + w + 0.13 * s
                and y <= bottom
                and v <= y + h + 0.16 * s
            ):
                delta = pts - np.clip(pts, [u, v], [right, bottom])
                if np.count_nonzero(np.sum(delta**2, axis=1) <= (0.14 * s) ** 2) >= 2:
                    return True
        return False

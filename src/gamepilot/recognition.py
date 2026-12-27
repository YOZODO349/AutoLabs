"""Short-lived, pixel-exact reuse of small OCR inputs, private to one engine."""
from collections import OrderedDict
from threading import Lock

import cv2


class Reader:
    # At most 2 MiB of image keys. Never keep views into a full screenshot.
    MAX_CROP = 512 * 1024
    MAX_ENTRIES = 4

    def __init__(self, model):
        self.model = model
        self._cache = OrderedDict()
        self._lock = Lock()

    def clear(self):
        with self._lock:
            self._cache.clear()

    def read(self, image, *, enlarge=False, short_side=None, upright=False):
        # Compare actual bytes, including every digit and colour. No perceptual matching.
        key = None
        if 0 < image.nbytes <= self.MAX_CROP:
            key = (image.shape, image.dtype.str, enlarge, short_side, upright, image.tobytes())
        with self._lock:
            if key is not None and key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            if enlarge:
                image = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            det = self.model.text_det
            original = det.limit_side_len
            try:
                if short_side is not None:
                    det.limit_side_len = short_side
                result, _ = self.model(image, use_cls=False) if upright else self.model(image)
            finally:
                det.limit_side_len = original
            # A failed read must be retried, even on a still screen.
            if result and key is not None:
                self._cache[key] = result
                if len(self._cache) > self.MAX_ENTRIES:
                    self._cache.popitem(last=False)
            return result

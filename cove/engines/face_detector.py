"""Faster post-processing for InsightFace's SCRFD detector.

The original turns every one of the ~50,000 candidate boxes of a 1280x1280 input into coordinates and then keeps the
few that are faces. Here the faces are picked first. The results are identical."""
import types

import numpy as np


def _forward(self, img, threshold):
    input_size = tuple(img.shape[0:2][::-1])
    blob = self._prepare_input_blob(img, input_size)
    outputs = self._session_for_input_size(input_size).run(self.output_names, {self.input_name: blob})
    first = (lambda a: a[0]) if self.batched else (lambda a: a)
    scores, boxes, points = [], [], []
    for i, stride in enumerate(self._feat_stride_fpn):
        stride_scores = first(outputs[i])
        keep = np.nonzero(stride_scores.reshape(-1) >= threshold)[0]
        if len(keep) == 0:
            continue
        cell = keep // self._num_anchors
        width = blob.shape[3] // stride
        centres = np.stack([cell % width, cell // width], axis=1).astype(np.float32) * stride
        distances = first(outputs[i + self.fmc])[keep] * stride
        scores.append(stride_scores[keep].reshape(-1, 1))
        boxes.append(np.concatenate([centres - distances[:, :2], centres + distances[:, 2:4]], axis=1))
        points.append(first(outputs[i + 2 * self.fmc])[keep].reshape(-1, 5, 2) * stride + centres[:, None])
    return scores, boxes, points


def speed_up(detector) -> None:
    if getattr(detector, "use_kps", False) is True and hasattr(detector, "_session_for_input_size"):
        detector.forward = types.MethodType(_forward, detector)

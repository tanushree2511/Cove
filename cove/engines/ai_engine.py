import queue
import threading
from contextlib import contextmanager
from typing import Optional

import numpy as np
from insightface.app import FaceAnalysis
from insightface.app.common import Face
from insightface.utils import face_align

from config.vision_config import CONFIG, VisionConfig, get_logger
from config.runtime import limit_face_model_threads, quality_of
from engines.face_detector import speed_up
from engines.face_quality import MIN_FACE_PX
from engines.face_recognizer import install_recognizer

logger = get_logger(__name__)

# How much is done per photo depends on the machine (config/runtime.py `quality`):
#   high    two detection sizes, the second up to 1280; every photo without a clear face is tried in all orientations
#   medium  two detection sizes, the second 800; orientations are tried only if something face-like was found
#   low     one detection size (COVE_DET_SIZE); orientations as in medium
#
# Detection input sizes on a GPU. The detector misses faces that fill most of its input and faces that are tiny in it.
# Large photos are therefore searched at two sizes and the results merged: 62% of the faces in WIDER FACE crowds are
# found, versus 51% with one 800x800 pass. Small photos are never enlarged first (that loses 4.7% of LFW portraits).
CLOSE_UP_SIZE = (480, 480)
DETAIL_SIZES = ((800, 800), (1280, 1280))        # the smallest one that enlarges the photo by at least DETAIL_ZOOM
DETAIL_ZOOM = 1.2
SMALL_DET_SIZE = (320, 320)                      # small photos, and the quick look at a photo in other orientations
SMALL_PHOTO_SIDE = 480
FACE_BATCHES = (1, 2, 4, 8, 16, 32)              # a GPU spends ~60 ms preparing for every new batch size

# A face lying on its side or upside down scores lower than an upright one, so when no face is clearly upright the
# photo is also tried in the other three orientations. The best score is the upright one for 97.5% of LFW portraits.
UPRIGHT_SCORE = 0.70
MIN_TURNED_SCORE = 0.65
TURN_MARGIN = 0.05


def _merge_boxes(boxes, points, overlap=0.4):
    """Drop repeated detections of the same face, keeping the best-scoring one."""
    kept = []
    for i in np.argsort(-boxes[:, 4]):
        x0, y0, x1, y1 = boxes[i, :4]
        for j in kept:
            a0, b0, a1, b1 = boxes[j, :4]
            shared = max(0.0, min(x1, a1) - max(x0, a0)) * max(0.0, min(y1, b1) - max(y0, b0))
            if shared >= overlap * ((x1 - x0) * (y1 - y0) + (a1 - a0) * (b1 - b0) - shared):
                break
        else:
            kept.append(i)
    return boxes[kept], points[kept]


def _best_upright_score(boxes, points) -> float:
    """Highest detection score among usable-sized faces whose eyes are above their mouth."""
    best = 0.0
    for (x0, y0, x1, y1, score), kps in zip(boxes, points):
        upright = kps[3:, 1].mean() - kps[:2, 1].mean() >= 0.15 * (y1 - y0)
        if upright and min(x1 - x0, y1 - y0) >= MIN_FACE_PX:
            best = max(best, float(score))
    return best


def _large_photo_sizes(img, quality):
    if quality != "high":
        return CLOSE_UP_SIZE, DETAIL_SIZES[0]
    wanted = DETAIL_ZOOM * max(img.shape[:2])
    return CLOSE_UP_SIZE, next((size for size in DETAIL_SIZES if size[0] >= wanted), DETAIL_SIZES[-1])


class AIEngine:
    def __init__(self, instance_id: int = 0, config: VisionConfig = CONFIG):
        self.instance_id = instance_id
        self.config = config
        self._lock = threading.Lock()

        logger.info("Booting AI engine %s (providers=%s, root=%s)", instance_id, self.config.providers, self.config.assets_base)
        
        self.app = FaceAnalysis(
            name="buffalo_s",
            root=self.config.assets_base,
            allowed_modules=["detection", "recognition"],
            providers=self.config.providers,
        )
        self.quality = quality_of(config)
        det_size = CLOSE_UP_SIZE if self.quality != "low" else self.config.det_size
        self.app.prepare(ctx_id=self.config.ctx_id, det_size=det_size)
        # Swap in the configured recogniser (EdgeFace-S by default; same detector and alignment). Falls back to
        # buffalo_s' own recogniser when the file is missing, matching CONFIG.face_model (which picks the index files).
        self.face_model = install_recognizer(self.app, self.config.assets_dir, self.config.face_model,
                                             self.config.providers, logger)

        speed_up(self.app.det_model)
        if self.config.use_gpu:
            self._apply_gpu_options()
        else:
            self._limit_cpu_threads()

    def _limit_cpu_threads(self):
        limit_face_model_threads(self.app, self.config.runtime_profile)

    def _apply_gpu_options(self):
        try:
            for model in self.app.models.values():
                if hasattr(model, "session") and model.session is not None:
                    model.session.set_providers(self.config.providers, self.config.provider_options)
        except Exception as exc:
            logger.warning("Failed to set GPU session options: %s", exc)

    def _detect(self, img, sizes):
        found = []
        for size in sizes:
            self.app.det_model.prepare(self.config.ctx_id, input_size=size)      # only sets the size; cheap
            boxes, points = self.app.det_model.detect(img, max_num=0, metric="default")
            if len(boxes):
                found.append((boxes, points))
        if not found:
            return np.zeros((0, 5), "float32"), np.zeros((0, 5, 2), "float32")
        if len(found) == 1:
            return found[0]
        return _merge_boxes(np.concatenate([f[0] for f in found]), np.concatenate([f[1] for f in found]))

    def _padded(self, crops):
        if not self.config.use_gpu:
            return crops
        size = next(n for n in FACE_BATCHES if n >= len(crops))
        return crops + crops[:1] * (size - len(crops))

    def _find_faces_safely(self, img):
        """_find_faces, or one small pass if that fails, e.g. because a small GPU is out of memory."""
        try:
            return self._find_faces(img)
        except Exception as exc:
            logger.warning("Face detection failed (%s); trying again at the smallest size", exc)
            return (img, *self._detect(img, (SMALL_DET_SIZE,)))

    def _find_faces(self, img):
        """(photo turned the right way up, boxes, landmarks)"""
        if self.quality == "low":
            sizes = fallback = (tuple(self.config.det_size),)
        elif max(img.shape[:2]) <= SMALL_PHOTO_SIDE:
            sizes, fallback = (SMALL_DET_SIZE,), _large_photo_sizes(img, self.quality)
        else:
            sizes = fallback = _large_photo_sizes(img, self.quality)
        quick_look = (SMALL_DET_SIZE,) if self.quality != "low" else sizes
        boxes, points = self._detect(img, sizes)
        score = _best_upright_score(boxes, points)
        if score < UPRIGHT_SCORE and (len(boxes) or self.quality == "high"):
            needed, turned = max(MIN_TURNED_SCORE, score + TURN_MARGIN), None
            for quarter_turns in (1, 2, 3):
                candidate = np.ascontiguousarray(np.rot90(img, quarter_turns))
                candidate_score = _best_upright_score(*self._detect(candidate, quick_look))
                if candidate_score >= needed:
                    needed, turned = candidate_score, candidate
            if turned is not None:
                return (turned, *self._detect(turned, sizes))
        if not len(boxes) and fallback != sizes:
            boxes, points = self._detect(img, fallback)
        return img, boxes, points

    def get_faces(self, img):
        """Every face in a BGR photo. A photo lying on its side or upside down is turned first; boxes then refer to the
        turned photo. Faces below MIN_FACE_PX can't be recognised and have no embedding.
        Raises when the photo could not be analysed, so that a failure is never mistaken for a photo without faces."""
        with self._lock:
            img, boxes, points = self._find_faces_safely(img)
            faces = [Face(bbox=box[:4], kps=kps, det_score=box[4], embedding=None) for box, kps in zip(boxes, points)]
            readable = [f for f in faces if min(f.bbox[2] - f.bbox[0], f.bbox[3] - f.bbox[1]) >= MIN_FACE_PX]
            recognizer = self.app.models["recognition"]
            for start in range(0, len(readable), 32):
                batch = readable[start:start + 32]
                crops = [face_align.norm_crop(img, landmark=f.kps, image_size=112) for f in batch]
                for face, embedding in zip(batch, recognizer.get_feat(self._padded(crops))):
                    face.embedding = embedding
            return faces


class AIEnginePool:
    def __init__(self, pool_size: Optional[int] = None, config: VisionConfig = CONFIG):

        self.config = config
        # Use ai_engine_pool_size which dynamically scales based on VRAM/RAM limits
        self.pool_size = pool_size or self.config.ai_engine_pool_size
        self._queue = queue.Queue()

        for idx in range(self.pool_size):
            engine = AIEngine(idx, config=self.config)
            self._queue.put(engine)

    @contextmanager
    def borrow(self, timeout: Optional[float] = 30.0):
        engine = self._queue.get(timeout=timeout)
        try:
            yield engine
        finally:
            self._queue.put(engine)
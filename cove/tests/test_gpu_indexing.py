"""GPU indexing: per-photo detection size, and running the face and CLIP stages side by side."""
import threading
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest


class FakeDetector:
    """Sees a face when the photo's marker (one bright corner pixel) is top left, at the sizes in `works_at`."""

    def __init__(self, works_at, score):
        self.works_at, self.score, self.tried, self.size = works_at, score, [], None

    def prepare(self, ctx_id, input_size=None, **_):
        self.size = input_size[0]

    def detect(self, img, **_):
        self.tried.append(self.size)
        upright = img[0, 0, 0] == 255
        if self.size not in self.works_at or not upright:
            return np.zeros((0, 5), "float32"), np.zeros((0, 5, 2), "float32")
        points = np.array([[[30, 40], [70, 40], [50, 60], [35, 80], [65, 80]]], "float32")
        return np.array([[0, 0, 100, 100, self.score]], "float32"), points


def make_engine(works_at, score=0.8, gpu=True):
    from engines import ai_engine
    recognizer = SimpleNamespace(get_feat=lambda crops: np.ones((len(crops), 512), "float32"))
    app = SimpleNamespace(det_model=FakeDetector(works_at, score), models={"recognition": recognizer}, prepare=lambda **_: None)
    config = SimpleNamespace(providers=[], provider_options=[], assets_base=".", assets_dir=".", runtime_profile=None,
                             face_model="buffalo_s", ctx_id=0, use_gpu=gpu, det_size=(320, 320))
    with patch.object(ai_engine, "FaceAnalysis", return_value=app), patch.object(ai_engine, "limit_face_model_threads"):
        return ai_engine.AIEngine(config=config), app.det_model


def photo(side, turns=0):
    img = np.zeros((side, side // 2, 3), dtype="uint8")
    img[0, 0] = 255
    return np.ascontiguousarray(np.rot90(img, turns))


@pytest.mark.parametrize("side, works_at, tried", [
    (250, {320, 480, 1280}, [320]),              # small photo: never enlarged first
    (250, {800}, [320] * 4 + [480, 800]),      # ... but enlarged before it is called faceless
    (4000, {480, 1280}, [480, 1280]),            # large photo: close-ups and tiny faces
    (4000, {1280}, [480, 1280]),
])
def test_detection_sizes_follow_photo_size(side, works_at, tried):
    engine, detector = make_engine(works_at)
    faces = engine.get_faces(photo(side))
    assert len(faces) == 1 and faces[0].embedding.shape == (512,)      # found at both sizes, reported once
    assert detector.tried == tried


@pytest.mark.parametrize("turns", [1, 2, 3])
def test_turned_photos_are_read_the_right_way_up(turns):
    engine, _ = make_engine({320, 480, 1280})
    assert len(engine.get_faces(photo(400, turns))) == 1


@pytest.mark.parametrize("quality, landscape, sideways", [
    ("high", [480, 1280] + [320] * 3, [480, 1280] + [320] * 3 + [480, 1280]),
    ("medium", [480, 800], [480, 800] + [320] * 3 + [480, 800]),
    ("low", [320], [320] * 4 + [320]),
])
def test_work_per_photo_follows_the_hardware(quality, landscape, sideways):
    engine, detector = make_engine({320, 480, 800, 1280}, gpu=quality != "low")
    engine.quality = quality
    assert engine.get_faces(photo(4000, 1)) if quality == "high" else True
    detector.tried.clear()
    detector.works_at = set()
    assert engine.get_faces(photo(4000)) == [] and detector.tried == landscape      # nothing face-like in it

    detector.tried.clear()
    detector.works_at, normal = {320, 480, 800, 1280}, detector.detect

    def detect(img, **kw):
        boxes, points = normal(img, **kw)
        return (boxes, points) if len(boxes) else (np.array([[0, 0, 90, 90, 0.55]], "float32"), np.zeros((1, 5, 2), "float32"))
    detector.detect = detect
    faces = engine.get_faces(photo(4000, 1))
    assert detector.tried == sideways and max(f.det_score for f in faces) > 0.7


def test_out_of_memory_is_not_mistaken_for_no_faces():
    engine, detector = make_engine({320, 480, 1280})
    normal = detector.detect

    def detect(img, **kw):
        if detector.size > limit:
            raise RuntimeError("out of memory")
        return normal(img, **kw)
    detector.detect, limit = detect, 480
    assert len(engine.get_faces(photo(4000))) == 1
    limit = 0
    with pytest.raises(RuntimeError):
        engine.get_faces(photo(4000))


def test_photo_without_faces():
    engine, _ = make_engine(set())
    assert engine.get_faces(photo(400)) == [] and engine.get_faces(photo(4000)) == []


def test_tiny_faces_get_no_embedding():
    engine, detector = make_engine({320})
    detector.detect = lambda img, **_: (np.array([[0, 0, 12, 12, 0.9]], "float32"), np.zeros((1, 5, 2), "float32"))
    assert engine.get_faces(photo(400))[0].embedding is None


@pytest.mark.parametrize("gpu", [True, False])
def test_stages_overlap_only_on_gpu(gpu, monkeypatch, tmp_path):
    from api import server
    monkeypatch.setattr(server, "CONFIG", SimpleNamespace(use_gpu=gpu))
    monkeypatch.setattr(server, "NO_FACE_CACHE_FILE", str(tmp_path / "no_face.json"))
    monkeypatch.setattr(server, "_seed_no_face_cache", lambda indexed: order.append("seed"))
    order, semantic_started = [], threading.Event()

    def faces(files):
        assert semantic_started.wait(5) if gpu else not semantic_started.is_set()
        order.append("faces")
        return 7

    def semantic(files, progress=None):
        semantic_started.set()
        assert (progress is not None) == gpu     # in parallel, only one stage may write to the public status

    monkeypatch.setattr(server, "_run_face_detection_stage", faces)
    monkeypatch.setattr(server, "_run_semantic_reindex_stage", semantic)
    assert server._run_face_and_semantic_stages(["a.jpg"]) == 7
    assert semantic_started.is_set()
    assert order == (["seed", "faces"] if gpu else ["faces"])


def test_fast_detector_output_matches_insightface():
    """Same faces as InsightFace's own post-processing, on random network outputs."""
    scrfd = pytest.importorskip("insightface.model_zoo.scrfd")
    from engines.face_detector import speed_up
    rng = np.random.default_rng(0)
    cells = [(320 // s) ** 2 * 2 for s in (8, 16, 32)]
    outputs = [rng.random((n, 1), "float32") for n in cells] + [rng.random((n, 4), "float32") * 5 for n in cells] \
        + [rng.random((n, 10), "float32") * 5 for n in cells]
    detector = object.__new__(scrfd.SCRFD)
    detector.__dict__.update(use_kps=True, batched=False, _feat_stride_fpn=[8, 16, 32], fmc=3, _num_anchors=2, center_cache={},
                             output_names=[], input_name="x", _prepare_input_blob=lambda img, size: np.zeros((1, 3, 320, 320)),
                             _session_for_input_size=lambda size: SimpleNamespace(run=lambda *_: outputs))
    img = np.zeros((320, 320, 3), "uint8")
    expected = [np.concatenate(part) for part in detector.forward(img, 0.99)]
    speed_up(detector)
    actual = [np.concatenate(part) for part in detector.forward(img, 0.99)]
    assert len(expected[0]) > 0
    for e, a in zip(expected, actual):
        assert np.allclose(e, a, atol=1e-4)

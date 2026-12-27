"""Photos with several people, unclear faces, look-alike file names and non-English file names."""
import contextlib
import json
import types

import cv2
import numpy as np
import pytest
from PIL import Image

from api import server
from config.face_clustering import clustering_config
from engines import face_quality
from engines.image_io import read_image, write_image
from engines.photo_grouping import group_faces
from engines.vector_storage import VectorStorage

RNG = np.random.default_rng(0)


def unit(v):
    return (v / np.linalg.norm(v)).astype("float32")


def near(v, similarity):
    """A random unit vector with the given cosine similarity to v."""
    noise = RNG.normal(size=v.shape)
    noise = unit(noise - noise @ v * v)
    return unit(similarity * v + np.sqrt(1 - similarity ** 2) * noise)


def face(embedding, size=100, score=0.8, x=0):
    return types.SimpleNamespace(bbox=np.array([x, 0, x + size, size]), det_score=score, embedding=embedding)


@pytest.fixture
def library(tmp_path, monkeypatch):
    photos = tmp_path / "test_images"
    photos.mkdir()
    config = types.SimpleNamespace(
        user_data_dir=str(tmp_path), face_model="edgeface_s", effective_workers=2, use_gpu=False,
        faiss_index_path=str(tmp_path / "faces.bin"), embeddings_file=str(tmp_path / "faces.npy"),
        search_index_path=str(tmp_path / "search.bin"), vector_path=str(tmp_path / "search.npy"),
        paths_file=str(tmp_path / "paths.json"), people_db_path=str(tmp_path / "people.json"))
    monkeypatch.setattr(server, "CONFIG", config)
    monkeypatch.setattr(server, "TEST_IMAGES_DIR", str(photos))
    monkeypatch.setattr(server, "NO_FACE_CACHE_FILE", str(tmp_path / "no_face.json"))
    monkeypatch.setattr(server, "PersonManager", lambda: types.SimpleNamespace(people={}, db_path=config.people_db_path))
    monkeypatch.setattr(server, "storage", VectorStorage(index_path=config.faiss_index_path, vector_path=config.embeddings_file))
    monkeypatch.setattr(server, "search_storage", None)
    return photos


# ---- 1. photos must never be deleted because of their name
def test_different_photos_with_timestamp_names_are_kept(library):
    names = ["FB_IMG_1700000000000.jpg", "FB_IMG_1700000099999.jpg", "FB_IMG.jpg", "coco_000000000139.jpg", "coco_000000000285.jpg"]
    for i, name in enumerate(names):
        (library / name).write_bytes(b"photo %d" % i)
    server._reconcile_storage_with_disk()
    assert sorted(p.name for p in library.iterdir()) == sorted(names)


def test_only_an_identical_copy_is_removed(library):
    (library / "cat.jpg").write_bytes(b"same")
    (library / "cat_1787487347990.jpg").write_bytes(b"same")
    (library / "cat_1787487347991.jpg").write_bytes(b"diff")
    server._reconcile_storage_with_disk()
    assert sorted(p.name for p in library.iterdir()) == ["cat.jpg", "cat_1787487347991.jpg"]


# ---- 2. everyone in a photo is stored
def _pool(faces):
    @contextlib.contextmanager
    def borrow():
        yield types.SimpleNamespace(get_faces=lambda img: faces)
    return types.SimpleNamespace(borrow=borrow)


def test_every_person_in_a_photo_is_stored(library, monkeypatch):
    cv2.imwrite(str(library / "group.jpg"), np.zeros((50, 50, 3), "uint8"))
    people = [face(unit(RNG.normal(size=512)), size=40 + i) for i in range(3)] + [face(unit(RNG.normal(size=512)), size=10)]
    monkeypatch.setattr(server, "ai_pool", _pool(people))
    assert server._run_face_detection_stage() == 3                     # the 10 px face is too small to recognise
    assert server.storage.paths == ["test_images/group.jpg"] * 3
    assert json.load(open(server.CONFIG.paths_file)) == ["test_images/group.jpg"]
    assert server._run_face_detection_stage() == 0                     # and is not scanned again

    reloaded = VectorStorage(index_path=server.CONFIG.faiss_index_path, vector_path=server.CONFIG.embeddings_file)
    assert reloaded.confident.tolist() == [True, True, True]


def test_library_from_an_older_version_is_rescanned_once(library, monkeypatch):
    (library / "a.jpg").write_bytes(b"x")
    monkeypatch.setattr(server, "ai_pool", _pool([]))
    server.storage.add(RNG.normal(size=(1, 512)), ["test_images/a.jpg"])
    server.storage.save()
    assert server._reset_outdated_face_index() is True
    assert server.storage.paths == [] and server._load_no_face_cache() == {}
    server.storage.add(RNG.normal(size=(1, 512)), ["test_images/a.jpg"], confident=[True])
    assert server._reset_outdated_face_index() is True          # interrupted: continue, keeping what was found
    assert server.storage.paths == ["test_images/a.jpg"]
    server._write_face_index_version()
    assert server._reset_outdated_face_index() is False


def test_deleting_photos_keeps_flags_aligned(library):
    cfg = server.CONFIG
    server.storage.add(RNG.normal(size=(4, 512)), list("aabc"), confident=[True, False, False, True])
    rebuilt = server._rebuild_storage_without(server.storage, cfg.faiss_index_path, cfg.embeddings_file, {"b"})
    assert rebuilt.paths == ["a", "a", "c"] and rebuilt.confident.tolist() == [True, False, True]


# ---- 3. unclear faces are not a person
def test_unrecognisable_faces_are_dropped():
    centre = face_quality._centre("edgeface_s")
    assert abs(np.linalg.norm(centre) - 1) < 1e-2
    clear, junk = near(unit(centre), 0.1), near(unit(centre), 0.6)
    kept = face_quality.usable_faces([face(junk, size=200), face(clear, size=60), face(clear, size=25)], "edgeface_s")
    assert [k.confident for k in kept] == [True, False]
    assert len(face_quality.usable_faces([face(junk)], "buffalo_s")) == 1      # no centre measured for that model


def test_people_in_one_photo_are_not_merged():
    """Strangers chained together by look-alikes, although they appear side by side in the same photos."""
    cfg = clustering_config("edgeface_s")
    a = unit(RNG.normal(size=512))
    b = near(a, 0.70)
    X = np.stack([near(p, 0.97) for _ in range(6) for p in (a, b)])
    photos = [f"{i}.jpg" for i in range(6) for _ in range(2)]
    labels = group_faces(X, photos, np.ones(12, bool), cfg)
    assert len(set(labels[::2])) == len(set(labels[1::2])) == 1 and labels[0] != labels[1]


def test_same_person_across_photos_stays_together_and_lone_unclear_faces_are_hidden():
    cfg = clustering_config("edgeface_s")
    a, stranger, unclear = (unit(RNG.normal(size=512)) for _ in range(3))
    X = np.stack([near(a, 0.95), near(a, 0.95), near(a, 0.8), stranger, unclear])
    labels = group_faces(X, list("abcde"), [True, True, False, True, False], cfg)
    assert labels[0] == labels[1] == labels[2] >= 0 and labels[3] >= 0 and labels[3] != labels[0] and labels[4] == -1
    assert len(group_faces(np.empty((0, 512)), [], [], cfg)) == 0


# ---- 4. any file name
@pytest.mark.parametrize("name", ["plain.jpg", "家族_été_Ñ.jpg", "😀.png"])
def test_read_and_write_any_file_name(tmp_path, name):
    path = str(tmp_path / name)
    assert write_image(path, np.full((20, 30, 3), 200, "uint8"))
    assert read_image(path).shape == (20, 30, 3)


def test_read_image_applies_rotation_and_survives_bad_files(tmp_path):
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (30, 20)).save(tmp_path / "phone.jpg", exif=exif)
    assert read_image(str(tmp_path / "phone.jpg")).shape == (30, 20, 3)
    (tmp_path / "empty.jpg").touch()
    (tmp_path / "text.jpg").write_bytes(b"not an image")
    assert all(read_image(str(tmp_path / n)) is None for n in ("empty.jpg", "text.jpg", "missing.jpg"))


def test_cover_photo_shows_the_person_alone(library, monkeypatch):
    a, b = unit(RNG.normal(size=512)), unit(RNG.normal(size=512))
    server.storage.add(np.stack([b, a, near(a, 0.95)]), ["group.jpg", "group.jpg", "alone.jpg"], confident=[True] * 3)
    saved = {}
    monkeypatch.setattr(server, "PersonManager", lambda: types.SimpleNamespace(
        people={}, save_people=lambda labels, paths, overwrite, names: [saved.setdefault(l, []).append(p) for l, p in zip(labels, paths)]))
    server._run_clustering_stage()
    assert sorted(saved.values()) == [["alone.jpg", "group.jpg"], ["group.jpg"]]


# ---- names given by the user
@pytest.fixture
def people(library, monkeypatch):
    """Two people with three photos each, plus one photo of both; returns (vectors of A, vectors of B, database)."""
    from engines.person_manager import PersonManager
    database = lambda: PersonManager(db_path=server.CONFIG.people_db_path)
    monkeypatch.setattr(server, "PersonManager", database)
    monkeypatch.setattr(server, "ai_pool", _pool([]))
    a, b = unit(RNG.normal(size=512)), unit(RNG.normal(size=512))
    server.storage.add(np.stack([near(v, 0.95) for v in (a, a, b, b, a, b)]),
                       [f"test_images/{n}.jpg" for n in ("a1", "a2", "b1", "b2", "both", "both")], confident=[True] * 6)
    server.storage.save()
    server._run_clustering_stage()
    return a, b, database


def _name(database, photo, name):
    pid = next(p for p, d in database().people.items() if f"test_images/{photo}.jpg" in d["photos"])
    database().rename_person(pid, name)


def _photos_of(database, name):
    return sorted(p[12:-4] for d in database().people.values() if d["name"] == name for p in d["photos"])


def test_names_survive_new_photos_and_deletions(people):
    a, b, database = people
    _name(database, "a1", "Mum")
    _name(database, "b1", "José 家族")
    first = unit(RNG.normal(size=512))
    server.storage.add(np.stack([near(first, 0.99), near(b, 0.95)]), ["test_images/0.jpg", "test_images/b3.jpg"], confident=[True] * 2)
    server._run_clustering_stage()
    assert _photos_of(database, "Mum") == ["a1", "a2", "both"]
    assert _photos_of(database, "José 家族") == ["b1", "b2", "b3", "both"]

    cfg = server.CONFIG
    server.storage = server._rebuild_storage_without(server.storage, cfg.faiss_index_path, cfg.embeddings_file, {"test_images/a1.jpg"})
    server._run_clustering_stage()
    assert _photos_of(database, "Mum") == ["a2", "both"]


@pytest.mark.parametrize("tracked", [True, False])       # False: a library saved before faces were tracked
def test_names_survive_a_full_rescan(people, library, tracked):
    a, b, database = people
    _name(database, "a1", "Mum")
    (library / "a1.jpg").write_bytes(b"x")
    if not tracked:
        server.storage.labels = None
    vectors, paths = server.storage.vector_matrix.copy(), list(server.storage.paths)
    assert server._reset_outdated_face_index()
    server.storage.add(vectors[::-1], paths[::-1], confident=[True] * 6)      # scanned again, in another order
    server._run_clustering_stage()
    assert _photos_of(database, "Mum") == ["a1", "a2", "both"]
    assert not server.os.path.exists(server._pending_names_file())


# ---- uploads
def _jpeg(value):
    return cv2.imencode(".jpg", np.full((40, 40, 3), value, "uint8"))[1].tobytes()


def _upload(files, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(server, "run_indexing_job", lambda: server.indexing_job.update(status="completed"))
    return TestClient(server.app).post("/upload", files=[("files", f) for f in files]).json()


def test_bad_files_are_refused_and_nothing_is_left_behind(library, monkeypatch):
    result = _upload([("ok.jpg", _jpeg(9)), ("empty.jpg", b""), ("text.jpg", b"hello"), ("a.txt", b"x")], monkeypatch)
    assert result["saved"] == ["ok.jpg"] and [r["name"] for r in result["rejected"]] == ["empty.jpg", "text.jpg", "a.txt"]
    assert [p.name for p in library.iterdir()] == ["ok.jpg"]
    assert _upload([("empty.jpg", b"")], monkeypatch)["indexing_started"] is False


def test_same_name_never_replaces_another_photo(library, monkeypatch):
    assert _upload([("IMG_1.jpg", _jpeg(1))], monkeypatch)["saved"] == ["IMG_1.jpg"]
    assert _upload([("IMG_1.jpg", _jpeg(200))], monkeypatch)["saved"] == ["IMG_1 (2).jpg"]
    assert _upload([("IMG_1.jpg", _jpeg(1))], monkeypatch)["saved"] == ["IMG_1.jpg"]       # the same photo again
    assert (library / "IMG_1.jpg").read_bytes() == _jpeg(1) and len(list(library.iterdir())) == 2


def test_videos_need_a_unique_name_without_extension(tmp_path):
    import io
    from engines.safe_files import store_upload
    (tmp_path / "trip.mp4").write_bytes(b"one")
    assert store_upload(io.BytesIO(b"two"), str(tmp_path), "../trip.avi", unique_stem=True) == "trip (2).avi"


# ---- search embeddings
def test_photo_views_and_unusual_files(tmp_path):
    from engines.search_engine import SearchEngine, _open_photo
    engine = object.__new__(SearchEngine)
    engine._target_h = engine._target_w = 224
    engine._batching_ok, engine.config, engine.batch_size = True, types.SimpleNamespace(use_gpu=True, effective_workers=2, runtime_profile=None), 8
    engine.img_session = object()
    calls = []
    engine._run_batch = lambda batch, session=None: calls.append(len(batch)) or np.eye(3, 512, dtype="float32")[np.arange(len(batch)) % 3]
    out = engine.get_photo_embeddings([Image.new("RGB", (60, 20))] * 5)
    assert len(out) == 5 and sum(calls) == 15 and max(calls) <= 8
    assert np.allclose(out[0][:3], 1 / np.sqrt(3), atol=1e-4)                                # the average of three views

    Image.fromarray(np.full((8, 8), 40000, "uint16")).save(tmp_path / "deep.png")
    assert abs(np.asarray(_open_photo(str(tmp_path / "deep.png")))[0, 0, 0] - 155) <= 1        # 40000 / 257
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (30, 20)).save(tmp_path / "phone.jpg", exif=exif)
    assert _open_photo(str(tmp_path / "phone.jpg")).size == (20, 30)


def test_scan_is_saved_along_the_way(library, monkeypatch):
    for i in range(5):
        cv2.imwrite(str(library / f"{i}.jpg"), np.zeros((50, 50, 3), "uint8"))
    vector = unit(RNG.normal(size=512))
    monkeypatch.setattr(server, "ai_pool", _pool([face(vector)]))
    monkeypatch.setattr(server, "FACE_SAVE_EVERY", 2)
    real, saves = server._save_faces, []

    def crash_on_third(found):
        if len(saves) == 2:
            raise KeyboardInterrupt
        saves.append(real(found))
        return saves[-1]
    monkeypatch.setattr(server, "_save_faces", crash_on_third)
    with pytest.raises(KeyboardInterrupt):
        server._run_face_detection_stage()
    cfg = server.CONFIG
    server.storage = VectorStorage(index_path=cfg.faiss_index_path, vector_path=cfg.embeddings_file)     # restart
    assert len(server.storage.paths) == 4
    monkeypatch.setattr(server, "_save_faces", real)
    assert server._run_face_detection_stage() == 1 and len(server.storage.paths) == 5


def test_cut_off_jpeg_is_still_readable(tmp_path):
    from engines.search_engine import _open_photo
    noise = cv2.GaussianBlur(RNG.integers(0, 255, (300, 300, 3), dtype="uint8"), (0, 0), 3)
    data = cv2.imencode(".jpg", noise)[1].tobytes()
    path = tmp_path / "写真.jpg"
    path.write_bytes(data[:int(len(data) * 0.8)])
    whole, cut = cv2.imdecode(np.frombuffer(data, np.uint8), 1), read_image(str(path))
    assert cut.shape == whole.shape and np.array_equal(cut[:150], whole[:150])
    assert _open_photo(str(path)).size == (300, 300)
    path.write_bytes(data[:20])
    assert read_image(str(path)) is None

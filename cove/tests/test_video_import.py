"""Importing and deleting videos (videoModules/api.py). Runs in its own process, on its own empty library."""
import os
import subprocess
import sys

SCRIPT = r"""
import os, subprocess, sys, time
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import imageio_ffmpeg
from fastapi.testclient import TestClient
import api
from core.database import add_video, update_video_vectors
import numpy as np

api._reindex_if_clip_model_changed = lambda: None
queued = []
real_enqueue, api.enqueue_video_processing = api.enqueue_video_processing, lambda path, **k: queued.append(path)
client = TestClient(api.app)                      # without "with": the start-up scan is not wanted here
work = sys.argv[3]

def make(name, *args):
    path = os.path.join(work, name)
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", *args, path], check=True)
    return path

def upload(path, name=None):
    with open(path, "rb") as f:
        return client.post("/index-video", files={"file": (name or os.path.basename(path), f)})

def videos():
    return {os.path.basename(v["path"]): v for v in client.get("/videos").json()["videos"]}

red = ["-f", "lavfi", "-i", "color=red:s=64x64:d=1"]
blue = ["-f", "lavfi", "-i", "color=blue:s=64x64:d=1"]
sound = make("sound.mp4", "-f", "lavfi", "-i", "sine=d=1")
clip, avi = make("clip.mp4", *red, "-pix_fmt", "yuv420p"), make("holiday.avi", *blue, "-c:v", "mjpeg")

# files without a readable picture are refused and leave nothing behind
bad = {"sound.mp4": open(sound, "rb").read(), "empty.mp4": b"", "text.mp4": b"hello" * 500, "cut.mp4": open(clip, "rb").read()[:300]}
for name, data in bad.items():
    path = os.path.join(work, "bad_" + name)
    open(path, "wb").write(data)
    answer = upload(path)
    assert answer.status_code == 422 and answer.json()["detail"], (name, answer.text)
assert videos() == {} and os.listdir(api.UPLOAD_DIR) == [] and queued == []

# one that is already on disk is marked instead of blocking the queue
stored = os.path.join(api.UPLOAD_DIR, "old_sound.mp4")
open(stored, "wb").write(open(sound, "rb").read())
started = time.time()
assert api.process_single_video(stored) == api.UNREADABLE and time.time() - started < 30
assert videos()["old_sound.mp4"]["label"] == api.UNREADABLE
assert api.process_single_video(os.path.join(api.UPLOAD_DIR, "deleted.mp4")) == "unknown" and "deleted.mp4" not in videos()

# names that merely end alike are different videos
assert upload(clip, "clip1.mp4").status_code == 200 and upload(avi, "1.avi").status_code == 200
assert {"clip1.mp4", "1.mp4"} <= set(videos())
for name in ("clip1", "1"):
    open(os.path.join(api.VID_THUMB_DIR, name + ".jpg"), "wb").write(b"x")
    open(os.path.join(api.AUDIO_DIR, name + ".mp3"), "wb").write(b"x")

# the same file again adds no copy, although the stored one was converted
update_video_vectors(videos()["1.mp4"]["id"], "blue", np.zeros(512, "float32"))
before = len(queued)
again = upload(avi, "1.avi").json()
assert again["video_id"] == videos()["1.mp4"]["id"] and len(queued) == before and "1 (2).mp4" not in videos()

# also when it was converted before fingerprints were kept; a different video of the same name is still imported
import sqlite3
with sqlite3.connect(api.DB_PATH) as db:
    db.execute("DELETE FROM meta WHERE key LIKE 'source:%'")
assert upload(avi, "1.avi").json()["message"] == "Already in the library" and "1 (2).mp4" not in videos()
other = make("other.avi", "-f", "lavfi", "-i", "testsrc=s=64x64:d=1", "-c:v", "mjpeg")
assert upload(other, "1.avi").json()["message"] == "Success" and "1 (2).mp4" in videos()
client.post("/videos/delete", json={"video_ids": [], "paths": ["1 (2).mp4"]})

# deleting removes exactly that video, with its cover and sound, and nothing outside the library
outside = os.path.join(work, "clip.mp4")
client.post("/videos/delete", json={"video_ids": [], "paths": ["1.mp4", outside]})
assert "1.mp4" not in videos() and "clip1.mp4" in videos()
assert os.path.exists(outside) and os.path.exists(os.path.join(api.UPLOAD_DIR, "clip1.mp4"))
assert os.listdir(api.VID_THUMB_DIR) == ["clip1.jpg"] and os.listdir(api.AUDIO_DIR) == ["clip1.mp3"]
assert upload(avi, "1.avi").json()["message"] == "Success"          # and it can be imported again

# sound is only extracted from videos of the library
assert "error" in client.post("/extract-audio", params={"video_path": sound}).json()

assert client.post("/name-person/1", params={"name": "  "}).status_code == 422
assert client.post("/name-person/1", params={"name": "Mum"}).status_code == 404
print("ALL GOOD")
"""


def test_importing_and_deleting_videos(tmp_path):
    cove = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    video = os.path.join(os.path.dirname(cove), "videoModules")
    library, work = tmp_path / "library", tmp_path / "work"
    library.mkdir(), work.mkdir()
    env = {**os.environ, "COVE_USER_DATA": str(library), "COVE_FORCE_CPU": "1", "COVE_AUTOTUNE": "0", "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-c", SCRIPT, video, cove, str(work)], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=work, timeout=90)
    assert "ALL GOOD" in done.stdout, done.stderr[-3000:]

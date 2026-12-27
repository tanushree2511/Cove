"""Grouping the faces found in videos (videoModules/core/face_processor.py)."""
import json
import os
import sqlite3
import subprocess
import sys

SCRIPT = """
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import sqlite3
import numpy as np
from core.database import init_db, DB_PATH
from core.face_processor import cluster_all_faces
init_db()
rng = np.random.default_rng(0)
unit = lambda v: v / np.linalg.norm(v)
a, noise = unit(rng.normal(size=512)), rng.normal(size=512)
b = unit(0.38 * a + np.sqrt(1 - 0.38 ** 2) * unit(noise - noise @ a * a))      # a look-alike: above the old 0.31 limit
db = sqlite3.connect(DB_PATH)
db.execute("INSERT INTO persons (id, name) VALUES (1, 'Mum')")
for v in [a, a, a, b, b]:
    db.execute("INSERT INTO faces (video_id, person_id, embedding, thumbnail_path, confidence) VALUES (1, 1, ?, 'x.jpg', 0.9)",
               (json.dumps(unit(v + 0.005 * rng.normal(size=512)).tolist()),))
db.commit(); db.close()
cluster_all_faces()
db = sqlite3.connect(DB_PATH)
print("RESULT" + json.dumps(db.execute("SELECT p.name, COUNT(*) FROM faces f JOIN persons p ON p.id = f.person_id GROUP BY p.id ORDER BY 2 DESC").fetchall()))
"""


def test_strangers_are_split_and_the_name_stays_with_the_right_person(tmp_path):
    cove = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    video = os.path.join(os.path.dirname(cove), "videoModules")
    env = {**os.environ, "COVE_USER_DATA": str(tmp_path), "COVE_FORCE_CPU": "1"}
    done = subprocess.run([sys.executable, "-c", SCRIPT, video, cove], capture_output=True, text=True, env=env, cwd=tmp_path)
    line = [l for l in done.stdout.splitlines() if l.startswith("RESULT")]
    assert line, done.stderr[-2000:]
    assert json.loads(line[0][6:]) == [["Mum", 3], [None, 2]]

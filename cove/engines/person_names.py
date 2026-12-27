"""Keep the names a user gave to people when the people list is rebuilt.

Every regrouping creates new person ids, so names are carried over through the faces themselves: each named person's
faces are found again in the new grouping and vote for the group that gets the name."""
import json
import os
import re
from collections import Counter, defaultdict

import numpy as np

SAME_FACE = 0.80        # the same face in the same photo, possibly measured again by a newer detector
_DEFAULT_NAME = re.compile(r"^(Person \d+|Unknown)?$")


def is_custom(name) -> bool:
    return not _DEFAULT_NAME.match((name or "").strip())


def collect(people: dict, storage) -> dict:
    """{person id: {"name", "photos", "faces": [[path, vector], ...]}} for everyone the user named."""
    labels = getattr(storage, "labels", None)
    named = {}
    for person_id, person in people.items():
        if not is_custom(person.get("name")):
            continue
        faces = []
        if labels is not None and storage.vector_matrix is not None:
            for i in np.nonzero(labels == _label_of(person_id))[0]:
                faces.append([storage.paths[i], storage.vector_matrix[i].tolist()])
        named[person_id] = {"name": person["name"], "photos": list(person.get("photos", [])), "faces": faces}
    return named


def _label_of(person_id: str) -> int:
    tail = person_id.rsplit("_", 1)[-1]
    return int(tail) if tail.isdigit() else -9


def assign(named: dict, vectors, paths, labels) -> dict:
    """{new label: name}. When two names claim one group, the one with more faces in it wins."""
    labels = np.asarray(labels)
    faces_in = defaultdict(list)
    for i, path in enumerate(paths):
        faces_in[path].append(i)
    group_photos = defaultdict(set)
    for path, label in zip(paths, labels):
        group_photos[int(label)].add(path)

    claims = []
    for person in named.values():
        votes = Counter()
        for path, vector in person["faces"]:
            rows = faces_in.get(path)
            if rows:
                similarity = np.asarray(vectors)[rows] @ np.asarray(vector, dtype="float32")
                best = int(similarity.argmax())
                if similarity[best] >= SAME_FACE and labels[rows[best]] >= 0:
                    votes[int(labels[rows[best]])] += 1
        if not votes and not person["faces"]:           # saved before faces were tracked: go by the photos
            photos = set(person["photos"])
            touched = Counter(int(labels[i]) for p in photos for i in faces_in.get(p, ()) if labels[i] >= 0)
            overlap = {g: len(photos & group_photos[g]) / len(photos | group_photos[g]) for g in touched}
            if overlap:
                best_group = max(overlap, key=lambda g: (overlap[g], -g))
                votes[best_group] = touched[best_group]
        if votes:
            group, count = max(votes.items(), key=lambda item: (item[1], -item[0]))
            claims.append((count, person["name"], group))
    names = {}
    for _, name, group in sorted(claims, key=lambda c: -c[0]):
        names.setdefault(group, name)
    return names


def save(path: str, named: dict) -> None:
    temp = f"{path}.tmp"
    with open(temp, "w", encoding="utf8") as f:
        json.dump(named, f)
    os.replace(temp, path)


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

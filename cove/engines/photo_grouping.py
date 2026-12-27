"""Group the faces of a photo library into people."""
import numpy as np

from engines.stable_cluster import StableIncrementalClusterer

MAX_REPEATS = 0.05      # tolerated share of repeated photos in a group (mirrors, collages, double detections)
SPLIT_STEP = 0.06       # how much stricter each new attempt at a contradictory group is
MAX_SPLITS = 6


def _cluster(embeddings, confident, thresholds):
    clusterer = StableIncrementalClusterer(dim=embeddings.shape[1], quality_min=0.5, **thresholds)
    clusterer.add(embeddings, norms=confident.astype("float32"))
    return clusterer.labels()


def group_faces(embeddings, photos, confident, thresholds) -> np.ndarray:
    """A label per face; -1 for an unclear face that matches nobody.

    A person appears once per photo. A group holding several faces of the same photos has merged different people, so
    it is clustered again with stricter thresholds until that contradiction is gone."""
    embeddings = np.asarray(embeddings, dtype="float32")
    confident = np.asarray(confident, dtype=bool)
    photos = np.asarray(photos)
    if len(embeddings) == 0:
        return np.array([], dtype=int)
    labels = np.asarray(_cluster(embeddings, confident, thresholds)).copy()
    next_label = int(labels.max()) + 1

    order = np.argsort(labels, kind="stable")
    groups = np.split(order, np.nonzero(np.diff(labels[order]))[0] + 1)
    pending = [(members, 1) for members in groups if len(members) > 1]
    while pending:
        members, attempt = pending.pop()
        if len(members) - len(np.unique(photos[members])) <= MAX_REPEATS * len(members):
            continue
        if attempt > MAX_SPLITS:
            sub = np.arange(len(members))
        else:
            stricter = {k: min(0.95, v + SPLIT_STEP * attempt) if k.endswith("threshold") else v
                        for k, v in thresholds.items()}
            sub = _cluster(embeddings[members], confident[members], stricter)
            pending += [(members[sub == s], attempt + 1) for s in np.unique(sub) if np.sum(sub == s) > 1]
        labels[members] = next_label + sub
        next_label += int(sub.max()) + 1

    _, labels, sizes = np.unique(labels, return_inverse=True, return_counts=True)
    labels[(sizes[labels] == 1) & ~confident] = -1
    return labels

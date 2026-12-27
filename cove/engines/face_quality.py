"""Which detected faces are good enough to identify a person.

Faces a recogniser can't read (tiny, blurred, covered, turned away, not a face) don't get random embeddings: they all
land near one common point, so they look like each other and chain hundreds of strangers into one "person". The
closeness of an embedding to that point therefore measures how unrecognisable the face is (the idea of Deng et al.,
"Harnessing Unrecognizable Faces for Improving Face Recognition", WACV 2023).

The centre and limits were measured on WIDER FACE val, COCO val2017 and LFW: 99.9% of LFW portraits, including
dark, blurred, low-resolution and eyes-covered versions, are below MAX_CLOSENESS."""
import base64
from typing import List, NamedTuple

import numpy as np

MIN_FACE_PX = 20             # smaller faces can't be told apart: not stored
MAX_CLOSENESS = 0.35         # cosine similarity to the unrecognisable centre
CONFIDENT_FACE_PX = 32       # only confident faces may join two groups together; others can only be added to one
CONFIDENT_SCORE = 0.65

# Per face model, because embeddings of different models are not comparable (float16, base64).
_CENTRES = {
    "edgeface_s": (
        "dZodpaEktaXBKDoiFyxmnIAaB6lgJEAhuKq2qLIL/icvpVaoQKEjn0GgnCBmImKhLJzIGW0gAhgTp7SrGyVLqn6oRCTDKtipPKIG"
        "qHSjTJ/PFOsg9qr7KDMjPSvvnFqTWaRRJ66lFicNq+6q6ikUHHYnQ6fJK1opFp+gI4CbfSuPGosod5uvpFipyCUHpkOSVaFLqGwk"
        "AKUFJM0cXAuHpLYrqKg9qP4orBpvppKZOiXGoSqox6CEkyuhSytcqHaqzSZaK1EmXShvIiwfGSh1IDEnwKQ1J6kd7aGiqvCnFCg7"
        "pgkoIKldHvkQmKKeJwWVGpyTKL2mJaXTLMOin6wMJZyoZxWepl6p46zoJrYjFyLEo3MnAKciFTAlMCKWKBoWlhmaKFirNybhmEgm"
        "56BMGeyoz59vpS2PYQljojmoFBXiqSanv6iEnCKqq6fup+QeAyx1FMUjHiFTJ4oV/aevnh+oXR3AoVEpYyXuKeIk/qF4KG0eSyWw"
        "KAmqe6OEpn0hSaGpqGIryx0GIxOZFymxI8YovCRMqG0pE6BMqKgrwKlmIp6omqkgpmslu6UgJScoBypHptWqKicmKEmpaCnPOKeY"
        "96v2KqAkLCS6niWjFygxke6mgaDrKKSr1yQoqV4p4ySWKzQnTp9dHaWlTZmyITwhyiJ8JTMszRswqDcqUSqxqQypJSwbprys96t5"
        "qYcoMKU6HJ+dGaqYo70ltqdyIaKnESnxJPomEKURGmQozSYVqSGmKKbSn1yrXCE6JmOmfJ6Gql+m3CQQIWoo3Zw6KlKsCag2qYSl"
        "eiDeIPWiWKLdJxYodynhJB0qXKmmoMMoWaR1oKao+yZpqJqqgyT5Jw4hViaVKDmpJDWjGQmmUBu1qY4rpKjWKXkeVqlxqGYkGCSR"
        "pdiYsB8HKcoqrSg2piws76kYpLIl06iYqKuYBh/SoMCsvqNVKW8cuSi6qNAoex82DSKgECfhKwunsqmPKK6iaS29piyjE6D9nrOp"
        "VKv0pJyirqg+pxckfyEsoEGpEKjHJVAq6JzppYKpzSkFKxOr2qbbqU+GHigzLA+sSyippoSl0hDyI44qQyovJkafEqgEqdsmyKak"
        "nBkpTKlMpeMh9qa4IwKWFSQtoKIiyq1mpvCoHCQDKcgrzCVUpighxafsIiir6SB2JXQn8qNEqU0sAKcgpZUirikTqQUglCoDprwZ"
        "ep0QKt4kXqloIzAkVh9foCuosB+LKDql16GVkXcn+C2KJuEl5iXFGlIqZp+aHK4otKANp5gd2CuLLCGkHaPDqH6ixpvQps8qMign"
        "K7kk6ymzoaGg3CiSLWqkyqlPpXuhF6aVq8KoGimnmaAo1B0kqaerEKvKHaEcSyTiIA=="
    ),
}
_decoded = {}


class UsableFace(NamedTuple):
    embedding: np.ndarray
    confident: bool


def _centre(face_model):
    if face_model not in _decoded:
        text = _CENTRES.get(face_model)
        _decoded[face_model] = None if text is None else np.frombuffer(base64.b64decode(text), dtype="<f2").astype("float32")
    return _decoded[face_model]


def usable_faces(faces, face_model) -> List[UsableFace]:
    """The recognisable faces of one photo, largest first."""
    centre = _centre(face_model)
    found = []
    for face in faces:
        width, height = face.bbox[2] - face.bbox[0], face.bbox[3] - face.bbox[1]
        side = min(width, height)
        if side < MIN_FACE_PX:
            continue
        embedding = np.asarray(face.embedding, dtype="float32")
        norm = float(np.linalg.norm(embedding))
        if norm == 0 or (centre is not None and float(embedding @ centre) / norm >= MAX_CLOSENESS):
            continue
        confident = side >= CONFIDENT_FACE_PX and float(face.det_score) >= CONFIDENT_SCORE
        found.append((float(width * height), UsableFace(embedding, bool(confident))))
    found.sort(key=lambda item: item[0], reverse=True)
    return [face for _, face in found]

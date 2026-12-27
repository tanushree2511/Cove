"""Store uploaded files without ever overwriting a different file that has the same name."""
import filecmp
import os
import shutil
import uuid


def store_upload(source, folder: str, filename: str, unique_stem: bool = False, check=None) -> str:
    """Save the open file `source` in `folder` and return the name it got.

    An identical file that is already there is reused; a different one is kept, and the new file becomes "name (2).ext".
    `unique_stem` also avoids names that differ only in their extension. `check(path)` may raise ValueError to refuse
    the file, in which case nothing is stored."""
    name = os.path.basename(filename.replace("\\", "/"))
    stem, ext = os.path.splitext(name)
    os.makedirs(folder, exist_ok=True)
    temp = os.path.join(folder, f".{uuid.uuid4().hex}.part")
    try:
        with open(temp, "wb") as out:
            shutil.copyfileobj(source, out)
        if check is not None:
            check(temp)
        number = 1
        while True:
            candidate = name if number == 1 else f"{stem} ({number}){ext}"
            target = os.path.join(folder, candidate)
            if os.path.exists(target):
                if filecmp.cmp(temp, target, shallow=False):
                    return candidate
            elif not (unique_stem and _stem_taken(folder, os.path.splitext(candidate)[0])):
                os.rename(temp, target)
                return candidate
            number += 1
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def _stem_taken(folder: str, stem: str) -> bool:
    return any(os.path.splitext(existing)[0].lower() == stem.lower() for existing in os.listdir(folder))

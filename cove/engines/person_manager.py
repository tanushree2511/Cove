import json
import logging
import os
import shutil
import threading
import time
from typing import Optional

from config.vision_config import CONFIG

logger = logging.getLogger(__name__)
_file_lock = threading.RLock()


class PersonManager:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or CONFIG.people_db_path
        self.people = self.load_db()

    def load_db(self):
        """The saved people. A damaged file is set aside and replaced by the previous version, which is always kept."""
        with _file_lock:
            if not os.path.exists(self.db_path):
                return {}
            try:
                return self._read(self.db_path)
            except ValueError as exc:
                damaged = f"{self.db_path}.damaged"
                logger.error("%s is damaged (%s); it was moved to %s", self.db_path, exc, damaged)
                os.replace(self.db_path, damaged)
            try:
                people = self._read(self._backup)
            except (OSError, ValueError):
                return {}
            shutil.copyfile(self._backup, self.db_path)
            return people

    @property
    def _backup(self):
        return f"{self.db_path}.bak"

    @staticmethod
    def _read(path):
        with open(path, 'r', encoding='utf-8') as f:
            people = json.load(f)
        if not isinstance(people, dict):
            raise ValueError("not a list of people")
        return people

    def save(self):
        """Written to a new file first, so that a crash can't leave a half-written one."""
        with _file_lock:
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
            temp = f"{self.db_path}.tmp"
            with open(temp, 'w', encoding='utf-8') as f:
                json.dump(self.people, f, indent=4)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(self.db_path):
                shutil.copyfile(self.db_path, self._backup)
            for attempt in range(20):
                try:
                    return os.replace(temp, self.db_path)
                except PermissionError:          # Windows: another program (backup, virus scanner) has it open
                    if attempt == 19:
                        raise
                    time.sleep(0.05)

    def save_people(self, clusters, valid_paths, overwrite=False, names=None):
        """
        Syncs clustering results to the DB.
        names: optional {label: name} for people the user has named.
        overwrite=True will WIPE the database clean before saving (Useful for tuning).
        """
        if overwrite:
            print("⚠️ Overwrite Mode: Clearing old database...")
            self.people = {}

        for i, label in enumerate(clusters):
            if label == -1: continue # Skip noise
            
            person_id = f"Person_{label}"
            
            # Create person if not exists
            if person_id not in self.people:
                self.people[person_id] = {"name": f"Person {int(label) + 1}", "photos": []}
            elif self.people[person_id].get("name") in ("Unknown", None, ""):
                self.people[person_id]["name"] = f"Person {int(label) + 1}"
            if names and int(label) in names:
                self.people[person_id]["name"] = names[int(label)]
            
            self.people[person_id]["photos"].append(valid_paths[i])     # duplicates are removed below
        
        # Ensure all photo lists within every person are strictly deduplicated
        for pid in list(self.people.keys()):
            seen = set()
            unique_photos = []
            for p in self.people[pid].get("photos", []):
                if p not in seen:
                    seen.add(p)
                    unique_photos.append(p)
            self.people[pid]["photos"] = unique_photos

        # Save to disk
        self.save()

        print(f"✅ People DB updated. Database now has {len(self.people)} unique people.")

    def rename_person(self, person_id, new_name):
        if person_id in self.people:
            self.people[person_id]["name"] = new_name
            self.save()
            print(f"👤 {person_id} is now known as {new_name}")

    def remove_photos(self, paths_to_remove):
        """Remove specific photo paths from every person; drops people left with zero photos."""
        paths_to_remove = set(paths_to_remove)
        changed = False

        for person_id in list(self.people.keys()):
            photos = self.people[person_id].get("photos", [])
            remaining = [p for p in photos if p not in paths_to_remove]
            if len(remaining) != len(photos):
                changed = True
                if remaining:
                    self.people[person_id]["photos"] = remaining
                else:
                    del self.people[person_id]

        if changed:
            self.save()

        return changed
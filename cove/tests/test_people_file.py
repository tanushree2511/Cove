"""people_db.json holds the names the user gave: it must survive crashes and damage."""
import json

import pytest

from engines.person_manager import PersonManager


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "people_db.json"
    pm = PersonManager(str(path))
    pm.save_people([0, 1], ["a.jpg", "b.jpg"])
    pm.rename_person("Person_0", "अनुष्का")
    pm.rename_person("Person_1", "Mum")
    return path


@pytest.mark.parametrize("damage", ["", "{broken", "[1, 2]"])
def test_damaged_file_is_replaced_by_the_previous_version(db, damage):
    db.write_text(damage)
    people = PersonManager(str(db)).people
    assert people["Person_0"]["name"] == "अनुष्का" and len(people) == 2
    assert (db.parent / "people_db.json.damaged").read_text() == damage
    assert json.loads(db.read_text()) == people


def test_damaged_without_a_previous_version_starts_empty(tmp_path):
    path = tmp_path / "people_db.json"
    path.write_text("{broken")
    assert PersonManager(str(path)).people == {}
    assert (tmp_path / "people_db.json.damaged").exists()


def test_crash_while_saving_keeps_the_old_file(db, monkeypatch):
    before = db.read_text()
    monkeypatch.setattr("engines.person_manager.json.dump", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
    with pytest.raises(RuntimeError):
        PersonManager(str(db)).rename_person("Person_0", "x")
    assert db.read_text() == before

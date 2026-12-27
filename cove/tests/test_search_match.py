"""Telling real searches and matches from nonsense (engines/search_match.py)."""
import os

import numpy as np
import pytest
from tokenizers import Tokenizer

from engines import search_match
from engines.search_match import MatchJudge, why_unsearchable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def tokenizer():
    return Tokenizer.from_file(os.path.join(ROOT, "models", "tokenizer.json"))


@pytest.mark.parametrize("query", ["dog", "a dog on the beach", "birtday cake", "skiers", "gauze", "Anushka", "café", "TV", "2024",
                                   "asdfgh dog", "motorcyle", "kabaddi", "Taj Mahal", "diwali lamps", "biryani"])
def test_words_names_and_typos_are_searched_for(tokenizer, query):
    assert why_unsearchable(query, tokenizer) is None


@pytest.mark.parametrize("query,problem", [("asdfgh qwerty", "nonsense"), ("zzzzz", "nonsense"), ("lkjhg", "nonsense"), ("!!!", "nonsense"),
                                           ("1234567", "nonsense"), ("कुत्ता", "language"), ("狗", "language")])
def test_what_cannot_be_searched_for(tokenizer, query, problem):
    assert why_unsearchable(query, tokenizer) == problem


def test_phrases_file_belongs_to_the_phrases():
    vectors = np.load(search_match.PHRASES_FILE)
    assert vectors.shape == (len(search_match._PHRASES), 512)
    judge = MatchJudge(lambda text: pytest.fail("must not be computed"))
    dog = judge.phrases()[search_match._PHRASES.index("a dog")]
    house = judge.phrases()[search_match._PHRASES.index("a house")]
    assert not judge.is_weak(dog, [dog, house], 2) and judge.is_weak(dog, [house], 1)


def test_works_without_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(search_match, "PHRASES_FILE", str(tmp_path / "none.npy"))
    encoded = []
    judge = MatchJudge(lambda text: encoded.append(text) or np.eye(512, dtype="float32")[len(encoded)])
    judge.phrases(), judge.phrases()
    assert len(encoded) == len(search_match._PHRASES)


def test_a_picture_that_matches_everything_does_not_win():
    phrases = np.load(search_match.PHRASES_FILE).astype("float32")
    phrases /= np.linalg.norm(phrases, axis=1, keepdims=True)
    query = phrases[search_match._PHRASES.index("a dog")]
    side = np.linalg.svd(phrases, full_matrices=True)[2][-1]          # a direction no phrase points in
    average = phrases.mean(0) / np.linalg.norm(phrases.mean(0))
    dog = 0.30 * query + side * 0.95                                  # clearly a dog, nothing else
    magnet = 0.36 * average + side * 0.93                             # similar to every text
    dog, magnet = dog / np.linalg.norm(dog), magnet / np.linalg.norm(magnet)
    assert magnet @ query > dog @ query                               # the plain similarity is fooled
    scores = MatchJudge(None).fair_scores(query, np.stack([magnet, dog]))
    assert scores[1] > scores[0]

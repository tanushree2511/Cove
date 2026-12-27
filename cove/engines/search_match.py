"""Does anything in the library really show what was searched for?

CLIP gives every picture a score for every text, also for nonsense and for things that are in no picture, and those
scores overlap with the ones of real matches. Two checks help:

* `why_unsearchable` recognises text that is not words at all, and scripts the (English) model cannot read.
* `MatchJudge` compares the query with ordinary phrases: a picture shows it only if the query describes that picture
  about as well as the phrases do. On 5,000 labelled COCO photos, with a threshold tuned on half of the 80 object
  types and checked on the other half, this marks 60-64% of the searches for something no photo shows as weak, and
  7-11% of those for something that is there (1-2% of searches written as a sentence). Scenery is marked more often
  ("mountain", "sunset over water"), however good the photos are. So it only means "less sure": callers must still
  show the results and must not say that nothing was found.
"""
import math
import os
import re
import threading
from collections import Counter

import numpy as np

_PHRASES = (
    'a man|a woman|a child|a baby|a group of people|a crowd|a portrait of a person|a selfie|'
    'a family|friends smiling|a couple|an old person|a boy|a girl|a face close up|'
    'a person in a suit|a person in uniform|a politician giving a speech|an actor|an athlete|'
    'a musician on stage|a dancer|a chef|a doctor|a worker|a soldier|a police officer|a dog|'
    'a cat|a horse|a cow|a sheep|a bird|a duck|a fish|an elephant|a bear|a zebra|a giraffe|'
    'a lion|a monkey|an insect|a butterfly|a wild animal|a pet|a farm|a zoo|a car|a truck|'
    'a bus|a train|a motorcycle|a bicycle|an airplane|a boat|a ship|a helicopter|a traffic jam|'
    'a road|a highway|a street|a street sign|a traffic light|a parking lot|a bridge|a tunnel|'
    'a city skyline|a tall building|a house|a church|a castle|a tower|a monument|a statue|a shop|'
    'a market|a restaurant|a cafe|a bar|an office|a classroom|a library|a hospital|a hotel room|'
    'a bedroom|a living room|a kitchen|a bathroom|a toilet|a sink|a garage|a staircase|a hallway|'
    'a window|a door|a wall|a floor|a table|a chair|a sofa|a bed|a lamp|a clock|a mirror|'
    'a television|a computer|a laptop|a phone|a camera|a keyboard|a book|a newspaper|a document|'
    'text on a page|a screenshot|a map|a chart|a drawing|a painting|a cartoon|a logo|a poster|'
    'a toy|a teddy bear|a doll|a ball|a game|a tennis match|a football match|a baseball game|'
    'a basketball game|skiing|snowboarding|surfing|swimming|skateboarding|running|cycling|'
    'climbing|fishing|dancing|yoga|a gym|a stadium|a race|food|a pizza|a sandwich|a cake|'
    'fruit|vegetables|a salad|soup|meat|bread|dessert|ice cream|breakfast|a drink|coffee|wine|'
    'beer|a bottle|a cup|a plate|a knife|a fork|a bowl|a refrigerator|an oven|a flower|a tree|'
    'a forest|a garden|a park|grass|a field|a mountain|a hill|a desert|a beach|the sea|a lake|'
    'a river|a waterfall|an island|the sky|clouds|a sunset|a sunrise|the night sky|the moon|'
    'stars|rain|snow|ice|fog|a storm|lightning|fire|smoke|fireworks|a rainbow|autumn leaves|'
    'spring blossom|winter|summer|a wedding|a birthday party|a concert|a parade|a festival|'
    'a protest|a meeting|a conference|a ceremony|a graduation|christmas|a holiday|travel|camping|'
    'a tent|a picnic|a playground|a swimming pool|an umbrella|a hat|glasses|sunglasses|a tie|'
    'a dress|shoes|a bag|a suitcase|jewellery|a watch|clothes|a mask|a flag|a sign|money|'
    'tools|a machine|a factory|construction|a pipe|a wire|metal|wood|stone|glass|plastic|'
    'paper|fabric|water|sand|mud|a shadow|a reflection|a pattern|a texture|a dark picture|'
    'a bright picture|a blurry picture|a black and white photo|an old photo|an aerial view|'
    'a close up|something red|something blue|something green|something yellow|something white|'
    'something black|something pink|something orange|many objects|an empty room|a messy room|'
    'a pile of things|a shelf|a box|a gift|a balloon|a candle|a musical instrument|a guitar|'
    'a piano|a microphone|a robot|a rocket|space|science|art|sports|nature|an animal|a vehicle|'
    'a building|furniture|electronics|a person working|a person sitting|a person standing|'
    'a person eating|a person sleeping|a person talking|a person playing|'
).strip('|').split('|')

PHRASES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'search_phrases.npy')      # for ViT-B/16

_TEMPERATURE = 0.01
_SAME_MEANING = 0.9                # phrases this close to the query say the same thing and are no competition
_BASE, _PER_DECADE = -0.0868, 0.0244      # the best of many pictures scores higher by chance: the bar rises with their number
_MOST_PICTURES = 5000              # ...as far as it was measured
CANDIDATES = 500                   # the best-scoring pictures that are worth judging

_USUAL_TEMPERATURE, _USUAL_WEIGHT = 0.02, 0.8
_USUAL_LEVEL = 0.21                # what an average photo gets, so that corrected scores stay in the usual range
WEAK_RESULTS = 12                  # how many to show when unsure
SCORE_RANGE = 0.05                 # results within this of the best one are shown: finds 66% of an object's photos
                                   # instead of 52% (at most 40 shown), and as many of those shown are right (80%)

_KEYBOARD_ROWS = ('qwertyuiop', 'asdfghjkl', 'zxcvbnm')
_KEYBOARD_ROWS += tuple(row[::-1] for row in _KEYBOARD_ROWS)
_UNPRONOUNCEABLE = -4.35           # mean log-probability of a word's letters; of 2,340 rare caption words none is below


class _Spelling:
    """How English-looking a word is, from the letter sequences of the words the search model knows."""

    def __init__(self, tokenizer):
        self.words = {t[:-4] for t in tokenizer.get_vocab() if re.fullmatch(r'[a-z]{3,}</w>', t)}
        self.triples, self.pairs = Counter(), Counter()
        for word in self.words:
            for i, padded in self._steps(word):
                self.triples[padded[i - 2:i + 1]] += 1
                self.pairs[padded[i - 2:i]] += 1

    @staticmethod
    def _steps(word):
        padded = f'^^{word}$'
        return [(i, padded) for i in range(2, len(padded))]

    def is_word(self, word: str) -> bool:
        if len(word) >= 3 and len(set(word)) == 1:
            return False
        if word in self.words or len(word) <= 3:
            return True
        if any(word[i:i + 5] in row for row in _KEYBOARD_ROWS for i in range(len(word) - 4)):
            return False
        steps = self._steps(word)
        score = sum(math.log((self.triples[p[i - 2:i + 1]] + 0.05) / (self.pairs[p[i - 2:i]] + 1.35)) for i, p in steps)
        return score / len(steps) >= _UNPRONOUNCEABLE


_spelling = None


def why_unsearchable(query: str, tokenizer):
    """None if the query can be searched for, 'language' if it is in a script the model does not know, 'nonsense' if
    no part of it is a word. Unknown but pronounceable words (names, typos) are searched for."""
    global _spelling
    text = query.lower()
    if not re.search(r'[a-z\u00df-\u024f]', text):
        if any(ch.isalpha() for ch in text):
            return 'language'
        return None if re.search(r'(?<!\d)\d{1,4}(?!\d)', text) else 'nonsense'
    words = re.findall(r'[a-z]+', text)
    if not words or re.search(r'[\u00df-\u024f]', text):
        return None
    if _spelling is None:
        _spelling = _Spelling(tokenizer)
    return None if any(_spelling.is_word(word) for word in words) else 'nonsense'


class MatchJudge:
    """`encode(text)` must return the model's embedding of a text. The phrases' embeddings come with the app; they are
    computed, once, only if that file is missing (this takes some seconds on a slow computer)."""

    def __init__(self, encode):
        self._encode = encode
        self._phrases = None
        self._lock = threading.Lock()

    def phrases(self):
        with self._lock:
            if self._phrases is None:
                try:
                    found = np.load(PHRASES_FILE).astype('float32')
                    if len(found) != len(_PHRASES):
                        raise ValueError('made for other phrases')
                except (OSError, ValueError):
                    found = np.stack([np.asarray(self._encode(p), dtype='float32').ravel() for p in _PHRASES])
                self._phrases = found / np.linalg.norm(found, axis=1, keepdims=True)
            return self._phrases

    def fair_scores(self, query_vector, pictures) -> np.ndarray:
        """Similarities to the query, corrected for pictures that score high for any text (and would show up in every
        search). COCO captions, held-out half, 5,000 photos: right photo first for 40% instead of 36%, in the top 10
        for 77% instead of 71%; searches for an object: mean average precision 0.59 instead of 0.54."""
        others = np.asarray(pictures, dtype='float32') @ self.phrases().T
        best = others.max(axis=1, keepdims=True)
        usual = best[:, 0] + _USUAL_TEMPERATURE * np.log(np.exp((others - best) / _USUAL_TEMPERATURE).mean(axis=1))
        return np.asarray(pictures, dtype='float32') @ np.asarray(query_vector, dtype='float32').ravel() - _USUAL_WEIGHT * (usual - _USUAL_LEVEL)

    def is_weak(self, query_vector, pictures, total: int) -> bool:
        """True if none of `pictures` (embeddings of the best-scoring ones out of `total`) clearly shows the query."""
        query = np.asarray(query_vector, dtype='float32').ravel()
        query = query / np.linalg.norm(query)
        pictures = np.asarray(pictures, dtype='float32')
        pictures = pictures / (np.linalg.norm(pictures, axis=1, keepdims=True) + 1e-9)
        phrases = self.phrases()
        others = pictures @ phrases[phrases @ query < _SAME_MEANING].T
        best = others.max(axis=1, keepdims=True)
        typical = best[:, 0] + _TEMPERATURE * np.log(np.exp((others - best) / _TEMPERATURE).sum(axis=1))
        bar = _BASE + _PER_DECADE * math.log10(min(max(total, 1), _MOST_PICTURES))
        return float((pictures @ query - typical).max()) < bar

import numpy as np

from narratune import prosody

RATE = 1000


def tone(seconds):
    return 0.5 * np.ones(int(seconds * RATE), np.float32)


def hush(seconds):
    return np.zeros(int(seconds * RATE), np.float32)


def test_passage_groups_sentences_of_one_paragraph_up_to_the_limit():
    sentences = [{"t": "a" * 100, "p": 0}, {"t": "b" * 100, "p": 0}, {"t": "c" * 100, "p": 0}, {"t": "d", "p": 1}]
    assert [prosody.passage(sentences, i) for i in range(4)] == [range(0, 2), range(0, 2), range(2, 3), range(3, 4)]


def test_trim_removes_long_silences_at_both_ends():
    out = prosody.trim(np.concatenate([hush(0.5), tone(1), hush(1)]), RATE)
    assert abs(len(out) / RATE - (1 + 2 * prosody.EDGE)) < 0.03


def test_split_cuts_inside_the_pause_and_keeps_every_sample():
    audio = np.concatenate([tone(1), hush(0.3), tone(2)])
    first, second = prosody.split(audio, RATE, ["x" * 10, "y" * 20])
    assert 1.0 <= len(first) / RATE <= 1.3
    assert len(first) + len(second) == len(audio)

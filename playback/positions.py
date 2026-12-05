from dataclasses import dataclass

from program.catalog import fields, identifier, invalid, missing
from release.editions import FrozenCue
from revision.occurrences import SourceWord


@dataclass(frozen=True)
class WordPosition:
    cue: str
    word: int
    track: str
    source: SourceWord

    def result(self):
        return {'cue': self.cue, 'word': self.word}


def locate_cue(cues, cue_id):
    target = identifier(cue_id, 'cue')
    for cue in cues:
        if cue.id == target:
            return cue
    raise missing('cue', target)


def locate_position(cue: FrozenCue, word, *, capture=False):
    if type(word) is not int or not 0 <= word < len(cue.span.tokens):
        if capture:
            raise invalid('Word position is outside the cue playback array', 'invalid_position')
        raise missing('position', {'cue': cue.id, 'word': word})
    return WordPosition(cue.id, word, cue.track, cue.span.tokens[word])


def ordered_word_positions(edition, track):
    return tuple(WordPosition(cue.id, index, cue.track, source)
                 for cue in edition.cues if cue.track == track
                 for index, source in enumerate(cue.span.tokens))


def resolve_word_range(edition, start, end):
    fields(start, ('cue', 'word'))
    fields(end, ('cue', 'word'))
    first = locate_position(locate_cue(edition.cues, start['cue']), start['word'], capture=True)
    last = locate_position(locate_cue(edition.cues, end['cue']), end['word'], capture=True)
    if first.track != last.track:
        raise invalid('Excerpt endpoints must be on the same oral track', 'cross_track')
    stream = ordered_word_positions(edition, first.track)
    first_index = stream.index(first)
    last_index = stream.index(last)
    if last_index < first_index:
        raise invalid('Excerpt endpoints are in reverse playback order', 'invalid_range')
    return stream[first_index:last_index + 1]

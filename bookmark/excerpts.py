from dataclasses import dataclass

from revision.occurrences import SourceSpan


@dataclass(frozen=True)
class SavedExcerpt:
    edition: int
    program: str
    track: str
    start: tuple[str, int]
    end: tuple[str, int]
    span: SourceSpan

    def result(self):
        return {'edition': self.edition, 'program': self.program, 'track': self.track,
                'start': {'cue': self.start[0], 'word': self.start[1]},
                'end': {'cue': self.end[0], 'word': self.end[1]}, 'words': self.span.words,
                'sources': [token.result() for token in self.span.tokens]}


def freeze_excerpt(edition, positions):
    first = positions[0]
    last = positions[-1]
    return SavedExcerpt(edition.id, edition.program, first.track, (first.cue, first.word),
                        (last.cue, last.word), SourceSpan(tuple(p.source for p in positions)))

from dataclasses import dataclass

from playback.positions import WordPosition
from release.editions import FrozenCue


@dataclass(frozen=True)
class SourceDetail:
    cue: FrozenCue
    position: WordPosition | None

    def result(self):
        result = self.cue.result()
        if self.position is None:
            result['sources'] = [token.result() for token in self.cue.span.tokens]
        else:
            result['position'] = self.position.result()
            result['words'] = [self.position.source.word]
            result['sources'] = [self.position.source.result()]
        return result


def describe_source(cue, position=None):
    return SourceDetail(cue, position).result()

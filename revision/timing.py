from dataclasses import dataclass

from program.catalog import integer, invalid


@dataclass(frozen=True)
class CueInterval:
    start_ms: int
    end_ms: int

    def result(self):
        return {'start_ms': self.start_ms, 'end_ms': self.end_ms}


def validate_interval(start_ms, end_ms):
    start = integer(start_ms, 'start_ms')
    end = integer(end_ms, 'end_ms')
    if start >= end:
        raise invalid('Cue interval must have positive length', 'invalid_interval')
    return CueInterval(start, end)


def split_interval(interval, cut_ms):
    cut = integer(cut_ms, 'split_ms')
    if not interval.start_ms < cut < interval.end_ms:
        raise invalid('split_ms must be strictly inside the cue', 'invalid_interval')
    return CueInterval(interval.start_ms, cut), CueInterval(cut, interval.end_ms)


def move_interval(start_ms, end_ms):
    return validate_interval(start_ms, end_ms)

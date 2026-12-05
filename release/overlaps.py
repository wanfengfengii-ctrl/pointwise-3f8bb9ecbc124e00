from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class TimingReport:
    gaps: tuple[dict, ...]
    overlaps: tuple[dict, ...]

    def result(self):
        return {'gaps': list(self.gaps), 'overlaps': list(self.overlaps)}


def analyze_timing(ordered):
    by_track = defaultdict(list)
    for cue in ordered:
        by_track[cue.track].append(cue)

    gaps = []
    overlaps = []
    for track, cues in sorted(by_track.items()):
        active = []
        covered_end = cues[0].start_ms
        for cue in cues:
            if cue.start_ms > covered_end:
                gaps.append({'track': track, 'start_ms': covered_end, 'end_ms': cue.start_ms})
            active = [earlier for earlier in active if earlier.end_ms > cue.start_ms]
            for earlier in active:
                overlaps.append({'track': track, 'first': earlier.id, 'second': cue.id,
                                 'start_ms': cue.start_ms,
                                 'end_ms': min(earlier.end_ms, cue.end_ms)})
            active.append(cue)
            covered_end = max(covered_end, cue.end_ms)
    return TimingReport(tuple(gaps), tuple(overlaps))

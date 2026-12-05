def ordered_cues(cues):
    return tuple(sorted(cues, key=lambda cue: (cue.start_ms, cue.track, cue.id)))

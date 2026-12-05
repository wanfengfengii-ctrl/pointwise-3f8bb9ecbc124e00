from dataclasses import dataclass, replace

from program.catalog import conflict, fields, identifier, integer, invalid, missing
from program.materials import MaterialCatalog
from program.tracks import TrackCatalog
from revision.occurrences import SourceSpan, copy_source_span, new_occurrence, split_source_span
from revision.timing import CueInterval, move_interval, split_interval, validate_interval


@dataclass(frozen=True)
class Cue:
    id: str
    track: str
    interval: CueInterval
    span: SourceSpan

    @property
    def start_ms(self):
        return self.interval.start_ms

    @property
    def end_ms(self):
        return self.interval.end_ms

    def snapshot(self):
        return {'cue': self.id, 'track': self.track, **self.interval.result(),
                'tokens': self.span.snapshot()}

    @classmethod
    def load(cls, record):
        return cls(record['cue'], record['track'],
                   CueInterval(record['start_ms'], record['end_ms']),
                   SourceSpan.load(record['tokens']))

    def result(self):
        return {'cue': self.id, 'track': self.track, **self.interval.result(),
                'words': self.span.words}


def _cue_at(cues, value):
    key = identifier(value, 'cue')
    if key not in cues:
        raise missing('cue', key)
    return cues[key]


def _free_cue(cues, value, field, reusable=None):
    key = identifier(value, field)
    if key in cues and key != reusable:
        raise conflict('duplicate_cue', f'Cue {key} is already in this draft')
    return key


def _material_span(db, program, track, request):
    material = MaterialCatalog(db).get(program, identifier(request['material'], 'material'))
    if material.track != track:
        raise invalid('Material belongs to a different oral track', 'cross_track')
    selection = material.selection(request.get('from_word', 0),
                                   request.get('to_word', len(material.words)))
    occurrence = new_occurrence(db, program, track, request['action'])
    return SourceSpan.from_material(occurrence, material.id, selection)


def _new_cue(db, program, cues, request):
    fields(request, ('action', 'cue', 'track', 'material', 'start_ms', 'end_ms'),
           ('from_word', 'to_word'))
    cue_id = _free_cue(cues, request['cue'], 'cue')
    track = TrackCatalog(db).get(program, identifier(request['track'], 'track'))
    interval = validate_interval(request['start_ms'], request['end_ms'])
    span = _material_span(db, program, track.id, request)
    cues[cue_id] = Cue(cue_id, track.id, interval, span)


def _split(cues, request):
    fields(request, ('action', 'cue', 'left', 'right', 'at', 'split_ms'))
    original = _cue_at(cues, request['cue'])
    left = _free_cue(cues, request['left'], 'left', original.id)
    right = _free_cue(cues, request['right'], 'right', original.id)
    if left == right:
        raise conflict('duplicate_cue', 'Split outputs need distinct cue identifiers')
    left_time, right_time = split_interval(original.interval, request['split_ms'])
    left_span, right_span = split_source_span(original.span, request['at'])
    del cues[original.id]
    cues[left] = Cue(left, original.track, left_time, left_span)
    cues[right] = Cue(right, original.track, right_time, right_span)


def _copy(db, program, cues, request):
    fields(request, ('action', 'cue', 'target', 'start_ms', 'end_ms'))
    original = _cue_at(cues, request['cue'])
    target = _free_cue(cues, request['target'], 'target')
    interval = validate_interval(request['start_ms'], request['end_ms'])
    occurrence = new_occurrence(db, program, original.track, 'copy')
    cues[target] = Cue(target, original.track, interval, copy_source_span(original.span, occurrence))


def _word_interval(cue, request):
    start = integer(request.get('at'), 'at')
    end = start + integer(request.get('count'), 'count', 1)
    if end > len(cue.span.tokens):
        raise invalid('Edited word range lies outside the cue', 'invalid_word_range')
    return start, end


def _delete(cues, request):
    fields(request, ('action', 'cue'), ('at', 'count'))
    cue = _cue_at(cues, request['cue'])
    if 'at' not in request and 'count' not in request:
        del cues[cue.id]
        return
    start, end = _word_interval(cue, request)
    remaining = cue.span.tokens[:start] + cue.span.tokens[end:]
    if remaining:
        cues[cue.id] = replace(cue, span=SourceSpan(remaining))
    else:
        del cues[cue.id]


def _replace_words(db, program, cues, request):
    fields(request, ('action', 'cue', 'at', 'count', 'material'), ('from_word', 'to_word'))
    cue = _cue_at(cues, request['cue'])
    start, end = _word_interval(cue, request)
    addition = _material_span(db, program, cue.track, request)
    updated = cue.span.tokens[:start] + addition.tokens + cue.span.tokens[end:]
    cues[cue.id] = replace(cue, span=SourceSpan(updated))


def apply_cue_edit(db, program, existing, request):
    cues = {cue.id: cue for cue in existing}
    action = request.get('action')
    if action in ('adopt', 'insert'):
        _new_cue(db, program, cues, request)
    elif action == 'move':
        fields(request, ('action', 'cue', 'start_ms', 'end_ms'))
        cue = _cue_at(cues, request['cue'])
        interval = move_interval(request['start_ms'], request['end_ms'])
        cues[cue.id] = replace(cue, interval=interval)
    elif action == 'split':
        _split(cues, request)
    elif action == 'copy':
        _copy(db, program, cues, request)
    elif action == 'delete':
        _delete(cues, request)
    elif action == 'replace':
        _replace_words(db, program, cues, request)
    else:
        raise invalid('Unknown draft action', 'invalid_action')
    return tuple(cues.values())

from program.catalog import Program, ProgramCatalog, conflict, fields, identifier, invalid, text
from program.materials import Material, MaterialCatalog, validate_words
from program.tracks import OralTrack, TrackCatalog


def _parse_tracks(program, raw_tracks):
    if not isinstance(raw_tracks, list) or not raw_tracks:
        raise invalid('tracks must be a nonempty array')
    tracks = {}
    material_ids = set()
    for item in raw_tracks:
        fields(item, ('track', 'materials'))
        track = identifier(item['track'], 'track')
        if track in tracks:
            raise conflict('duplicate_track', 'Track occurs more than once in this request')
        if not isinstance(item['materials'], list) or not item['materials']:
            raise invalid('materials must be a nonempty array')
        materials = []
        for raw in item['materials']:
            fields(raw, ('material', 'words'))
            material = identifier(raw['material'], 'material')
            if material in material_ids:
                raise conflict('duplicate_material', 'Material occurs more than once in this request')
            material_ids.add(material)
            materials.append(Material(program, track, material, validate_words(raw['words'])))
        tracks[track] = materials
    return tracks


def intake_program(db, request):
    fields(request, ('program', 'title', 'tracks'))
    program = Program(identifier(request['program'], 'program'), text(request['title'], 'title'))
    tracks = _parse_tracks(program.id, request['tracks'])
    ProgramCatalog(db).add(program)
    track_catalog = TrackCatalog(db)
    material_catalog = MaterialCatalog(db)
    result = []
    for track, materials in tracks.items():
        track_catalog.add(OralTrack(program.id, track))
        for material in materials:
            material_catalog.add(material)
        result.append({'track': track, 'materials': [
            {'material': material.id, 'words': list(material.words)} for material in materials
        ]})
    return {'program': program.id, 'title': program.title, 'tracks': result}

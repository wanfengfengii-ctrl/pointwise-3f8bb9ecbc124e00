import json
from dataclasses import dataclass

from program.catalog import conflict, integer, invalid, missing, text


def validate_words(value):
    if not isinstance(value, list) or not value:
        raise invalid('words must be a nonempty array')
    return tuple(text(word, 'word') for word in value)


@dataclass(frozen=True)
class Material:
    program: str
    track: str
    id: str
    words: tuple[str, ...]

    def selection(self, start, end):
        start = integer(start, 'from_word')
        end = integer(end, 'to_word')
        if not start < end <= len(self.words):
            raise invalid('Material selection must be a nonempty in-range interval',
                          'invalid_material_range')
        return enumerate(self.words[start:end], start=start)


class MaterialCatalog:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS materials (
            program TEXT NOT NULL,
            track TEXT NOT NULL,
            id TEXT NOT NULL,
            words TEXT NOT NULL,
            PRIMARY KEY(program, id),
            FOREIGN KEY(program, track) REFERENCES oral_tracks(program, id)
        )''')

    def add(self, material):
        cursor = self.db.execute('''INSERT INTO materials(program, track, id, words)
            VALUES (?, ?, ?, ?) ON CONFLICT(program, id) DO NOTHING''',
            (material.program, material.track, material.id, json.dumps(material.words)))
        if cursor.rowcount == 0:
            raise conflict('duplicate_material', 'Material is already registered in this program')

    def get(self, program, material):
        row = self.db.execute('''SELECT program, track, id, words FROM materials
            WHERE program = ? AND id = ?''', (program, material)).fetchone()
        if row is None:
            raise missing('material', material)
        return Material(row[0], row[1], row[2], tuple(json.loads(row[3])))

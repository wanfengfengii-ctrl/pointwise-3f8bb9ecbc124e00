from dataclasses import dataclass, replace

from program.catalog import integer, invalid


@dataclass(frozen=True)
class Occurrence:
    id: int
    program: str
    track: str
    action: str


@dataclass(frozen=True)
class SourceWord:
    word: str
    occurrence: int
    ordinal: int
    material: str
    material_word: int

    @property
    def key(self):
        return self.occurrence, self.ordinal

    def result(self):
        return {'occurrence': self.occurrence, 'ordinal': self.ordinal,
                'material': self.material, 'material_word': self.material_word}


@dataclass(frozen=True)
class SourceSpan:
    tokens: tuple[SourceWord, ...]

    @property
    def words(self):
        return [token.word for token in self.tokens]

    def snapshot(self):
        return [{'word': token.word, **token.result()} for token in self.tokens]

    @classmethod
    def load(cls, items):
        return cls(tuple(SourceWord(**item) for item in items))

    @classmethod
    def from_material(cls, occurrence, material, selection):
        return cls(tuple(SourceWord(word, occurrence.id, ordinal, material, material_word)
                         for ordinal, (material_word, word) in enumerate(selection)))


def initialize_occurrences(db):
    db.execute('''CREATE TABLE IF NOT EXISTS occurrences (
        id INTEGER PRIMARY KEY,
        program TEXT NOT NULL,
        track TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('adopt','insert','copy','replace')),
        FOREIGN KEY(program, track) REFERENCES oral_tracks(program, id)
    )''')


def new_occurrence(db, program, track, action):
    cursor = db.execute('INSERT INTO occurrences(program, track, action) VALUES (?, ?, ?)',
                        (program, track, action))
    return Occurrence(cursor.lastrowid, program, track, action)


def split_source_span(span, at):
    cut = integer(at, 'at', 1)
    if cut >= len(span.tokens):
        raise invalid('Split must leave words in both cues', 'invalid_word_range')
    return SourceSpan(span.tokens[:cut]), SourceSpan(span.tokens[cut:])


def copy_source_span(span, occurrence):
    return SourceSpan(tuple(replace(token, occurrence=occurrence.id, ordinal=ordinal)
                            for ordinal, token in enumerate(span.tokens)))

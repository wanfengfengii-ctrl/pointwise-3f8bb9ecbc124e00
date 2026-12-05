import json
from dataclasses import dataclass

from program.catalog import ProgramCatalog, missing
from revision.cue_edits import Cue


FrozenCue = Cue


@dataclass(frozen=True)
class Edition:
    id: int
    program: str
    parent_edition: int | None
    draft: str
    edit_count: int
    cues: tuple[FrozenCue, ...]

    def result(self):
        return {'edition': self.id, 'program': self.program, 'parent_edition': self.parent_edition,
                'draft': self.draft, 'edit_count': self.edit_count}


class EditionRepository:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS editions (
            id INTEGER PRIMARY KEY,
            program TEXT NOT NULL REFERENCES programs(id),
            parent_edition INTEGER REFERENCES editions(id),
            draft TEXT NOT NULL REFERENCES drafts(id),
            edit_count INTEGER NOT NULL CHECK(edit_count >= 0),
            cues TEXT NOT NULL
        )''')
        db.execute('''CREATE TABLE IF NOT EXISTS current_editions (
            program TEXT PRIMARY KEY REFERENCES programs(id),
            edition INTEGER NOT NULL REFERENCES editions(id)
        )''')
        db.execute('CREATE INDEX IF NOT EXISTS edition_program ON editions(program, id)')

    def freeze(self, program, parent_edition, draft, edit_count, ordered):
        packed = json.dumps([cue.snapshot() for cue in ordered])
        cursor = self.db.execute('''INSERT INTO editions(program, parent_edition, draft, edit_count, cues)
            VALUES (?, ?, ?, ?, ?)''', (program, parent_edition, draft, edit_count, packed))
        edition = Edition(cursor.lastrowid, program, parent_edition, draft, edit_count, ordered)
        self.db.execute('''INSERT INTO current_editions(program, edition) VALUES (?, ?)
            ON CONFLICT(program) DO UPDATE SET edition = excluded.edition''',
            (program, edition.id))
        return edition

    def get(self, edition_id):
        row = self.db.execute('''SELECT id, program, parent_edition, draft, edit_count, cues
            FROM editions WHERE id = ?''', (edition_id,)).fetchone()
        if row is None:
            raise missing('edition', edition_id)
        cues = tuple(FrozenCue.load(cue) for cue in json.loads(row[5]))
        return Edition(*row[:5], cues)

    def status(self, program):
        ProgramCatalog(self.db).get(program)
        current = self.db.execute('SELECT edition FROM current_editions WHERE program = ?',
                                  (program,)).fetchone()
        rows = self.db.execute('SELECT id FROM editions WHERE program = ? ORDER BY id', (program,))
        return {'program': program, 'current_edition': None if current is None else current[0],
                'editions': [row[0] for row in rows]}

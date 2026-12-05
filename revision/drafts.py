import json
from dataclasses import dataclass, replace

from program.catalog import ProgramCatalog, conflict, fields, identifier, invalid, missing, row_id
from release.editions import EditionRepository
from release.play_order import ordered_cues
from revision.cue_edits import Cue, apply_cue_edit
from revision.edit_history import EditHistory


@dataclass(frozen=True)
class Draft:
    id: str
    program: str
    parent_edition: int | None
    edit_count: int
    cues: tuple[Cue, ...]

    def identity(self):
        return {'draft': self.id, 'program': self.program, 'parent_edition': self.parent_edition,
                'edit_count': self.edit_count}

    def result(self):
        return {**self.identity(), 'cues': [cue.result() for cue in ordered_cues(self.cues)]}


class DraftRepository:
    def __init__(self, db):
        self.db = db
        self.history = EditHistory(db)

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS drafts (
            id TEXT PRIMARY KEY,
            program TEXT NOT NULL REFERENCES programs(id),
            parent_edition INTEGER REFERENCES editions(id),
            cues TEXT NOT NULL
        )''')

    def get(self, draft_id):
        row = self.db.execute('SELECT id, program, parent_edition, cues FROM drafts WHERE id = ?',
                              (draft_id,)).fetchone()
        if row is None:
            raise missing('draft', draft_id)
        cues = tuple(Cue.load(record) for record in json.loads(row[3]))
        return Draft(row[0], row[1], row[2], self.history.latest_sequence(draft_id), cues)

    def add(self, draft):
        cursor = self.db.execute('''INSERT INTO drafts(id, program, parent_edition, cues)
            VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING''',
            (draft.id, draft.program, draft.parent_edition,
             json.dumps([cue.snapshot() for cue in draft.cues])))
        if cursor.rowcount == 0:
            raise conflict('duplicate_draft', 'Draft is already registered')

    def accept_edit(self, draft, request, cues):
        event = self.history.append(draft.id, draft.parent_edition, draft.edit_count, request)
        self.db.execute('UPDATE drafts SET cues = ? WHERE id = ?',
                        (json.dumps([cue.snapshot() for cue in cues]), draft.id))
        return replace(draft, edit_count=event.sequence, cues=cues)


def create_draft(db, request):
    fields(request, ('program', 'draft'), ('parent_edition',))
    program = ProgramCatalog(db).get(identifier(request['program'], 'program'))
    draft_id = identifier(request['draft'], 'draft')
    parent_id = None
    cues = ()
    if 'parent_edition' in request:
        parent_id = row_id(request['parent_edition'], 'parent_edition')
        parent = EditionRepository(db).get(parent_id)
        if parent.program != program.id:
            raise invalid('Parent edition belongs to a different program', 'cross_program')
        cues = parent.cues
    draft = Draft(draft_id, program.id, parent_id, 0, cues)
    DraftRepository(db).add(draft)
    return draft.result()


def edit_draft(db, draft_id, action):
    repository = DraftRepository(db)
    draft = repository.get(identifier(draft_id, 'draft'))
    cues = apply_cue_edit(db, draft.program, draft.cues, action)
    return repository.accept_edit(draft, action, cues).result()

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class EditEvent:
    draft: str
    sequence: int
    parent_edition: int | None
    action: str
    request: dict


class EditHistory:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS draft_events (
            draft TEXT NOT NULL REFERENCES drafts(id),
            sequence INTEGER NOT NULL CHECK(sequence > 0),
            action TEXT NOT NULL,
            request TEXT NOT NULL,
            PRIMARY KEY(draft, sequence)
        )''')

    def latest_sequence(self, draft):
        row = self.db.execute('SELECT MAX(sequence) FROM draft_events WHERE draft = ?',
                              (draft,)).fetchone()
        return row[0] or 0

    def append(self, draft, parent_edition, preceding_sequence, request):
        event = EditEvent(draft, preceding_sequence + 1, parent_edition,
                          request['action'], dict(request))
        self.db.execute('''INSERT INTO draft_events(draft, sequence, action, request)
            VALUES (?, ?, ?, ?)''',
            (event.draft, event.sequence, event.action, json.dumps(event.request)))
        return event

    def through(self, draft, sequence):
        rows = self.db.execute('''SELECT d.id, e.sequence, d.parent_edition, e.action, e.request
            FROM draft_events AS e JOIN drafts AS d ON d.id = e.draft
            WHERE d.id = ? AND e.sequence <= ? ORDER BY e.sequence''', (draft, sequence))
        return tuple(EditEvent(*row[:4], json.loads(row[4])) for row in rows)

import json

from bookmark.excerpts import SavedExcerpt
from program.catalog import missing
from revision.occurrences import SourceSpan


class SavedExcerptStore:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS saved_excerpts (
            id INTEGER PRIMARY KEY,
            edition INTEGER NOT NULL REFERENCES editions(id),
            program TEXT NOT NULL REFERENCES programs(id),
            track TEXT NOT NULL,
            start_cue TEXT NOT NULL,
            start_word INTEGER NOT NULL CHECK(start_word >= 0),
            end_cue TEXT NOT NULL,
            end_word INTEGER NOT NULL CHECK(end_word >= 0),
            tokens TEXT NOT NULL,
            FOREIGN KEY(program, track) REFERENCES oral_tracks(program, id)
        )''')

    def add(self, excerpt):
        cursor = self.db.execute('''INSERT INTO saved_excerpts(
            edition, program, track, start_cue, start_word, end_cue, end_word, tokens
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            (excerpt.edition, excerpt.program, excerpt.track, *excerpt.start, *excerpt.end,
             json.dumps(excerpt.span.snapshot())))
        return cursor.lastrowid

    def get(self, bookmark):
        row = self.db.execute('''SELECT edition, program, track, start_cue, start_word,
            end_cue, end_word, tokens FROM saved_excerpts WHERE id = ?''', (bookmark,)).fetchone()
        if row is None:
            raise missing('bookmark', bookmark)
        return SavedExcerpt(row[0], row[1], row[2], tuple(row[3:5]), tuple(row[5:7]),
                            SourceSpan.load(json.loads(row[7])))

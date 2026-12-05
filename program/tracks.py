from dataclasses import dataclass

from program.catalog import conflict, missing


@dataclass(frozen=True)
class OralTrack:
    program: str
    id: str


class TrackCatalog:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS oral_tracks (
            program TEXT NOT NULL REFERENCES programs(id),
            id TEXT NOT NULL,
            PRIMARY KEY(program, id)
        )''')

    def add(self, track):
        cursor = self.db.execute('''INSERT INTO oral_tracks(program, id) VALUES (?, ?)
            ON CONFLICT(program, id) DO NOTHING''', (track.program, track.id))
        if cursor.rowcount == 0:
            raise conflict('duplicate_track', 'Track is already registered in this program')

    def get(self, program, track):
        row = self.db.execute('SELECT program, id FROM oral_tracks WHERE program = ? AND id = ?',
                              (program, track)).fetchone()
        if row is None:
            raise missing('track', track)
        return OralTrack(*row)

from dataclasses import dataclass

from program.catalog import conflict, identifier, missing, row_id
from release.editions import EditionRepository


@dataclass(frozen=True)
class Screening:
    id: str
    edition: int


class ScreeningRepository:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS screenings (
            id TEXT PRIMARY KEY,
            edition INTEGER NOT NULL REFERENCES editions(id),
            UNIQUE(id, edition)
        )''')

    def find(self, screening):
        row = self.db.execute('SELECT id, edition FROM screenings WHERE id = ?',
                              (screening,)).fetchone()
        return None if row is None else Screening(*row)

    def get(self, screening):
        existing = self.find(screening)
        if existing is None:
            raise missing('screening', screening)
        return existing

    def add(self, screening):
        self.db.execute('INSERT INTO screenings(id, edition) VALUES (?, ?)',
                        (screening.id, screening.edition))


def open_screening(db, screening_id, edition_id):
    screening = identifier(screening_id, 'screening')
    edition_id = row_id(edition_id, 'edition')
    EditionRepository(db).get(edition_id)
    repository = ScreeningRepository(db)
    existing = repository.find(screening)
    if existing is not None:
        if existing.edition != edition_id:
            raise conflict('screening_already_bound', 'Screening already has another edition')
        return existing
    bound = Screening(screening, edition_id)
    repository.add(bound)
    return bound

from dataclasses import dataclass

from playback.positions import locate_cue, locate_position
from playback.screenings import ScreeningRepository, open_screening
from playback.source_detail import describe_source
from program.catalog import fields, identifier, invalid, missing, row_id
from release.editions import EditionRepository


@dataclass(frozen=True)
class ReadList:
    id: int
    screening: str
    edition: int
    cue_count: int

    def result(self):
        return {'read_list': self.id, 'screening': self.screening, 'edition': self.edition,
                'range': {'first_cue': 0, 'end_cue': self.cue_count}}


class ReadListRepository:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS read_lists (
            id INTEGER PRIMARY KEY,
            screening TEXT NOT NULL UNIQUE,
            edition INTEGER NOT NULL REFERENCES editions(id),
            cue_count INTEGER NOT NULL CHECK(cue_count > 0),
            FOREIGN KEY(screening, edition) REFERENCES screenings(id, edition)
        )''')

    def get(self, read_id):
        row = self.db.execute('''SELECT id, screening, edition, cue_count FROM read_lists
            WHERE id = ?''', (read_id,)).fetchone()
        if row is None:
            raise missing('read_list', read_id)
        return ReadList(*row)

    def issue(self, screening, edition):
        row = self.db.execute('''SELECT id, screening, edition, cue_count FROM read_lists
            WHERE screening = ?''', (screening.id,)).fetchone()
        if row is not None:
            return ReadList(*row)
        count = len(edition.cues)
        cursor = self.db.execute('''INSERT INTO read_lists(screening, edition, cue_count)
            VALUES (?, ?, ?)''', (screening.id, edition.id, count))
        return ReadList(cursor.lastrowid, screening.id, edition.id, count)


def issue_read_list(db, request):
    fields(request, ('screening',), ('edition',))
    screening_id = identifier(request['screening'], 'screening')
    # 延迟导入以避开 release 与 playback 包之间的循环依赖。
    from release.cued import enforce_next_screening

    cued_edition = enforce_next_screening(db, screening_id, request.get('edition'))
    if cued_edition is None:
        if 'edition' in request:
            screening = open_screening(db, screening_id, request['edition'])
        else:
            screening = ScreeningRepository(db).get(screening_id)
    else:
        screening = ScreeningRepository(db).get(screening_id)
    edition = EditionRepository(db).get(screening.edition)
    return ReadListRepository(db).issue(screening, edition).result()


def read_program(db, request):
    fields(request, (), ('program', 'edition', 'read_list', 'cue', 'word'))
    selectors = request.keys() & {'program', 'edition', 'read_list'}
    if len(selectors) != 1:
        raise invalid('Select exactly one program, edition or read_list')
    if 'word' in request and 'cue' not in request:
        raise invalid('A word lookup requires a cue')

    editions = EditionRepository(db)
    if 'program' in request:
        if 'cue' in request:
            raise invalid('A program status lookup has no playback position')
        program = identifier(request['program'], 'program')
        # 凭现场发行结果未明且无法确定当前版时，让到 202。
        from release.cued import require_program_unsettled
        require_program_unsettled(db, program)
        return editions.status(program)

    read_list = None
    if 'read_list' in request:
        read_list = ReadListRepository(db).get(row_id(request['read_list'], 'read_list'))
        edition = editions.get(read_list.edition)
        cues = edition.cues[:read_list.cue_count]
    else:
        edition = editions.get(row_id(request['edition'], 'edition'))
        cues = edition.cues
    result = edition.result()
    if read_list is not None:
        result.update(read_list.result())
    if 'cue' in request:
        cue = locate_cue(cues, request['cue'])
        position = locate_position(cue, request['word']) if 'word' in request else None
        result['cue'] = describe_source(cue, position)
    else:
        result['cues'] = [describe_source(cue) for cue in cues]
    return result

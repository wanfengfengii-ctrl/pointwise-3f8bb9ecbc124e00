import re
from dataclasses import dataclass


IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
MAX_ROW_ID = (1 << 63) - 1


class ArchiveError(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details

    def result(self):
        result = {'error': self.code, 'message': str(self)}
        if self.details:
            result['details'] = self.details
        return result


def invalid(message, code='invalid_input'):
    return ArchiveError(400, code, message)


def missing(entity, value):
    return ArchiveError(404, f'{entity}_not_found', f'Unknown {entity}', value=value)


def conflict(code, message):
    return ArchiveError(409, code, message)


def fields(value, required, optional=()):
    if not isinstance(value, dict):
        raise invalid('Expected an object')
    absent = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if absent or extra:
        raise ArchiveError(400, 'invalid_input', 'Unexpected or missing fields',
                           missing=sorted(absent), extra=sorted(extra))


def identifier(value, name):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise invalid(f'{name} must be a valid identifier')
    return value


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise invalid(f'{name} must be nonempty text')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        raise invalid(f'{name} must contain valid Unicode') from error
    return value


def integer(value, name, minimum=0, maximum=None):
    if type(value) is not int or value < minimum:
        raise invalid(f'{name} must be an integer at least {minimum}')
    if maximum is not None and value > maximum:
        raise invalid(f'{name} must be at most {maximum}')
    return value


def row_id(value, name):
    return integer(value, name, 1, MAX_ROW_ID)


@dataclass(frozen=True)
class Program:
    id: str
    title: str


class ProgramCatalog:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS programs (
            id TEXT PRIMARY KEY, title TEXT NOT NULL
        )''')

    def get(self, program_id):
        row = self.db.execute('SELECT id, title FROM programs WHERE id = ?',
                              (program_id,)).fetchone()
        if row is None:
            raise missing('program', program_id)
        return Program(*row)

    def add(self, program):
        cursor = self.db.execute('''INSERT INTO programs(id, title) VALUES (?, ?)
            ON CONFLICT(id) DO NOTHING''', (program.id, program.title))
        if cursor.rowcount == 0:
            raise conflict('duplicate_program', 'Program is already registered')

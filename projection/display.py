import argparse
import json
import logging
import re
import sqlite3
from contextlib import closing
from http.client import HTTPException
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

from playback import http_api
from program.catalog import ArchiveError, conflict, fields, identifier, invalid, missing, row_id


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS mounts (
        screening TEXT PRIMARY KEY,
        edition INTEGER NOT NULL,
        read_list INTEGER NOT NULL UNIQUE,
        cues TEXT NOT NULL
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS displays (
        display_id INTEGER PRIMARY KEY,
        screening TEXT NOT NULL REFERENCES mounts(screening),
        turn_id TEXT NOT NULL,
        cue TEXT NOT NULL,
        UNIQUE(screening, turn_id)
    )''')


def mount(db, read):
    screening = read['screening']
    result = {key: read[key] for key in ('screening', 'edition', 'read_list')}
    mounted = db.execute('SELECT edition, read_list FROM mounts WHERE screening = ?',
                         (screening,)).fetchone()
    if mounted is not None:
        if mounted != (read['edition'], read['read_list']):
            raise conflict('mount_conflict', 'Screening already has another read list')
        return result
    cues = [cue['cue'] for cue in read['cues']]
    db.execute('INSERT INTO mounts(screening, edition, read_list, cues) VALUES (?, ?, ?, ?)',
               (screening, read['edition'], read['read_list'], json.dumps(cues)))
    return result


DISPLAY_COLUMNS = '''SELECT d.display_id, d.screening, d.turn_id, d.cue, m.edition, m.read_list
    FROM displays AS d JOIN mounts AS m ON m.screening = d.screening'''


def receipt(row):
    return dict(zip(('display_id', 'screening', 'turn_id', 'cue', 'edition', 'read_list'), row))


def show(db, body):
    fields(body, ('screening', 'turn_id', 'cue'))
    screening = identifier(body['screening'], 'screening')
    turn_id = identifier(body['turn_id'], 'turn_id')
    cue = identifier(body['cue'], 'cue')
    previous = db.execute(DISPLAY_COLUMNS + ' WHERE d.screening = ? AND d.turn_id = ?',
                          (screening, turn_id)).fetchone()
    if previous is not None:
        result = receipt(previous)
        if result['cue'] != cue:
            raise conflict('turn_conflict', 'Turn already displayed another cue')
        return result
    mounted = db.execute('SELECT edition, read_list, cues FROM mounts WHERE screening = ?',
                         (screening,)).fetchone()
    if mounted is None:
        raise missing('mount', screening)
    edition, read_list, cues = mounted
    if cue not in json.loads(cues):
        raise missing('cue', cue)
    added = db.execute('INSERT INTO displays(screening, turn_id, cue) VALUES (?, ?, ?)',
                       (screening, turn_id, cue))
    return receipt((added.lastrowid, screening, turn_id, cue, edition, read_list))


def observe(db, query):
    if set(query) == {'screening'}:
        key = identifier(query['screening'], 'screening')
        row = db.execute(DISPLAY_COLUMNS +
                         ' WHERE d.screening = ? ORDER BY d.display_id DESC LIMIT 1',
                         (key,)).fetchone()
    elif set(query) == {'display_id'}:
        value = query['display_id']
        if not re.fullmatch(r'[0-9]{1,19}', value):
            raise invalid('display_id must be a decimal integer')
        key = row_id(int(value), 'display_id')
        row = db.execute(DISPLAY_COLUMNS + ' WHERE d.display_id = ?', (key,)).fetchone()
    else:
        raise invalid('Select one screening or display_id')
    if row is None:
        raise missing('display', key)
    return receipt(row)


def fetch_read(archive_base, body):
    fields(body, ('read_list',))
    read_list = row_id(body['read_list'], 'read_list')
    try:
        with urlopen(f'{archive_base}/v1/read?read_list={read_list}', timeout=4) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 404:
                raise missing('read_list', read_list) from error
    except (OSError, HTTPException, ValueError) as error:
        raise ArchiveError(503, 'archive_unavailable', 'Cannot load the fixed read list') from error
    raise ArchiveError(503, 'archive_unavailable', 'Cannot load the fixed read list')


class ProjectorHandler(http_api.ArchiveHandler):
    def _handle(self, write):
        try:
            url = urlsplit(self.path)
            valid_routes = ('/v1/display', '/v1/display-mount') if write else ('/v1/display',)
            if url.path not in valid_routes:
                raise missing('route', url.path)
            if write:
                if url.query:
                    raise invalid('POST fields belong in the JSON body')
                body = self._json_body()
                if url.path == '/v1/display-mount':
                    body = fetch_read(self.server.archive_base, body)
                    operation = mount
                else:
                    operation = show
            else:
                body = http_api._query(url.query)
                operation = observe
            with closing(http_api._connect(self.server.database)) as db, db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                result = operation(db, body)
            status = 200
        except ArchiveError as error:
            status, result = error.status, error.result()
        except sqlite3.OperationalError as error:
            if getattr(error, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                status, result = 503, {'error': 'projector_busy', 'message': 'Projector is busy'}
            else:
                logging.exception('Projector database request failed')
                status, result = 500, {'error': 'internal_error', 'message': 'Projector request failed'}
        self._respond(status, result)


def make_projector(database, archive_base, port=0):
    with closing(http_api._connect(database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        initialize(db)
    server = ThreadingHTTPServer(('127.0.0.1', port), ProjectorHandler)
    server.database = database
    server.archive_base = archive_base
    return server


def main():
    parser = argparse.ArgumentParser(description='Read-list projector')
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--archive', required=True)
    parser.add_argument('--port', type=int, default=8081)
    args = parser.parse_args()
    with make_projector(args.db, args.archive.rstrip('/'), args.port) as server:
        print(f'Projector listening at http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

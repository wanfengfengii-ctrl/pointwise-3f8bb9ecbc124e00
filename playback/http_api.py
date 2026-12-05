import argparse
import json
import logging
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request, urlopen

from bookmark.capture import capture_excerpt
from bookmark.history import get_original
from bookmark.resume import resume_excerpt
from bookmark.saved_store import SavedExcerptStore
from playback.read_lists import ReadListRepository, issue_read_list, read_program
from playback.screenings import ScreeningRepository
from program.catalog import ArchiveError, ProgramCatalog, fields, invalid, missing
from program.intake import intake_program
from program.materials import MaterialCatalog
from program.tracks import TrackCatalog
from release.editions import EditionRepository
from release.cued import CuedReleaseRepository, get_cued_release, submit_cued_release
from release.preview import preview_draft
from release.publish import publish_draft
from revision.drafts import DraftRepository, create_draft, edit_draft
from revision.edit_history import EditHistory
from revision.occurrences import initialize_occurrences


MAX_BODY = 1 << 20


def _connect(database):
    db = sqlite3.connect(database, isolation_level=None, timeout=5)
    try:
        db.execute('PRAGMA foreign_keys = ON')
    except sqlite3.Error:
        db.close()
        raise
    return db


def _initialize(database):
    with closing(_connect(database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        ProgramCatalog.initialize(db)
        TrackCatalog.initialize(db)
        MaterialCatalog.initialize(db)
        initialize_occurrences(db)
        DraftRepository.initialize(db)
        EditHistory.initialize(db)
        EditionRepository.initialize(db)
        CuedReleaseRepository.initialize(db)
        ScreeningRepository.initialize(db)
        ReadListRepository.initialize(db)
        SavedExcerptStore.initialize(db)


def _draft_request(db, body):
    if body.get('action') == 'create':
        return create_draft(db, {key: value for key, value in body.items() if key != 'action'})
    edit = dict(body)
    draft = edit.pop('draft', None)
    return edit_draft(db, draft, edit)


def _preview_request(db, query):
    fields(query, ('draft',))
    return preview_draft(db, query['draft'])


def _original_request(db, query):
    fields(query, ('bookmark',))
    return get_original(db, query['bookmark'])


POST_ROUTES = {
    '/v1/programs': (201, intake_program),
    '/v1/drafts': (200, _draft_request),
    '/v1/publish': (201, publish_draft),
    '/v1/screenings': (200, issue_read_list),
    '/v1/capture': (201, capture_excerpt),
    '/v1/resume': (200, resume_excerpt),
    '/v1/cued-release': (201, submit_cued_release),
}
GET_ROUTES = {
    '/v1/preview': _preview_request,
    '/v1/read': read_program,
    '/v1/original': _original_request,
    '/v1/cued-release': get_cued_release,
}


def _query(raw):
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          errors='strict', max_num_fields=8)
    except ValueError as error:
        raise invalid('Malformed query string') from error
    data = {}
    for name, value in pairs:
        if name in data:
            raise invalid('Query parameters may appear only once')
        if name in ('edition', 'read_list', 'bookmark', 'word'):
            if not re.fullmatch(r'-?[0-9]{1,19}', value):
                raise invalid(f'{name} must be a decimal integer')
            value = int(value)
        data[name] = value
    return data


def _json_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise invalid('JSON fields may appear only once')
        result[name] = value
    return result


def _invalid_constant(value):
    raise invalid(f'Invalid JSON number {value}')


def projector_base(server):
    """投影台地址：优先服务绑定值，其次 CUED_PROJECTOR_URL 环境变量。"""
    bound = getattr(server, 'projector_url', None)
    return bound or os.environ.get('CUED_PROJECTOR_URL') or None


class ArchiveHandler(BaseHTTPRequestHandler):
    def projector_base(self):
        return projector_base(self.server)

    def do_GET(self):
        self._handle(write=False)

    def do_POST(self):
        self._handle(write=True)

    def _json_body(self):
        raw_length = self.headers.get('Content-Length', '')
        if not re.fullmatch(r'[0-9]{1,10}', raw_length):
            raise invalid('Content-Length required for a JSON request')
        length = int(raw_length)
        if length > MAX_BODY:
            raise ArchiveError(413, 'request_too_large', 'Request body exceeds one MiB')
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8'),
                              object_pairs_hook=_json_object, parse_constant=_invalid_constant)
        except (ValueError, RecursionError) as error:
            raise invalid('Malformed JSON request') from error
        if not isinstance(body, dict):
            raise invalid('Expected a JSON object')
        return body

    def _handle(self, write):
        try:
            try:
                url = urlsplit(self.path)
            except ValueError as error:
                raise invalid('Malformed request URL') from error
            if write:
                if url.path not in POST_ROUTES:
                    raise missing('route', url.path)
                if url.query:
                    raise invalid('POST fields belong in the JSON body')
                status, handler = POST_ROUTES[url.path]
                args = self._json_body()
            else:
                if url.path not in GET_ROUTES:
                    raise missing('route', url.path)
                status, handler = 200, GET_ROUTES[url.path]
                args = _query(url.query)

            with closing(_connect(self.server.database)) as db, db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                if handler is submit_cued_release:
                    status, result = handler(db, args, self.projector_base())
                else:
                    result = handler(db, args)
        except ArchiveError as error:
            status, result = error.status, error.result()
        except sqlite3.OperationalError as error:
            if getattr(error, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                status, result = 503, {'error': 'database_busy', 'message': 'Archive is busy'}
            else:
                logging.exception('Archive database request failed')
                status, result = 500, {'error': 'internal_error', 'message': 'Archive request failed'}
        except Exception:
            logging.exception('Archive request failed')
            status, result = 500, {'error': 'internal_error', 'message': 'Archive request failed'}
        self._respond(status, result)

    def _respond(self, status, result):
        payload = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, message, *args):
        logging.info('%s %s', self.address_string(), message % args)


class ArchiveServer(ThreadingHTTPServer):
    def __init__(self, address, database, projector_url=None):
        self.database = database
        self.projector_url = projector_url
        super().__init__(address, ArchiveHandler)


def make_server(database, host='127.0.0.1', port=0, projector_url=None):
    if str(database) in ('', ':memory:'):
        raise ValueError('The archive needs a database file shared by request connections')
    database = Path(database).resolve()
    _initialize(database)
    return ArchiveServer((host, port), database, projector_url)


@contextmanager
def running_server(database, projector_url=None):
    with make_server(database, projector_url=projector_url) as server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        worker.start()
        try:
            host, port = server.server_address
            yield f'http://{host}:{port}'
        finally:
            server.shutdown()
            worker.join()


def _sample_value(value, bindings):
    if isinstance(value, str) and value.startswith('$'):
        return bindings[value[1:]]
    if isinstance(value, dict):
        return {name: _sample_value(item, bindings) for name, item in value.items()}
    if isinstance(value, list):
        return [_sample_value(item, bindings) for item in value]
    return value


def _demo(sample):
    steps = json.loads(Path(sample).read_text(encoding='utf-8'))
    bindings = {}
    with TemporaryDirectory(prefix='oral-archive-demo-') as directory:
        with running_server(Path(directory) / 'archive.sqlite') as base:
            for step in steps:
                url = base + step['path'].format_map(bindings)
                data = None
                if 'body' in step:
                    data = json.dumps(_sample_value(step['body'], bindings)).encode('utf-8')
                request = Request(url, data=data, method=step['method'],
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=5) as response:
                    actual = json.load(response)
                expected = _sample_value(step.get('expect', {}), bindings)
                observed = {name: actual.get(name) for name in expected}
                if observed != expected:
                    raise RuntimeError(f"{step['path']}: expected {expected!r}, got {observed!r}")
                for name, field in step.get('save', {}).items():
                    bindings[name] = actual[field]
                if 'show' in step:
                    print(json.dumps({'step': step['show'], 'result': actual}, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Oral description screening archive')
    commands = parser.add_subparsers(dest='command', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--db', required=True, type=Path)
    serve.add_argument('--port', type=int, default=8080)
    demo = commands.add_parser('demo')
    demo.add_argument('sample', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'demo':
        _demo(args.sample)
    else:
        with make_server(args.db, port=args.port) as server:
            host, port = server.server_address
            print(f'Oral archive listening at http://{host}:{port}', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

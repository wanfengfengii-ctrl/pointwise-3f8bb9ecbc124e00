import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playback import http_api
from program.catalog import fields
from projection.display import make_projector
from tests.support import scenario


def base_url(server):
    return f'http://127.0.0.1:{server.server_port}'


@contextmanager
def serving(server):
    with server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        worker.start()
        try:
            yield base_url(server)
        finally:
            server.shutdown()
            worker.join()


class ReplyGate:
    def __init__(self, method, path, discard):
        self.method = method
        self.path = path
        self.discard = discard
        self.arrived = Event()
        self.resume = Event()

    def wait_until_forwarded(self):
        if not self.arrived.wait(6):
            raise RuntimeError(f'No upstream reply for {self.method} {self.path}')


class RelayHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._forward()

    def do_POST(self):
        self._forward()

    def _forward(self):
        length = int(self.headers.get('Content-Length', '0'))
        body = self.rfile.read(length) if length else None
        headers = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
        with closing(HTTPConnection('127.0.0.1', self.server.upstream_port, timeout=5)) as upstream:
            upstream.request(self.command, self.path, body, headers)
            reply = upstream.getresponse()
            status = reply.status
            content_type = reply.getheader('Content-Type', 'application/json')
            message = reply.read()
        gate = self.server.take_gate(self.command, self.path)
        if gate is not None:
            gate.arrived.set()
            if not gate.resume.wait(8) or gate.discard:
                self.close_connection = True
                return
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(message)))
        self.end_headers()
        self.wfile.write(message)

    def log_message(self, format, *args):
        pass


class ReplyRelay(ThreadingHTTPServer):
    def __init__(self, upstream_port):
        self.upstream_port = upstream_port
        self.lock = Lock()
        self.gate = None
        super().__init__(('127.0.0.1', 0), RelayHandler)

    @contextmanager
    def hold_next(self, method, path, *, discard=False):
        gate = ReplyGate(method, path, discard)
        with self.lock:
            if self.gate is not None:
                raise RuntimeError('A reply gate is already armed')
            self.gate = gate
        try:
            yield gate
        finally:
            with self.lock:
                if self.gate is gate:
                    self.gate = None
            gate.resume.set()

    def take_gate(self, method, path):
        with self.lock:
            gate = self.gate
            if gate is not None and (gate.method, gate.path) == (method, path):
                self.gate = None
                return gate
        return None


def call(base, path, status, body=None):
    data = None if body is None else json.dumps(body).encode('utf-8')
    request = Request(base + path, data=data, headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(request, timeout=12)
    except HTTPError as error:
        response = error
    with response:
        result = json.load(response)
        same(path, response.status, status)
        return result


def same(step, actual, expected):
    if actual != expected:
        raise RuntimeError(f'{step}: expected {expected!r}, observed {actual!r}')


def seed_case(archive):
    materials = [{'material': 'seat', 'words': ['请坐']},
                 {'material': 'start', 'words': ['开场']}]
    call(archive, '/v1/programs', 201, {'program': 'P', 'title': '石桥资料馆周末场',
                                     'tracks': [{'track': 'oral', 'materials': materials}]})
    call(archive, '/v1/drafts', 200, {'action': 'create', 'program': 'P', 'draft': 'original'})
    for cue, material, start in (('A', 'seat', 0), ('B', 'start', 1000)):
        call(archive, '/v1/drafts', 200, {'action': 'adopt', 'draft': 'original', 'cue': cue,
                                         'track': 'oral', 'material': material,
                                         'start_ms': start, 'end_ms': start + 1000})
    original = call(archive, '/v1/publish', 201, {'draft': 'original'})['edition']
    front = call(archive, '/v1/screenings', 200, {'screening': 'front', 'edition': original})
    call(archive, '/v1/drafts', 200, {'action': 'create', 'program': 'P', 'draft': 'revised',
                                     'parent_edition': original})
    revised = call(archive, '/v1/drafts', 200, {'action': 'move', 'draft': 'revised', 'cue': 'B',
                                               'start_ms': 1500, 'end_ms': 2500})
    return original, front, revised


def probe(directory):
    database = directory / 'projector.sqlite'
    current_path = '/v1/display?screening=front'
    program_path = '/v1/read?program=P'
    with http_api.running_server(directory / 'archive.sqlite') as archive:
        original, front, revised = seed_case(archive)
        projector_server = make_projector(database, archive)
        relay = ReplyRelay(projector_server.server_port)
        with serving(projector_server) as projector, serving(relay) as relayed:
            mounted = call(projector, '/v1/display-mount', 200, {'read_list': front['read_list']})
            same('fixed screening on mount', mounted['screening'], 'front')
            first = call(projector, '/v1/display', 200,
                         {'screening': 'front', 'turn_id': 'a1', 'cue': 'A'})
            to_b = {'screening': 'front', 'turn_id': 'b1', 'cue': 'B'}
            to_a = {'screening': 'front', 'turn_id': 'a2', 'cue': 'A'}
            with ThreadPoolExecutor(max_workers=1) as worker:
                with relay.hold_next('GET', current_path) as gate:
                    sample = worker.submit(call, relayed, current_path, 200)
                    gate.wait_until_forwarded()
                    second = call(projector, '/v1/display', 200, to_b)
                    same('actual current display', call(projector, current_path, 200), second)
                    before = call(archive, program_path, 200)
                same('cached display observation', sample.result(), first)
                with relay.hold_next('POST', '/v1/display', discard=True) as gate:
                    response = worker.submit(call, relayed, '/v1/display', 200, to_a)
                    gate.wait_until_forwarded()
                try:
                    response.result()
                except RemoteDisconnected:
                    pass
                else:
                    raise RuntimeError('The relay returned the discarded display reply')
            third = call(projector, '/v1/display', 200, to_a)
            same('distinct actual displays', len({item['display_id'] for item in (first, second, third)}), 3)
            same('prior flip receipt', call(projector, '/v1/display', 200, to_b), second)
            same('retry did not turn back the screen', call(projector, current_path, 200), third)
        with serving(make_projector(database, archive)) as reopened:
            same('reopen current display', call(reopened, current_path, 200), third)
            old_path = f"/v1/display?display_id={first['display_id']}"
            same('reopen first display receipt', call(reopened, old_path, 200), first)
            same('ordinary front read list', call(archive, '/v1/screenings', 200,
                                                   {'screening': 'front'}), front)
            preview = call(archive, '/v1/preview?draft=revised', 200)
            same('revised draft checked', (preview['edit_count'], preview['overlaps']),
                 (revised['edit_count'], []))
            edition = call(archive, '/v1/publish', 201, {'draft': 'revised'})['edition']
            after = call(archive, program_path, 200)
            opened = call(archive, '/v1/screenings', 200, {'screening': 'next', 'edition': original})
            same('ordinary publication before request', before,
                 {'program': 'P', 'current_edition': original, 'editions': [original]})
            same('ordinary publication after request', after,
                 {'program': 'P', 'current_edition': edition, 'editions': [original, edition]})
            same('ordinary next screening binding', opened['edition'], original)
    scenario('ordinary_read_then_publish',
             {'draft': 'revised', 'checked_display': first, 'next_display': second,
              'current_before_publish': before, 'current_display_after_reopen': third},
             {'current_edition': original, 'editions': [original]},
             {'current_edition': after['current_edition'], 'editions': after['editions']},
             {'ordinary_start_after_rejection': original}, {'ordinary_read_list': opened},
             ['projection/display.py', 'release/publish.py', 'release/editions.py',
              'playback/read_lists.py', 'playback/screenings.py'],
             '按现场发行要求，A 离开后旧任次失格。实测对照调用的是普通发行及普通开场。')


def serve(directory, host, port):
    with http_api.make_server(directory / 'archive.sqlite', host=host, port=port) as archive:
        archive_base = base_url(archive)
        projector = make_projector(directory / 'projector.sqlite', archive_base)
        with serving(projector) as projector_base:
            os.environ['CUED_PROJECTOR_URL'] = projector_base

            def health(db, query):
                fields(query, ())
                return {'status': 'ready', 'projector': projector_base}

            http_api.GET_ROUTES['/health'] = health
            print(json.dumps({'archive': archive_base, 'projector': projector_base}), flush=True)
            try:
                archive.serve_forever()
            except KeyboardInterrupt:
                return


def main():
    parser = argparse.ArgumentParser(description='Paired archive and projector rehearsal')
    commands = parser.add_subparsers(dest='command', required=True)
    launch = commands.add_parser('serve')
    launch.add_argument('--host', choices=('127.0.0.1',), default='127.0.0.1')
    launch.add_argument('--port', type=int, default=8080)
    launch.add_argument('--state', type=Path)
    commands.add_parser('probe')
    args = parser.parse_args()
    with ExitStack() as resources:
        directory = getattr(args, 'state', None)
        if directory is None:
            directory = Path(resources.enter_context(TemporaryDirectory(prefix='oral-projection-')))
        if args.command == 'probe':
            probe(directory)
        else:
            serve(directory, args.host, args.port)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

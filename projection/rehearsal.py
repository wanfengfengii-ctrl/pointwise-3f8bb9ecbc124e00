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


def cue_cycle(projector, screening='front'):
    """亮 A 得任次 1，再亮 B，最后重亮 A（同条提示离开再亮算新任次）。"""
    first = call(projector, '/v1/display', 200,
                 {'screening': screening, 'turn_id': 'a1', 'cue': 'A'})
    second = call(projector, '/v1/display', 200,
                  {'screening': screening, 'turn_id': 'b1', 'cue': 'B'})
    third = call(projector, '/v1/display', 200,
                 {'screening': screening, 'turn_id': 'a2', 'cue': 'A'})
    same('three distinct display turns',
         len({item['display_id'] for item in (first, second, third)}), 3)
    return first, second, third


def _cued_program(archive, projector, program, reference):
    """为一个独立节目准备固定读单、投影装妥与一份待发行修订稿。"""
    materials = [{'material': 'seat', 'words': ['请坐']},
                 {'material': 'start', 'words': ['开场']}]
    call(archive, '/v1/programs', 201,
         {'program': program, 'title': f'节目{program}',
          'tracks': [{'track': 'oral', 'materials': materials}]})
    call(archive, '/v1/drafts', 200,
         {'action': 'create', 'program': program, 'draft': f'{program}-draft'})
    for cue, material, at in (('A', 'seat', 0), ('B', 'start', 1000)):
        call(archive, '/v1/drafts', 200,
             {'action': 'adopt', 'draft': f'{program}-draft', 'cue': cue, 'track': 'oral',
              'material': material, 'start_ms': at, 'end_ms': at + 1000})
    edition = call(archive, '/v1/publish', 201,
                   {'draft': f'{program}-draft'})['edition']
    call(archive, '/v1/screenings', 200, {'screening': reference, 'edition': edition})
    read_list = call(archive, '/v1/screenings', 200,
                     {'screening': reference})['read_list']
    call(projector, '/v1/display-mount', 200, {'read_list': read_list})
    call(archive, '/v1/drafts', 200,
         {'action': 'create', 'program': program, 'draft': f'{program}-revised',
          'parent_edition': edition})
    edit_count = call(archive, '/v1/drafts', 200,
                      {'action': 'move', 'draft': f'{program}-revised', 'cue': 'B',
                       'start_ms': 1500, 'end_ms': 2500})['edit_count']
    return edition, edit_count


def cued_probe(directory):
    """在全新库中演练凭现场提示发行的成功、拒办、202 与指定场首开。"""
    database = directory / 'projector.sqlite'
    with http_api.make_server(directory / 'archive.sqlite',
                              projector_url=None) as archive_server, \
            serving(archive_server) as archive_base:
        projector_server = make_projector(database, archive_base)
        with serving(projector_server) as projector:
            archive_server.projector_url = projector

            # 节目一：旧任次（A 已离开）须被拒，节目查版仍只列原版，指定场可照常开场。
            original, edit_count = _cued_program(archive_base, projector, 'P', 'front')
            mounted = call(archive_base, '/v1/screenings', 200,
                           {'screening': 'front'})
            first, _second, _third = cue_cycle(projector)
            body = {'request_id': 'R1', 'draft': 'P-revised', 'edit_count': edit_count,
                    'reference_screening': 'front', 'display_id': first['display_id'],
                    'next_screening': 'next'}
            rejected = call(archive_base, '/v1/cued-release', 409, body)
            same('stale turn rejected', rejected['error'], 'stale_display_turn')
            same('stale rejection lookup',
                 call(archive_base, '/v1/cued-release?request_id=R1', 409)['error'],
                 'stale_display_turn')
            before = call(archive_base, '/v1/read?program=P', 200)
            same('program unchanged after rejection', before['editions'], [original])
            ordinary = call(archive_base, '/v1/screenings', 200,
                            {'screening': 'next', 'edition': original})
            same('ordinary next open after rejection', ordinary['edition'], original)
            same('old turn receipt retained',
                 call(projector, f"/v1/display?display_id={first['display_id']}", 200), first)
            # 同节目再次申请凭现场发行仍为资格冲突。
            repeat = call(archive_base, '/v1/cued-release', 409, dict(body, request_id='R1B'))
            same('repeat program application conflicts',
                 repeat['error'], 'program_cued_release_exists')

            # 节目二：A 仍亮着、下一场尚未首开，凭当前任次办成发行。
            _p2, edit2 = _cued_program(archive_base, projector, 'P2', 'show2')
            lit = call(projector, '/v1/display', 200,
                       {'screening': 'show2', 'turn_id': 's1', 'cue': 'A'})
            good = {'request_id': 'R2', 'draft': 'P2-revised', 'edit_count': edit2,
                    'reference_screening': 'show2', 'display_id': lit['display_id'],
                    'next_screening': 'next2'}
            result = call(archive_base, '/v1/cued-release', 201, good)
            cued_edition = result['edition']
            same('idempotent cued reclaim', call(archive_base, '/v1/cued-release', 201, good),
                 result)
            same('cued lookup', call(archive_base, '/v1/cued-release?request_id=R2', 200),
                 result)
            after = call(archive_base, '/v1/read?program=P2', 200)
            same('new edition visible to program lookup', after['current_edition'], cued_edition)
            same('edition set grew', after['editions'], [_p2, cued_edition])
            opened = call(archive_base, '/v1/screenings', 200, {'screening': 'next2'})
            same('omitted edition opens cued edition', opened['edition'], cued_edition)
            wrong = call(archive_base, '/v1/screenings', 409,
                         {'screening': 'next2', 'edition': _p2})
            same('other edition rejected', wrong['error'], 'cued_edition_required')

            # 节目三：投影台暂不可达时返回 202，恢复后同号同参续办办成。
            _p3, edit3 = _cued_program(archive_base, projector, 'P3', 'show3')
            lit3 = call(projector, '/v1/display', 200,
                        {'screening': 'show3', 'turn_id': 't1', 'cue': 'A'})
            pending_body = {'request_id': 'R3', 'draft': 'P3-revised', 'edit_count': edit3,
                            'reference_screening': 'show3', 'display_id': lit3['display_id'],
                            'next_screening': 'next3'}
            archive_server.projector_url = 'http://127.0.0.1:1'
            pending = call(archive_base, '/v1/cued-release', 202, pending_body)
            same('pending carries request id', pending['details']['request_id'], 'R3')
            same('pending lookup',
                 call(archive_base, '/v1/cued-release?request_id=R3', 202)['error'],
                 'result_pending')
            same('pending blocks ordinary publish',
                 call(archive_base, '/v1/publish', 202,
                      {'draft': 'P3-revised'})['error'], 'result_pending')
            same('pending blocks next open',
                 call(archive_base, '/v1/screenings', 202,
                      {'screening': 'next3', 'edition': _p3})['error'], 'result_pending')
            same('pending blocks program lookup',
                 call(archive_base, '/v1/read?program=P3', 202)['error'], 'result_pending')
            # 其他节目与已签读单在待核期间照常。
            same('other program lookup unaffected',
                 call(archive_base, '/v1/read?program=P2', 200)['current_edition'],
                 cued_edition)
            same('fixed read list unaffected',
                 call(archive_base, f"/v1/read?read_list={mounted['read_list']}", 200)
                 ['edition'], original)
            # 异参返 409，查单不推进。
            changed = dict(pending_body, display_id=lit3['display_id'] + 1)
            same('different parameters conflict',
                 call(archive_base, '/v1/cued-release', 409, changed)['error'],
                 'request_parameter_conflict')
            same('lookup still pending',
                 call(archive_base, '/v1/cued-release?request_id=R3', 202)['details']
                 ['request_id'], 'R3')
            # 恢复可达，同号同参续办办成。
            archive_server.projector_url = projector
            resumed = call(archive_base, '/v1/cued-release', 201, pending_body)
            q_cued_edition = resumed['edition']
            same('resumed next opens new edition',
                 call(archive_base, '/v1/screenings', 200,
                      {'screening': 'next3'})['edition'], q_cued_edition)
            scenario('cued_release_rehearsal',
                     {'stale_turn': first['display_id'], 'live_turn': lit['display_id'],
                      'pending_turn': lit3['display_id']},
                     {'rejected': 'stale_display_turn', 'p2_cued': cued_edition,
                      'p3_cued': q_cued_edition},
                     {'rejected': rejected['error'], 'p2_cued': result['edition'],
                      'p3_cued': resumed['edition']},
                     {'next2_edition': cued_edition, 'next3_edition': q_cued_edition},
                     {'next2_edition': opened['edition'],
                      'next3_edition': resumed['edition']},
                     ['release/cued.py', 'projection/client.py', 'projection/display.py',
                      'playback/http_api.py', 'playback/read_lists.py'],
                     '实显任次新旧有别；每节目至多一次凭现场发行；202 期间锁住同节目发行、'
                     '节目查版与指定场首开，恢复后同号同参续办。')
        return q_cued_edition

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
    with http_api.make_server(directory / 'archive.sqlite', host=host, port=port,
                              projector_url=None) as archive:
        archive_base = base_url(archive)
        projector = make_projector(directory / 'projector.sqlite', archive_base)
        with serving(projector) as projector_base:
            archive.projector_url = projector_base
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
            cued_directory = directory / 'cued'
            cued_directory.mkdir(parents=True, exist_ok=True)
            cued_probe(cued_directory)
            probe(directory)
        else:
            serve(directory, args.host, args.port)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

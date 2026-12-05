import json
import socket
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playback.http_api import make_server
from projection.display import make_projector
from tests.support import ArchiveHTTPCase, scenario


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class _Running:
    def __init__(self, server):
        self.server = server

    def __enter__(self):
        self.worker = threading.Thread(target=self.server.serve_forever,
                                       kwargs={'poll_interval': 0.05})
        self.worker.start()
        return f'http://127.0.0.1:{self.server.server_port}'

    def __exit__(self, *exc):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()
        return False


def _running(server):
    return _Running(server)


class CuedReleaseCase(ArchiveHTTPCase):
    def setUp(self):
        super().setUp()
        self.projector_db = Path(tempfile.mkdtemp(prefix='oral-projector-test-')) / 'projector.sqlite'
        # 关掉基类默认馆端，改用固定端口，重启后投影台仍能凭原地址回连。
        self.servers.close()
        self.archive_port = _free_port()
        self.base = f'http://127.0.0.1:{self.archive_port}'
        # 投影台拥有独立生命周期，馆端重启不影响它；仅在 mount 时才回连馆端。
        self.projector_stack = ExitStack()
        self.addCleanup(self.projector_stack.close)
        self.projector = self.projector_stack.enter_context(
            _running(make_projector(self.projector_db, self.base)))
        self.base = self.servers.enter_context(self._archive(self.projector))
        self.front_read_list = None

    def _archive(self, projector_url):
        server = make_server(self.database, port=self.archive_port,
                             projector_url=projector_url)
        return _running(server)

    def _call(self, base, method, path, body):
        data = None if body is None else json.dumps(body).encode('utf-8')
        request = Request(base + path, data=data, method=method,
                          headers={'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def projector_post(self, path, body):
        return self._call(self.projector, 'POST', path, body)

    def projector_get(self, path):
        return self._call(self.projector, 'GET', path, None)

    def restart(self, projector_url=None):
        self.servers.close()
        self.base = self.servers.enter_context(self._archive(projector_url or self.projector))

    def seed(self, move_b=True):
        materials = [{'material': 'seat', 'words': ['请坐']},
                     {'material': 'start', 'words': ['开场']}]
        self.post('programs', status=201, program='P', title='石桥资料馆周末场',
                  tracks=[{'track': 'oral', 'materials': materials}])
        self.post('drafts', action='create', program='P', draft='original')
        for cue, material, start in (('A', 'seat', 0), ('B', 'start', 1000)):
            self.post('drafts', action='adopt', draft='original', cue=cue, track='oral',
                      material=material, start_ms=start, end_ms=start + 1000)
        original = self.post('publish', status=201, draft='original')['edition']
        front = self.post('screenings', screening='front', edition=original)
        self.front_read_list = front['read_list']
        self.post('drafts', action='create', program='P', draft='revised',
                  parent_edition=original)
        edit_count = 0
        if move_b:
            edit_count = self.post('drafts', action='move', draft='revised', cue='B',
                                   start_ms=1500, end_ms=2500)['edit_count']
        mounted = self.projector_post('/v1/display-mount',
                                      {'read_list': front['read_list']})[1]
        self.assertEqual(mounted['screening'], 'front')
        return original, front, edit_count

    def show(self, turn_id, cue, screening='front'):
        status, result = self.projector_post(
            '/v1/display', {'screening': screening, 'turn_id': turn_id, 'cue': cue})
        self.assertEqual(status, 200)
        return result

    def cued(self, display_id, edit_count, request_id='R1', next_screening='next',
             draft='revised', status=201, **extra):
        body = {'request_id': request_id, 'draft': draft, 'edit_count': edit_count,
                'reference_screening': 'front', 'display_id': display_id,
                'next_screening': next_screening, **extra}
        return self.post('cued-release', status=status, **body)

    def get_cued(self, request_id, status=200):
        return self.get('cued-release', status=status, request_id=request_id)


class HappyPathTests(CuedReleaseCase):
    def test_cued_release_freezes_one_edition_and_binds_next(self):
        original, front, edit_count = self.seed()
        first = self.show('a1', 'A')
        second = self.show('b1', 'B')
        third = self.show('a2', 'A')  # A 离开后再亮：新任次，成为当前实显
        status, current = self.projector_get('/v1/display?screening=front')
        self.assertEqual((status, current), (200, third))
        result = self.cued(third['display_id'], edit_count)
        self.assertEqual(set(result),
                         {'request_id', 'edition', 'program', 'draft', 'edit_count',
                          'reference_screening', 'display_id', 'next_screening'})
        self.assertEqual(result['program'], 'P')
        self.assertEqual(result['display_id'], third['display_id'])
        cued_edition = result['edition']
        # 同一结果可凭原参复领，状态码与内容一致；GET 只查看。
        self.assertEqual(self.cued(third['display_id'], edit_count), result)
        self.assertEqual(self.get_cued('R1'), result)
        # 节目查版反映新版，并成为当时的当前版。
        state = self.get('read', program='P')
        self.assertEqual(state['editions'], [original, cued_edition])
        self.assertEqual(state['current_edition'], cued_edition)
        # 投影台旧任次原执仍可按号读取，即使屏上已换页。
        self.assertEqual(self.projector_get(
            f"/v1/display?display_id={first['display_id']}"), (200, first))
        self.assertEqual(self.projector_get(
            f"/v1/display?display_id={second['display_id']}"), (200, second))
        # 指定场沿原入口首开：省略版号即收到凭现场正式版读单。
        opened = self.post('screenings', screening='next')
        self.assertEqual(opened['edition'], cued_edition)
        read = self.get('read', read_list=opened['read_list'])
        self.assertEqual(read['edition'], cued_edition)
        self.assertEqual([cue['cue'] for cue in read['cues']], ['A', 'B'])
        # 显式指定别版首开返 409，当前版与正式版集合保持原样。
        wrong = self.post('screenings', status=409, screening='next', edition=original)
        self.assertEqual(wrong['error'], 'cued_edition_required')
        # 显式指定凭现场版（同版）属幂等重领，省略版号同样返回同一读单。
        same_edition = self.post('screenings', screening='next', edition=cued_edition)
        self.assertEqual(same_edition, opened)
        self.assertEqual(self.post('screenings', screening='next'), opened)
        # 已签读单继续按原选择器查询。
        self.assertEqual(self.get('read', read_list=front['read_list'])['edition'], original)
        scenario('cued_happy_path',
                 {'display': third, 'edit_count': edit_count, 'front_read_list': front},
                 {'editions': [original, cued_edition], 'next_edition': cued_edition},
                 {'editions': state['editions'], 'next_edition': opened['edition']},
                 {'omitted_edition_uses_cued': cued_edition},
                 {'omitted_edition_uses_cued': opened['edition']},
                 ['release/cued.py', 'projection/client.py', 'projection/display.py',
                  'playback/read_lists.py', 'release/editions.py'],
                 '凭当前实显任次与固定前场读单核验，冻结唯一凭现场版并约束指定场。')

    def test_ordinary_publish_still_allowed_after_completion(self):
        original, _front, edit_count = self.seed()
        current = self.show('a1', 'A')
        result = self.cued(current['display_id'], edit_count)
        cued_edition = result['edition']
        # 办成后普通发行仍可办理，并成为新的当前版。
        later = self.post('publish', status=201, draft='revised')['edition']
        state = self.get('read', program='P')
        self.assertEqual(state['editions'], [original, cued_edition, later])
        self.assertEqual(state['current_edition'], later)
        # 但已成立的凭现场发行仍约束指定场。
        opened = self.post('screenings', screening='next')
        self.assertEqual(opened['edition'], cued_edition)


class RejectionTests(CuedReleaseCase):
    def test_stale_display_turn_is_rejected(self):
        original, _front, edit_count = self.seed()
        first = self.show('a1', 'A')
        self.show('b1', 'B')   # 翻页：A 离开
        self.show('a2', 'A')   # 重亮 A：新任次
        rejected = self.cued(first['display_id'], edit_count, status=409)
        self.assertEqual(rejected['error'], 'stale_display_turn')
        # 确证拒办后 GET 返回 409，节目查版仍只列原版。
        self.get_cued('R1', status=409)
        state = self.get('read', program='P')
        self.assertEqual(state, {'program': 'P', 'current_edition': original,
                                 'editions': [original]})
        # 确证拒办后指定场可照常开场。
        opened = self.post('screenings', screening='next', edition=original)
        self.assertEqual(opened['edition'], original)
        # 原参复领仍拿到同样的拒办结论。
        again = self.cued(first['display_id'], edit_count, status=409)
        self.assertEqual(again['error'], 'stale_display_turn')

    def test_unknown_display_returns_404_and_is_recorded_rejected(self):
        _original, _front, edit_count = self.seed()
        result = self.cued(999, edit_count, status=404)
        self.assertEqual(result['error'], 'display_not_found')
        # POST 原参复领仍返回原始 404；GET 查单对确证拒办一律返回 409。
        self.assertEqual(self.cued(999, edit_count, status=404)['error'],
                         'display_not_found')
        lookup = self.get_cued('R1', status=409)
        self.assertEqual(lookup['error'], 'display_not_found')
        # 拒办也占用节目名额：同节目再次申请凭现场发行仍为资格冲突。
        current = self.show('a1', 'A')
        again = self.cued(current['display_id'], edit_count, request_id='R2', status=409)
        self.assertEqual(again['error'], 'program_cued_release_exists')

    def test_display_from_another_screening_rejected(self):
        _original, _front, edit_count = self.seed()
        self.post('programs', status=201, program='Q', title='另一场',
                  tracks=[{'track': 'oral',
                           'materials': [{'material': 'seat', 'words': ['请坐']}]}])
        self.post('drafts', action='create', program='Q', draft='d')
        self.post('drafts', action='adopt', draft='d', cue='A', track='oral',
                  material='seat', start_ms=0, end_ms=1000)
        q_edition = self.post('publish', status=201, draft='d')['edition']
        other = self.post('screenings', screening='other', edition=q_edition)
        self.projector_post('/v1/display-mount', {'read_list': other['read_list']})
        foreign = self.show('q1', 'A', screening='other')
        result = self.cued(foreign['display_id'], edit_count, status=409)
        self.assertEqual(result['error'], 'display_wrong_screening')

    def test_local_qualification_conflicts(self):
        original, _front, edit_count = self.seed()
        current = self.show('a1', 'A')
        # 过期编辑序号
        stale = self.cued(current['display_id'], edit_count + 1, status=409)
        self.assertEqual(stale['error'], 'stale_edit_count')
        # 前场串节目：引用不存在的场次（未知引用 404）
        bad_ref = self.post('cued-release', status=404, request_id='R2', draft='revised',
                            edit_count=edit_count, reference_screening='missing',
                            display_id=current['display_id'], next_screening='next')
        self.assertEqual(bad_ref['error'], 'screening_not_found')
        # 已开场的下一场
        self.post('screenings', screening='next', edition=original)
        opened = self.cued(current['display_id'], edit_count, request_id='R3', status=409)
        self.assertEqual(opened['error'], 'next_screening_open')

    def test_duplicate_cued_request_for_program_rejected(self):
        _original, _front, edit_count = self.seed()
        first = self.show('a1', 'A')
        self.cued(first['display_id'], edit_count, request_id='R1')
        second = self.show('b1', 'B')
        duplicate = self.cued(second['display_id'], edit_count, request_id='R2', status=409)
        self.assertEqual(duplicate['error'], 'program_cued_release_exists')

    def test_concurrent_requests_for_one_program_yield_single_release(self):
        _original, _front, edit_count = self.seed()
        display = self.show('a1', 'A')
        base = {'draft': 'revised', 'edit_count': edit_count,
                'reference_screening': 'front', 'display_id': display['display_id']}
        bodies = [dict(base, request_id='C1', next_screening='n1'),
                  dict(base, request_id='C2', next_screening='n2')]
        with ThreadPoolExecutor(max_workers=2) as worker:
            responses = list(worker.map(lambda body: self._call(
                self.base, 'POST', '/v1/cued-release', body), bodies))
        statuses = sorted(status for status, _ in responses)
        self.assertEqual(statuses, [201, 409])
        winner = next(body['request_id'] for body, (status, _) in
                      zip(bodies, responses) if status == 201)
        loser = next(body['request_id'] for body, (status, _) in
                     zip(bodies, responses) if status == 409)
        # 唯一正式版集合保持单增；落选号未登记，查单返回 404。
        self.assertEqual(len(self.get('read', program='P')['editions']), 2)
        self.get_cued(winner, status=200)
        self.get_cued(loser, status=404)

    def test_field_errors_and_draft_content(self):
        original, _front, edit_count = self.seed()
        current = self.show('a1', 'A')
        # 字段有误 400
        bad = self.post('cued-release', status=400, request_id='R1', draft='revised',
                        edit_count=-1, reference_screening='front',
                        display_id=current['display_id'], next_screening='next')
        self.assertEqual(bad['error'], 'invalid_input')
        missing_field = self.post('cued-release', status=400, request_id='R2',
                                  draft='revised', edit_count=edit_count,
                                  reference_screening='front')
        self.assertEqual(missing_field['error'], 'invalid_input')
        # 同场次 409
        same = self.cued(current['display_id'], edit_count, request_id='R3',
                         next_screening='front', status=409)
        self.assertEqual(same['error'], 'same_screening')
        # 空稿 422
        self.post('drafts', action='create', program='P', draft='empty')
        empty = self.post('cued-release', status=422, request_id='R4', draft='empty',
                          edit_count=0, reference_screening='front',
                          display_id=current['display_id'], next_screening='next')
        self.assertEqual(empty['error'], 'empty_edition')
        # 重叠稿 422
        self.post('drafts', action='create', program='P', draft='overlap',
                  parent_edition=original)
        self.post('drafts', action='adopt', draft='overlap', cue='C', track='oral',
                  material='seat', start_ms=500, end_ms=1500)
        overlap = self.post('cued-release', status=422, request_id='R5', draft='overlap',
                            edit_count=1, reference_screening='front',
                            display_id=current['display_id'], next_screening='next')
        self.assertEqual(overlap['error'], 'overlapping_cues')
        # 未登记的号 404
        self.get_cued('nobody', status=404)


class PendingTests(CuedReleaseCase):
    def test_unreachable_projector_keeps_request_pending_and_blocks(self):
        _original, front, edit_count = self.seed()
        self.restart('http://127.0.0.1:1')  # 不可达投影台
        current = self.show('a1', 'A')
        pending = self.cued(current['display_id'], edit_count, status=202)
        self.assertEqual(pending['error'], 'result_pending')
        self.assertEqual(pending['details']['request_id'], 'R1')
        self.get_cued('R1', status=202)
        # 涉事翻页（续办）、同节目普通发行及指定场首开均让到 202。
        self.cued(current['display_id'], edit_count, status=202)
        self.post('publish', status=202, draft='revised')
        self.post('screenings', status=202, screening='next')
        self.post('screenings', status=202, screening='next', edition=1)
        self.get('read', status=202, program='P')
        # 查单不推进：仍是 pending。
        self.get_cued('R1', status=202)
        # 已签读单与旧版继续按原选择器查询，其他节目不受影响。
        self.assertEqual(self.get('read', edition=1)['edition'], 1)
        self.assertEqual(self.get('read', read_list=front['read_list'])['edition'], 1)

    def test_pending_resumes_to_completion_with_original_parameters(self):
        _original, _front, edit_count = self.seed()
        self.restart('http://127.0.0.1:1')
        current = self.show('a1', 'A')
        self.cued(current['display_id'], edit_count, status=202)
        # 恢复可达投影台，同号同参续办。
        self.restart()
        result = self.cued(current['display_id'], edit_count, status=201)
        self.assertEqual(result['request_id'], 'R1')
        self.get_cued('R1', status=200)
        opened = self.post('screenings', screening='next')
        self.assertEqual(opened['edition'], result['edition'])

    def test_retry_with_different_parameters_conflicts(self):
        _original, _front, edit_count = self.seed()
        self.restart('http://127.0.0.1:1')
        current = self.show('a1', 'A')
        self.cued(current['display_id'], edit_count, status=202)
        changed = self.post('cued-release', status=409, request_id='R1', draft='revised',
                            edit_count=edit_count, reference_screening='front',
                            display_id=current['display_id'] + 1, next_screening='next')
        self.assertEqual(changed['error'], 'request_parameter_conflict')
        # 查单不推进。
        self.get_cued('R1', status=202)

    def test_pending_does_not_disturb_signed_lists_bookmarks_or_other_programs(self):
        original, front, edit_count = self.seed()
        # 先在正式版上签一份收藏。
        saved = self.post('capture', status=201, edition=original,
                          start={'cue': 'A', 'word': 0}, end={'cue': 'A', 'word': 0})
        bookmark = saved['bookmark']
        self.restart('http://127.0.0.1:1')
        current = self.show('a1', 'A')
        self.cued(current['display_id'], edit_count, status=202)
        # 版号与读单选择器不受影响；收藏原件可照常读回。
        self.assertEqual(self.get('read', edition=original)['edition'], original)
        fixed = self.get('read', read_list=front['read_list'])
        self.assertEqual(fixed['edition'], original)
        original_bookmark = self.get('original', bookmark=bookmark)
        self.assertEqual(original_bookmark['edition'], original)
        # 未指定凭现场发行的另一场次可照常开场。
        other = self.post('screenings', screening='elsewhere', edition=original)
        self.assertEqual(other['edition'], original)

    def test_pending_survives_archive_restart(self):
        _original, _front, edit_count = self.seed()
        self.restart('http://127.0.0.1:1')
        current = self.show('a1', 'A')
        self.cued(current['display_id'], edit_count, status=202)
        self.restart('http://127.0.0.1:1')
        self.get_cued('R1', status=202)
        self.restart()
        result = self.cued(current['display_id'], edit_count, status=201)
        self.assertEqual(result['display_id'], current['display_id'])

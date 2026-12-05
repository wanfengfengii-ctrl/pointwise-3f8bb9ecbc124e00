"""凭现场提示发行（cued release）的馆端办理逻辑。

一次申请把一份固定草稿修订与投影台上的一次实显任次绑定，并指定下一场；
条件齐备时冻结出该节目的唯一一次凭现场正式版。馆端与投影台各自存档，
两者之间只经过 HTTP（见 :mod:`projection.client`）。

请求在本地资格检查通过后立即登记为 pending，因此失答或服务重开后可以
凭原 request_id 与原参数续办；结果未明时统一返回 202。
"""
import json
import sqlite3
from dataclasses import dataclass

from playback.screenings import Screening, ScreeningRepository
from program.catalog import ArchiveError, conflict, fields, identifier, invalid, missing, row_id
from projection import client
from release.editions import EditionRepository
from release.play_order import ordered_cues
from release.preview import build_preview
from revision.cue_edits import Cue
from revision.drafts import DraftRepository


class PendingRelease(ArchiveError):
    """202：申请已登记但发行结论尚无法确定。"""

    def __init__(self, request_id):
        super().__init__(202, 'result_pending', 'The cued release result is not yet established',
                         request_id=request_id)


REQUEST_FIELDS = ('request_id', 'draft', 'edit_count', 'reference_screening',
                  'display_id', 'next_screening')


@dataclass(frozen=True)
class CuedRequest:
    request_id: str
    draft: str
    edit_count: int
    reference_screening: str
    display_id: int
    next_screening: str
    program: str | None
    parent_edition: int | None
    state: str
    edition: int | None
    status: int | None
    error_body: str | None
    snapshot: str | None

    def stored_result(self):
        return json.loads(self.error_body)

    def completed_result(self):
        return {'request_id': self.request_id, 'edition': self.edition,
                'program': self.program, 'draft': self.draft, 'edit_count': self.edit_count,
                'reference_screening': self.reference_screening,
                'display_id': self.display_id, 'next_screening': self.next_screening}


class CuedReleaseRepository:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def initialize(db):
        db.execute('''CREATE TABLE IF NOT EXISTS cued_releases (
            request_id TEXT PRIMARY KEY,
            draft TEXT NOT NULL,
            edit_count INTEGER NOT NULL CHECK(edit_count >= 0),
            reference_screening TEXT NOT NULL,
            display_id INTEGER NOT NULL CHECK(display_id > 0),
            next_screening TEXT NOT NULL,
            program TEXT REFERENCES programs(id),
            parent_edition INTEGER REFERENCES editions(id),
            state TEXT NOT NULL CHECK(state IN ('pending', 'completed', 'rejected')),
            edition INTEGER REFERENCES editions(id),
            status INTEGER,
            error_body TEXT,
            snapshot TEXT,
            created_at INTEGER NOT NULL DEFAULT (unixepoch())
        )''')
        # 同一节目至多一次凭现场发行（拒办也占用名额）；同一下一场在途/成立期间唯一，
        # 确证拒办后该场可照常开场。
        db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS cued_program_once
            ON cued_releases(program)''')
        db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS cued_active_next
            ON cued_releases(next_screening) WHERE state IN ('pending', 'completed')''')

    def get(self, request_id):
        row = self.db.execute('''SELECT request_id, draft, edit_count, reference_screening,
                display_id, next_screening, program, parent_edition, state, edition, status,
                error_body, snapshot FROM cued_releases WHERE request_id = ?''',
                              (request_id,)).fetchone()
        return None if row is None else CuedRequest(*row)

    def insert(self, request, program, parent_edition, snapshot):
        self.db.execute('''INSERT INTO cued_releases(request_id, draft, edit_count,
                reference_screening, display_id, next_screening, program, parent_edition,
                state, snapshot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)''',
                        (request['request_id'], request['draft'], request['edit_count'],
                         request['reference_screening'], request['display_id'],
                         request['next_screening'], program, parent_edition,
                         json.dumps(snapshot)))

    def complete(self, request_id, edition):
        self.db.execute('''UPDATE cued_releases SET state = 'completed', edition = ?
            WHERE request_id = ? AND state = 'pending' ''', (edition, request_id))

    def reject(self, request_id, status, body):
        self.db.execute('''UPDATE cued_releases SET state = 'rejected', status = ?,
            error_body = ? WHERE request_id = ? AND state = 'pending' ''',
                        (status, json.dumps(body, ensure_ascii=False), request_id))

    def any_for_program(self, program):
        return self.db.execute('SELECT request_id FROM cued_releases WHERE program = ? LIMIT 1',
                               (program,)).fetchone()

    def active_for_next(self, screening):
        return self.db.execute('''SELECT request_id FROM cued_releases
            WHERE next_screening = ? AND state IN ('pending', 'completed') LIMIT 1''',
                               (screening,)).fetchone()

    def effective_for_next(self, screening):
        return self.db.execute('''SELECT request_id, state, edition FROM cued_releases
            WHERE next_screening = ? AND state IN ('pending', 'completed') LIMIT 1''',
                               (screening,)).fetchone()


def _parameters_match(stored, request):
    return all(getattr(stored, key) == request[key] for key in REQUEST_FIELDS)


def _validate_request(db, request):
    fields(request, REQUEST_FIELDS)
    validated = {
        'request_id': identifier(request['request_id'], 'request_id'),
        'draft': identifier(request['draft'], 'draft'),
        'reference_screening': identifier(request['reference_screening'], 'reference_screening'),
        'next_screening': identifier(request['next_screening'], 'next_screening'),
        'edit_count': request['edit_count'],
        'display_id': row_id(request['display_id'], 'display_id'),
    }
    if type(request['edit_count']) is not int or request['edit_count'] < 0:
        raise invalid('edit_count must be a non-negative integer')
    if validated['reference_screening'] == validated['next_screening']:
        raise conflict('same_screening', 'The next screening must differ from the reference')
    draft = DraftRepository(db).get(validated['draft'])
    if draft.edit_count != validated['edit_count']:
        raise conflict('stale_edit_count', 'The edit_count does not match the current draft')
    preview = build_preview(draft)
    if not preview.ordered:
        raise ArchiveError(422, 'empty_edition', 'An edition requires at least one cue',
                           preview=preview.result())
    if preview.timing.overlaps:
        raise ArchiveError(422, 'overlapping_cues', 'Oral cues overlap on the same track',
                           preview=preview.result())
    # 前场必须已绑定正式版，投影台正是从它的固定读单取提示。
    ScreeningRepository(db).get(validated['reference_screening'])
    return validated, draft


def _reservation_conflicts(repository, validated, program):
    # 同一节目的名额冲突优先于指定场状态，便于给出稳定的资格结论。
    if repository.any_for_program(program) is not None:
        return conflict('program_cued_release_exists',
                        'The program already has a cued release request')
    if repository.active_for_next(validated['next_screening']) is not None:
        return conflict('next_screening_reserved',
                        'The next screening is already reserved by another cued release')
    if ScreeningRepository(repository.db).find(validated['next_screening']) is not None:
        return conflict('next_screening_open', 'The next screening has already opened')
    return None


def submit_cued_release(db, request, projector_base):
    repository = CuedReleaseRepository(db)
    if isinstance(request, dict) and 'request_id' in request:
        stored = repository.get(request['request_id'])
        if stored is not None:
            fields(request, REQUEST_FIELDS)
            if not _parameters_match(stored, request):
                raise conflict('request_parameter_conflict',
                               'The request_id is already registered with different parameters')
            if stored.state == 'completed':
                return 201, stored.completed_result()
            if stored.state == 'rejected':
                body = stored.stored_result()
                raise ArchiveError(stored.status, body['error'], body['message'])
            db.commit()  # 结束只读环境事务，后续只经 HTTP 与短事务推进
            if projector_base is None:
                raise PendingRelease(stored.request_id)
            return _decide(db, repository, stored, projector_base)

    validated, draft = _validate_request(db, request)
    reservation = _reservation_conflicts(repository, validated, draft.program)
    if reservation is not None:
        raise reservation
    snapshot = [cue.snapshot() for cue in draft.cues]
    try:
        repository.insert(validated, draft.program, draft.parent_edition, snapshot)
    except sqlite3.IntegrityError as error:
        # 并发申请撞同一节目或同一下一场的唯一约束。
        raise conflict('cued_release_conflict',
                       'The program or next screening already has a cued release request') from error
    stored = repository.get(validated['request_id'])
    db.commit()  # 受理即登记，草稿面随之固定
    if projector_base is None:
        raise PendingRelease(stored.request_id)
    return _decide(db, repository, stored, projector_base)


def _record_rejection(db, repository, stored, error):
    db.execute('BEGIN IMMEDIATE')
    try:
        repository.reject(stored.request_id, error.status, error.result())
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _display_verdict(stored, receipt, current):
    if receipt.get('screening') != stored.reference_screening:
        return conflict('display_wrong_screening', 'The display belongs to another screening')
    if current is None or current.get('display_id') != stored.display_id:
        # 同条提示离开再亮已分配新任次；旧任次不再是当前实显。
        return conflict('stale_display_turn', 'The cue has left the screen since that display turn')
    return None


def _source_verdict(db, stored, receipt):
    # 延迟导入以避开 release 与 playback 包之间的循环依赖。
    from playback.read_lists import ReadListRepository

    front = ScreeningRepository(db).find(stored.reference_screening)
    if front is None or front.edition != receipt.get('edition'):
        return conflict('display_source_mismatch',
                        'The display edition is not the official front screening edition')
    read_list = ReadListRepository(db).get(receipt['read_list'])
    if read_list.screening != stored.reference_screening \
            or read_list.edition != receipt.get('edition') \
            or read_list.id != receipt.get('read_list'):
        return conflict('display_source_mismatch',
                        'The display does not originate from the fixed front read list')
    return None


def _decide(db, repository, stored, projector_base):
    try:
        receipt = client.fetch_display(projector_base, stored.display_id)
        current = client.fetch_current(projector_base, stored.reference_screening)
    except client.ProjectorUnavailable as error:
        raise PendingRelease(stored.request_id) from error
    except ArchiveError as error:
        if error.status == 404:  # 未知引用确证不存在
            _record_rejection(db, repository, stored, error)
        raise

    error = _display_verdict(stored, receipt, current)
    if error is None:
        error = _source_verdict(db, stored, receipt)

    db.execute('BEGIN IMMEDIATE')
    try:
        if error is None:
            # 落定前再核一次当前实显，挡住核验往返期间发生的翻页。
            try:
                latest = client.fetch_current(projector_base, stored.reference_screening)
            except client.ProjectorUnavailable as unavailable:
                db.rollback()
                raise PendingRelease(stored.request_id) from unavailable
            if latest is None or latest.get('display_id') != stored.display_id:
                error = conflict('stale_display_turn',
                                 'The cue has left the screen since that display turn')
        if error is not None:
            repository.reject(stored.request_id, error.status, error.result())
            db.commit()
            raise error
        # 翻页或指定场首开若已在先，后到裁决不得使该申请生成正式版。
        if ScreeningRepository(db).find(stored.next_screening) is not None:
            error = conflict('next_screening_open', 'The next screening has already opened')
            repository.reject(stored.request_id, error.status, error.result())
            db.commit()
            raise error
        # 同一节目的唯一性由 cued_program_once 约束兜底，这里只需冻结。
        cues = tuple(Cue.load(record) for record in json.loads(stored.snapshot))
        ordered = ordered_cues(cues)
        edition = EditionRepository(db).freeze(stored.program, stored.parent_edition,
                                                stored.draft, stored.edit_count, ordered)
        repository.complete(stored.request_id, edition.id)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return 201, repository.get(stored.request_id).completed_result()


def get_cued_release(db, query):
    fields(query, ('request_id',))
    stored = CuedReleaseRepository(db).get(identifier(query['request_id'], 'request_id'))
    if stored is None:
        raise missing('cued_release', query['request_id'])
    if stored.state == 'completed':
        return stored.completed_result()
    if stored.state == 'pending':
        raise PendingRelease(stored.request_id)
    # 确证拒办的查单一律返回 409，并保留原错误码与诊断。
    body = stored.stored_result()
    raise ArchiveError(409, body['error'], body['message'])


def require_program_unsettled(db, program):
    """同节目凭现场发行结果未明时，普通发行与节目查版让到 202。"""
    row = db.execute('''SELECT request_id FROM cued_releases
        WHERE program = ? AND state = 'pending' LIMIT 1''', (program,)).fetchone()
    if row is not None:
        raise PendingRelease(row[0])


def enforce_next_screening(db, screening_id, edition_id=None):
    """指定场首开规则。

    待核期间任何首开都让到 202（旧版读单不得签出）；成立后省略版号即采用
    凭现场正式版，显式指定别版返 409。无在途记录时返回 None 走原接口。
    """
    row = CuedReleaseRepository(db).effective_for_next(screening_id)
    if row is None:
        return None
    request_id, state, edition = row
    if state == 'pending':
        raise PendingRelease(request_id)
    bound = ScreeningRepository(db).find(screening_id)
    if bound is not None:
        # 已首开：显式指定别版仍是冲突；同版或省略版号按幂等重领处理。
        if edition_id is not None and edition_id != bound.edition:
            raise conflict('cued_edition_required',
                           'This screening must open with its cued release edition')
        return bound.edition
    if edition_id is not None and edition_id != edition:
        raise conflict('cued_edition_required',
                       'This screening must open with its cued release edition')
    ScreeningRepository(db).add(Screening(screening_id, edition))
    return edition

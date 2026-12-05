import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from playback.http_api import running_server


def position(cue, word):
    return {'cue': cue, 'word': word}


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual,
             code_paths, oracle):
    evidence = {'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
                'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
                'code_paths': code_paths, 'oracle': oracle}
    print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False), flush=True)


class ArchiveHTTPCase(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory(prefix='oral-archive-test-'))
        self.database = Path(temporary) / 'archive.sqlite'
        self.servers = self.enterContext(ExitStack())
        self.base = self.servers.enter_context(running_server(self.database))

    def restart(self):
        self.servers.close()
        self.base = self.servers.enter_context(running_server(self.database))

    def call(self, method, path, status, body=None, query=None):
        url = f'{self.base}/v1/{path}'
        if query:
            url += '?' + urlencode(query)
        data = None if body is None else json.dumps(body).encode('utf-8')
        request = Request(url, data=data, method=method,
                          headers={'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertEqual(response.status, status, payload)
        return payload

    def post(self, path, status=200, **body):
        return self.call('POST', path, status, body=body)

    def get(self, path, status=200, **query):
        return self.call('GET', path, status, query=query)

    def intake(self, program='P', tracks=None, status=201):
        if tracks is None:
            tracks = [{'track': 'oral', 'materials': [
                {'material': 'M', 'words': ['看左', '看右']},
                {'material': 'N', 'words': ['停一下']},
                {'material': 'T', 'words': ['门口', '抬头', '远山']},
            ]}]
        return self.post('programs', status=status, program=program, title='周末场', tracks=tracks)

    def draft(self, draft='D', parent=None, program='P', status=200):
        extra = {} if parent is None else {'parent_edition': parent}
        return self.post('drafts', status=status, action='create', program=program,
                         draft=draft, **extra)

    def edit(self, draft, action, status=200, **params):
        return self.post('drafts', status=status, draft=draft, action=action, **params)

    def adopt(self, draft, cue, start, end, material='M', track='oral', **extra):
        return self.edit(draft, 'adopt', cue=cue, track=track, material=material,
                         start_ms=start, end_ms=end, **extra)

    def move(self, draft, cue, start, end):
        return self.edit(draft, 'move', cue=cue, start_ms=start, end_ms=end)

    def split(self, draft, cue, left, right, at, split_ms):
        return self.edit(draft, 'split', cue=cue, left=left, right=right, at=at, split_ms=split_ms)

    def publish(self, draft='D'):
        return self.post('publish', status=201, draft=draft)['edition']

    def capture(self, edition, start, end, status=201):
        return self.post('capture', status=status, edition=edition, start=start, end=end)

    def single_edition(self, material='M'):
        self.intake()
        self.draft()
        self.adopt('D', 'A', 0, 1000, material=material)
        return self.publish()

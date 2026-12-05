import sqlite3
from contextlib import closing

from tests.support import ArchiveHTTPCase, scenario


class PublicationTests(ArchiveHTTPCase):
    def test_touching_cues(self):
        self.intake()
        self.draft()
        self.adopt('D', 'B', 1000, 1800)
        self.adopt('D', 'A', 0, 1000)
        preview = self.get('preview', draft='D')
        self.assertEqual([cue['cue'] for cue in preview['cues']], ['A', 'B'])
        self.assertEqual(preview['overlaps'], [])
        self.assertEqual(preview['gaps'], [])
        edition = self.publish()
        playback = self.get('read', edition=edition)
        self.assertEqual([cue['cue'] for cue in playback['cues']], ['A', 'B'])
        self.assertEqual(playback['cues'][1]['words'], ['看左', '看右'])
        self.assertNotEqual(playback['cues'][0]['sources'][0]['occurrence'],
                            playback['cues'][1]['sources'][0]['occurrence'])

    def test_overlap_keeps_current_release(self):
        first = self.single_edition()
        self.draft('overlap', parent=first)
        self.adopt('overlap', 'B', 999, 1800)
        expected = [{'track': 'oral', 'first': 'A', 'second': 'B',
                     'start_ms': 999, 'end_ms': 1000}]
        actual = self.get('preview', draft='overlap')['overlaps']
        self.assertEqual(actual, expected)
        rejected = self.post('publish', status=422, draft='overlap')
        self.assertEqual(rejected['error'], 'overlapping_cues')
        self.assertEqual(rejected['details']['preview']['overlaps'], expected)
        state = self.get('read', program='P')
        self.assertEqual(state, {'program': 'P', 'current_edition': first, 'editions': [first]})
        self.get('read', status=404, edition=first + 1)
        read_list = self.post('screenings', screening='morning', edition=first)['read_list']
        old_read = self.get('read', read_list=read_list)
        self.assertEqual(old_read['edition'], first)
        self.assertEqual([cue['cue'] for cue in old_read['cues']], ['A'])
        scenario('overlap', {'A': [0, 1000], 'B': [999, 1800]}, expected, actual,
                 {'current_edition': first, 'editions': [first], 'old_cues': ['A']},
                 {'current_edition': state['current_edition'], 'editions': state['editions'],
                  'old_cues': [cue['cue'] for cue in old_read['cues']]},
                 ['release/overlaps.py', 'release/preview.py', 'release/publish.py',
                  'release/editions.py', 'playback/read_lists.py'],
                 '手算半开交集 [999,1000)，并核对拒绝前唯一发行号和旧读单。')

    def test_duplicate_material_keeps_program(self):
        self.intake()
        changed = [{'track': 'oral', 'materials': [{'material': 'M', 'words': ['改稿']}]}]
        self.assertEqual(self.intake(tracks=changed, status=409)['error'], 'duplicate_program')
        duplicate = [{'track': 'oral', 'materials': changed[0]['materials'] * 2}]
        self.assertEqual(self.intake('unregistered', duplicate, status=409)['error'],
                         'duplicate_material')
        self.assertEqual(self.draft(program='unregistered', status=404)['error'], 'program_not_found')
        self.draft()
        self.adopt('D', 'A', 0, 1000)
        cue = self.get('read', edition=self.publish(), cue='A')['cue']
        self.assertEqual(cue['words'], ['看左', '看右'])
        self.assertEqual(cue['sources'][0]['material'], 'M')

    def test_equal_words_distinct_materials(self):
        tracks = [{'track': 'oral', 'materials': [{'material': key, 'words': ['同文']}
                                                   for key in ('M', 'N')]}]
        result = self.intake(tracks=tracks)
        self.assertEqual(result['tracks'], tracks)
        self.draft()
        self.adopt('D', 'A', 0, 100, material='N')
        self.adopt('D', 'B', 100, 200, material='M')
        cues = self.get('read', edition=self.publish())['cues']
        self.assertEqual([cue['words'] for cue in cues], [['同文'], ['同文']])
        self.assertEqual([cue['sources'][0]['material'] for cue in cues], ['N', 'M'])

    def test_invalid_intake_is_atomic(self):
        tracks = [{'track': 'oral', 'materials': [{'material': 'M', 'words': ['可用']},
                                                 {'material': 'N', 'words': []}]}]
        self.assertEqual(self.intake(tracks=tracks, status=400)['error'], 'invalid_input')
        self.intake()
        self.assertEqual(self.get('read', program='P')['editions'], [])

    def test_positive_pause(self):
        self.intake()
        self.draft()
        self.adopt('D', 'B', 1100, 1600)
        self.adopt('D', 'A', 0, 1000)
        preview = self.get('preview', draft='D')
        self.assertEqual(preview['gaps'], [{'track': 'oral', 'start_ms': 1000, 'end_ms': 1100}])
        self.assertEqual(preview['overlaps'], [])
        cues = self.get('read', edition=self.publish())['cues']
        self.assertEqual(cues[1]['start_ms'] - cues[0]['end_ms'], 100)

    def test_empty_draft(self):
        self.intake()
        self.draft()
        preview = self.get('preview', draft='D')
        self.assertEqual({key: preview[key] for key in ('cues', 'gaps', 'overlaps')},
                         {'cues': [], 'gaps': [], 'overlaps': []})
        self.assertEqual(self.post('publish', status=422, draft='D')['error'], 'empty_edition')
        self.assertEqual(self.get('read', program='P')['current_edition'], None)
        self.get('preview', status=404, draft='unknown')

    def test_invalid_edit_preserves_draft(self):
        self.intake()
        self.draft()
        self.adopt('D', 'A', 0, 1000)
        self.move('D', 'A', 200, 1200)
        before = self.get('preview', draft='D')
        for action, data, status in (
            ('split', {'cue': 'A', 'at': 2, 'split_ms': 500, 'left': 'L', 'right': 'R'}, 400),
            ('split', {'cue': 'A', 'at': 1, 'split_ms': 1200, 'left': 'L', 'right': 'R'}, 400),
            ('move', {'cue': 'A', 'start_ms': True, 'end_ms': 900}, 400),
            ('move', {'cue': 'unknown', 'start_ms': 0, 'end_ms': 900}, 404),
            ('copy', {'cue': 'A', 'target': 'A', 'start_ms': 1200, 'end_ms': 1600}, 409),
            ('insert', {'cue': 'B', 'track': 'oral', 'material': 'unknown',
                        'start_ms': 1200, 'end_ms': 1600}, 404),
        ):
            with self.subTest(action=action, data=data):
                self.edit('D', action, status=status, **data)
                self.assertEqual(self.get('preview', draft='D'), before)
        edition = self.publish()
        from revision.edit_history import EditHistory
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM occurrences').fetchone()[0], 1)
            events = EditHistory(db).through('D', self.get('read', edition=edition)['edit_count'])
        self.assertEqual([(event.sequence, event.action) for event in events], [(1, 'adopt'), (2, 'move')])
        self.assertEqual(events[1].request['start_ms'], 200)

    def test_contained_span(self):
        self.intake()
        self.draft()
        for cue, start, end in [('A', 0, 1000), ('B', 100, 200), ('C', 300, 400), ('D', 1100, 1200)]:
            self.adopt('D', cue, start, end)
        preview = self.get('preview', draft='D')
        self.assertEqual(preview['overlaps'], [
            {'track': 'oral', 'first': 'A', 'second': 'B', 'start_ms': 100, 'end_ms': 200},
            {'track': 'oral', 'first': 'A', 'second': 'C', 'start_ms': 300, 'end_ms': 400},
        ])
        self.assertEqual(preview['gaps'], [{'track': 'oral', 'start_ms': 1000, 'end_ms': 1100}])
        self.post('publish', status=422, draft='D')

    def test_tracks_have_independent_timing_and_stable_ties(self):
        self.intake(tracks=[{'track': 'z', 'materials': [{'material': 'ZZ', 'words': ['后轨']}]},
                            {'track': 'a', 'materials': [{'material': 'AA', 'words': ['前轨']}]}])
        self.draft()
        self.adopt('D', 'A', 0, 100, material='ZZ', track='z')
        self.adopt('D', 'Z', 0, 100, material='AA', track='a')
        preview = self.get('preview', draft='D')
        self.assertEqual(preview['overlaps'], [])
        self.assertEqual([cue['cue'] for cue in preview['cues']], ['Z', 'A'])
        edition = self.publish()
        self.assertEqual([cue['cue'] for cue in self.get('read', edition=edition)['cues']], ['Z', 'A'])

from tests.support import ArchiveHTTPCase, position


class BookmarkTests(ArchiveHTTPCase):
    def test_capture_rejects_bad_word_index(self):
        edition = self.single_edition()
        failure = self.capture(edition, position('A', 0), position('A', 2), status=400)
        self.assertEqual(failure['error'], 'invalid_position')
        self.assertNotIn('bookmark', failure)
        self.get('original', status=404, bookmark=1)
        self.capture(edition, position('A', -1), position('A', 1), status=400)
        self.capture(edition, position('A', 0), position('A', True), status=400)
        self.capture(edition, position('A', 0), position('unknown', 0), status=404)
        self.capture(edition + 1, position('A', 0), position('A', 1), status=404)
        self.get('original', status=404, bookmark=1)

    def test_shortened_cue(self):
        edition = self.single_edition(material='T')
        self.draft('split', parent=edition)
        self.split('split', 'A', 'A', 'tail', 1, 300)
        second = self.publish('split')
        self.assertEqual(self.get('read', edition=second, cue='A')['cue']['words'], ['门口'])
        failure = self.capture(second, position('A', 0), position('A', 2), status=400)
        self.assertEqual(failure['error'], 'invalid_position')
        self.assertNotIn('bookmark', failure)
        self.get('original', status=404, bookmark=1)
        saved = self.capture(second, position('A', 0), position('A', 0))
        self.assertEqual(saved['words'], ['门口'])

    def test_last_word_valid(self):
        edition = self.single_edition(material='T')
        self.draft('split', parent=edition)
        self.split('split', 'A', 'left', 'right', 1, 300)
        second = self.publish('split')
        result = self.capture(second, position('left', 0), position('right', 1))
        self.assertEqual(result['start'], position('left', 0))
        self.assertEqual(result['end'], position('right', 1))
        self.assertEqual(result['words'], ['门口', '抬头', '远山'])
        self.assertEqual([source['material_word'] for source in result['sources']], [0, 1, 2])

    def test_reverse_order(self):
        edition = self.single_edition()
        self.assertEqual(self.capture(edition, position('A', 1), position('A', 0), status=400)['error'],
                         'invalid_range')
        self.draft('split', parent=edition)
        self.split('split', 'A', 'left', 'right', 1, 400)
        second = self.publish('split')
        self.assertEqual(self.capture(second, position('right', 0), position('left', 0), status=400)['error'],
                         'invalid_range')
        self.get('original', status=404, bookmark=1)

    def test_cross_track_endpoints_are_rejected(self):
        self.intake(tracks=[{'track': 'a', 'materials': [{'material': 'M', 'words': ['甲']}]},
                            {'track': 'b', 'materials': [{'material': 'N', 'words': ['乙']}]}])
        self.draft()
        self.adopt('D', 'A', 0, 100, material='M', track='a')
        self.adopt('D', 'B', 100, 200, material='N', track='b')
        failure = self.capture(self.publish(), position('A', 0), position('B', 0), status=400)
        self.assertEqual(failure['error'], 'cross_track')
        self.get('original', status=404, bookmark=1)

    def test_original_survives_restart(self):
        edition = self.single_edition()
        read_list = self.post('screenings', screening='morning', edition=edition)['read_list']
        saved = self.capture(edition, position('A', 0), position('A', 1))
        self.draft('change', parent=edition)
        self.edit('change', 'replace', cue='A', at=0, count=2, material='N')
        newer = self.publish('change')
        self.restart()
        original = self.get('original', bookmark=saved['bookmark'])
        self.assertEqual(original, saved)
        self.assertEqual(original['edition'], edition)
        self.assertEqual(original['start'], position('A', 0))
        self.assertEqual(original['end'], position('A', 1))
        self.assertEqual(original['words'], ['看左', '看右'])
        self.assertEqual(self.get('read', read_list=read_list)['edition'], edition)
        self.assertEqual(self.get('read', program='P')['current_edition'], newer)
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=newer),
                         {'kind': 'original', **saved})

    def test_unknown_bookmark(self):
        edition = self.single_edition()
        self.assertEqual(self.get('original', status=404, bookmark=1)['error'], 'bookmark_not_found')
        response = self.post('resume', status=404, bookmark=1, edition=edition)
        self.assertEqual(response['error'], 'bookmark_not_found')

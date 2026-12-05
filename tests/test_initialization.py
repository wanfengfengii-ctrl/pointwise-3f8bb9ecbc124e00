from tests.support import ArchiveHTTPCase, position


class InitializationTests(ArchiveHTTPCase):
    def test_reopen_and_retry(self):
        original = self.single_edition()
        saved = self.capture(original, position('A', 0), position('A', 1))
        issued = self.post('screenings', screening='fixed', edition=original)
        self.draft('changes', parent=original)
        self.move('changes', 'A', 500, 1500)
        self.edit('changes', 'replace', cue='A', at=0, count=1, material='N')
        changed = self.publish('changes')
        self.adopt('changes', 'B', 1500, 1800, material='M')
        self.restart()

        self.assertEqual(self.intake(status=409)['error'], 'duplicate_program')
        replay = [{'track': 'oral', 'materials': [{'material': 'M', 'words': ['错误覆盖']}]}]
        self.assertEqual(self.intake(tracks=replay, status=409)['error'], 'duplicate_program')
        self.assertEqual(self.get('read', program='P'), {'program': 'P', 'current_edition': changed,
                                                        'editions': [original, changed]})
        draft = self.get('preview', draft='changes')
        self.assertEqual(draft['parent_edition'], original)
        self.assertEqual(draft['edit_count'], 3)
        self.assertEqual(draft['cues'][0]['words'], ['停一下', '看右'])
        self.assertEqual(draft['cues'][1]['words'], ['看左', '看右'])
        self.assertEqual(self.post('screenings', screening='fixed'), issued)
        self.assertEqual(self.get('original', bookmark=saved['bookmark']), saved)
        self.adopt('changes', 'C', 1800, 2100)
        third = self.publish('changes')
        new_read = self.get('read', edition=third)
        self.assertEqual(new_read['edit_count'], 4)
        self.assertEqual([cue['cue'] for cue in new_read['cues']], ['A', 'B', 'C'])
        self.assertEqual(new_read['cues'][2]['words'], ['看左', '看右'])
        self.assertEqual([cue['cue'] for cue in self.get('read', edition=changed)['cues']], ['A'])
        persisted = self.get('read', read_list=issued['read_list'])
        self.assertEqual(persisted['edition'], original)
        self.assertEqual(persisted['cues'][0]['words'], ['看左', '看右'])

from tests.support import ArchiveHTTPCase


class ScreeningTests(ArchiveHTTPCase):
    def test_read_list_stays_on_screening_edition(self):
        first = self.single_edition()
        old = self.post('screenings', screening='morning', edition=first)
        before = self.get('read', read_list=old['read_list'])
        self.draft('revision', parent=first)
        self.move('revision', 'A', 500, 1500)
        self.edit('revision', 'replace', cue='A', at=0, count=1, material='N')
        second = self.publish('revision')
        self.assertEqual(self.get('read', read_list=old['read_list']), before)
        self.assertEqual(before['edition'], first)
        self.assertEqual(before['cues'][0]['words'], ['看左', '看右'])
        self.assertEqual(before['range'], {'first_cue': 0, 'end_cue': 1})
        arrived = self.post('screenings', screening='afternoon', edition=second)
        new_read = self.get('read', read_list=arrived['read_list'])
        self.assertEqual(new_read['edition'], second)
        self.assertEqual(new_read['cues'][0]['words'], ['停一下', '看右'])
        self.assertEqual(new_read['cues'][0]['start_ms'], 500)

    def test_rejected_open(self):
        first = self.single_edition()
        rejected = self.post('screenings', status=404, screening='later', edition=first + 1)
        self.assertEqual(rejected['error'], 'edition_not_found')
        self.post('screenings', status=404, screening='later')
        old = self.post('screenings', screening='morning', edition=first)
        self.draft('revision', parent=first)
        self.move('revision', 'A', 100, 1100)
        second = self.publish('revision')
        result = self.post('screenings', status=409, screening='morning', edition=second)
        self.assertEqual(result['error'], 'screening_already_bound')
        self.assertEqual(self.post('screenings', screening='morning'), old)
        self.assertEqual(self.get('read', read_list=old['read_list'])['edition'], first)

    def test_repeat_read_list(self):
        edition = self.single_edition()
        issued = self.post('screenings', screening='show', edition=edition)
        self.assertEqual(self.post('screenings', screening='show', edition=edition), issued)
        self.assertEqual(self.post('screenings', screening='show'), issued)
        self.restart()
        self.assertEqual(self.post('screenings', screening='show'), issued)
        direct = self.get('read', edition=edition)
        self.assertEqual(self.get('read', read_list=issued['read_list'])['cues'], direct['cues'])

    def test_source_on_edition(self):
        first = self.single_edition(material='T')
        original = self.get('read', edition=first, cue='A', word=2)['cue']
        self.assertEqual(original['words'], ['远山'])
        self.assertEqual(original['position'], {'cue': 'A', 'word': 2})
        self.assertEqual(original['sources'][0]['material'], 'T')
        self.assertEqual(original['sources'][0]['material_word'], 2)
        self.draft('split', parent=first)
        self.split('split', 'A', 'A', 'A-tail', 1, 300)
        second = self.publish('split')
        tail = self.get('read', edition=second, cue='A-tail', word=1)['cue']
        self.assertEqual(tail['words'], ['远山'])
        self.assertEqual(tail['position'], {'cue': 'A-tail', 'word': 1})
        self.assertEqual(tail['sources'], original['sources'])
        self.assertEqual(self.get('read', edition=first, cue='A', word=2)['cue'], original)

    def test_read_not_found(self):
        edition = self.single_edition()
        self.assertEqual(self.get('read', status=404, edition=edition + 1)['error'], 'edition_not_found')
        self.assertEqual(self.get('read', status=404, read_list=1)['error'], 'read_list_not_found')
        self.assertEqual(self.get('read', status=404, edition=edition, cue='unknown')['error'], 'cue_not_found')
        self.assertEqual(self.get('read', status=404, edition=edition, cue='A', word=2)['error'],
                         'position_not_found')
        self.get('read', status=400, edition=edition, read_list=1)

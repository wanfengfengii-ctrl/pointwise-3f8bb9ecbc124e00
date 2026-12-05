from tests.support import ArchiveHTTPCase, position, scenario


class ResumeTests(ArchiveHTTPCase):
    def test_second_occurrence_survives_split(self):
        self.intake()
        self.draft()
        self.adopt('D', 'A', 0, 1000)
        self.adopt('D', 'B', 1000, 1800)
        first = self.publish()
        saved = self.capture(first, position('B', 0), position('B', 1))
        bookmark = saved['bookmark']
        self.draft('split', parent=first)
        self.split('split', 'B', 'B1', 'B2', 1, 1400)
        middle = self.publish('split')
        self.draft('move', parent=middle)
        self.move('move', 'B1', 2400, 2800)
        self.move('move', 'B2', 2800, 3200)
        self.edit('move', 'copy', cue='A', target='C', start_ms=1000, end_ms=1800)
        self.edit('move', 'insert', cue='lead', track='oral', material='N', start_ms=2000, end_ms=2100)
        target = self.publish('move')
        self.draft('inserted', parent=target)
        self.move('inserted', 'B2', 3000, 3400)
        self.edit('inserted', 'insert', cue='between', track='oral', material='N', start_ms=2800, end_ms=3000)
        changed = self.publish('inserted')
        self.restart()

        expected = {'kind': 'target', 'bookmark': bookmark, 'edition': target, 'track': 'oral',
                    'start': position('B1', 0), 'end': position('B2', 0)}
        actual = self.post('resume', bookmark=bookmark, edition=target)
        self.assertEqual(actual, expected)
        self.assertEqual(self.post('resume', bookmark=bookmark, edition=changed), {'kind': 'original', **saved})
        self.assertEqual(self.post('resume', bookmark=bookmark, edition=middle), {**expected, 'edition': middle})
        read = self.get('read', edition=target)
        self.assertEqual(read['parent_edition'], middle)
        order = [cue['cue'] for cue in read['cues']]
        self.assertEqual(order, ['A', 'C', 'lead', 'B1', 'B2'])
        boundary_cues = [self.get('read', edition=target, **actual[key])['cue'] for key in ('start', 'end')]
        played = [cue['words'][0] for cue in boundary_cues]
        self.assertEqual(played, ['看左', '看右'])
        self.assertEqual([cue['sources'][0] for cue in boundary_cues], saved['sources'])
        occurrences = [self.get('read', edition=target, cue=cue)['cue']['sources'][0]['occurrence']
                       for cue in ('A', 'C', 'B1')]
        self.assertEqual(len(set(occurrences)), 3)
        scenario('split', {'original': ['B', 0, 1], 'split_ms': 1400,
                           'revised_times': {'B1': [2400, 2800], 'B2': [2800, 3200]},
                           'replacement_at_old_time': 'C'}, expected, actual,
                 {'order': ['A', 'C', 'lead', 'B1', 'B2'], 'played': ['看左', '看右']},
                 {'order': order, 'played': played},
                 ['revision/cue_edits.py', 'revision/occurrences.py', 'release/editions.py',
                  'playback/positions.py', 'bookmark/resume.py'],
                 '手算时序，并用 B 的拆分切点确定两个片各自的本地词位 0。')

    def test_insert_between_original_words_falls_back(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        self.draft('split', parent=first)
        self.split('split', 'A', 'A1', 'A2', 1, 400)
        clean = self.publish('split')
        clean_result = self.post('resume', bookmark=saved['bookmark'], edition=clean)
        self.assertEqual(clean_result, {'kind': 'target', 'bookmark': saved['bookmark'],
                                       'edition': clean, 'track': 'oral',
                                       'start': position('A1', 0), 'end': position('A2', 0)})
        self.draft('inserted', parent=clean)
        self.move('inserted', 'A2', 600, 1200)
        self.edit('inserted', 'insert', cue='pause', track='oral', material='N', start_ms=400, end_ms=600)
        changed = self.publish('inserted')
        expected = {'kind': 'original', **saved}
        actual = self.post('resume', bookmark=saved['bookmark'], edition=changed)
        self.assertEqual(actual, expected)
        self.assertEqual(actual['words'], ['看左', '看右'])
        words = [word for cue in self.get('read', edition=changed)['cues'] for word in cue['words']]
        self.assertEqual(words, ['看左', '停一下', '看右'])
        scenario('insert', {'original': ['看左', '看右'], 'insert': ['停一下'], 'start_ms': 400},
                 {'kind': 'original', 'edition': first, 'words': ['看左', '看右']},
                 {key: actual[key] for key in ('kind', 'edition', 'words')},
                 ['看左', '停一下', '看右'], words,
                 ['revision/cue_edits.py', 'release/editions.py', 'playback/positions.py',
                  'bookmark/resume.py', 'bookmark/history.py'],
                 '从三个时间相接的提示手排词数组，原词之间多一个词。')

    def test_copy_cannot_replace_deleted_occurrence(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        self.draft('copy', parent=first)
        self.edit('copy', 'copy', cue='A', target='clone', start_ms=0, end_ms=1000)
        self.edit('copy', 'delete', cue='A')
        target = self.publish('copy')
        cues = self.get('read', edition=target)['cues']
        self.assertEqual([cue['cue'] for cue in cues], ['clone'])
        self.assertEqual(cues[0]['words'], saved['words'])
        self.assertEqual((cues[0]['start_ms'], cues[0]['end_ms']), (0, 1000))
        self.assertNotEqual(cues[0]['sources'][0]['occurrence'], saved['sources'][0]['occurrence'])
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=target),
                         {'kind': 'original', **saved})

    def test_move_only(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        self.draft('move', parent=first)
        self.move('move', 'A', 500, 1500)
        target = self.publish('move')
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=target),
                         {'kind': 'target', 'bookmark': saved['bookmark'], 'edition': target,
                          'track': 'oral', 'start': position('A', 0), 'end': position('A', 1)})
        cue = self.get('read', edition=target, cue='A')['cue']
        self.assertEqual(cue['sources'], saved['sources'])
        self.assertEqual(cue['start_ms'], 500)

    def test_replaced_word(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        self.draft('replace', parent=first)
        self.edit('replace', 'replace', cue='A', at=1, count=1, material='N')
        target = self.publish('replace')
        cue = self.get('read', edition=target, cue='A')['cue']
        self.assertEqual(cue['words'], ['看左', '停一下'])
        self.assertEqual(cue['sources'][0], saved['sources'][0])
        self.assertNotEqual(cue['sources'][1]['occurrence'], saved['sources'][1]['occurrence'])
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=target),
                         {'kind': 'original', **saved})
        self.draft('same-word', parent=first)
        self.edit('same-word', 'replace', cue='A', at=1, count=1, material='M', from_word=1, to_word=2)
        same = self.publish('same-word')
        self.assertEqual(self.get('read', edition=same, cue='A')['cue']['words'], saved['words'])
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=same),
                         {'kind': 'original', **saved})

    def test_reordered_words(self):
        first = self.single_edition(material='T')
        saved = self.capture(first, position('A', 0), position('A', 2))
        self.draft('reorder', parent=first)
        self.split('reorder', 'A', 'A1', 'tail', 1, 200)
        self.split('reorder', 'tail', 'A2', 'A3', 1, 400)
        self.move('reorder', 'A3', 200, 400)
        self.move('reorder', 'A2', 400, 1000)
        target = self.publish('reorder')
        words = [word for cue in self.get('read', edition=target)['cues'] for word in cue['words']]
        self.assertEqual(words, ['门口', '远山', '抬头'])
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=target),
                         {'kind': 'original', **saved})

    def test_missing_middle_word(self):
        first = self.single_edition(material='T')
        saved = self.capture(first, position('A', 0), position('A', 2))
        self.draft('shorter', parent=first)
        self.edit('shorter', 'delete', cue='A', at=1, count=1)
        target = self.publish('shorter')
        cue = self.get('read', edition=target, cue='A')['cue']
        self.assertEqual(cue['words'], ['门口', '远山'])
        self.assertEqual([source['ordinal'] for source in cue['sources']], [0, 2])
        self.assertEqual(self.post('resume', bookmark=saved['bookmark'], edition=target),
                         {'kind': 'original', **saved})

    def test_cross_program(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        self.intake('other')
        self.assertEqual(self.draft('wrong', parent=first, program='other', status=400)['error'],
                         'cross_program')
        self.draft('other', program='other')
        self.adopt('other', 'A', 0, 1000)
        other = self.publish('other')
        result = self.post('resume', status=400, bookmark=saved['bookmark'], edition=other)
        self.assertEqual(result['error'], 'cross_program')
        self.assertEqual(self.get('original', bookmark=saved['bookmark']), saved)

    def test_unknown_target(self):
        first = self.single_edition()
        saved = self.capture(first, position('A', 0), position('A', 1))
        result = self.post('resume', status=404, bookmark=saved['bookmark'], edition=first + 1)
        self.assertEqual(result['error'], 'edition_not_found')

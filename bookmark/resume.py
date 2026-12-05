from bookmark.history import original_result
from bookmark.saved_store import SavedExcerptStore
from playback.positions import ordered_word_positions
from program.catalog import fields, invalid, row_id
from release.editions import EditionRepository


def resume_excerpt(db, request):
    fields(request, ('bookmark', 'edition'))
    bookmark = row_id(request['bookmark'], 'bookmark')
    target = row_id(request['edition'], 'edition')
    excerpt = SavedExcerptStore(db).get(bookmark)
    edition = EditionRepository(db).get(target)
    if edition.program != excerpt.program:
        raise invalid('Target edition belongs to a different program', 'cross_program')

    original_keys = tuple(token.key for token in excerpt.span.tokens)
    stream = ordered_word_positions(edition, excerpt.track)
    for index, first in enumerate(stream):
        if first.source.key != original_keys[0]:
            continue
        candidate = stream[index:index + len(original_keys)]
        if tuple(position.source.key for position in candidate) == original_keys:
            return {'kind': 'target', 'bookmark': bookmark, 'edition': edition.id,
                    'track': excerpt.track, 'start': first.result(), 'end': candidate[-1].result()}
    return {'kind': 'original', **original_result(bookmark, excerpt)}

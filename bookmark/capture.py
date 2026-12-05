from bookmark.excerpts import freeze_excerpt
from bookmark.history import original_result
from bookmark.saved_store import SavedExcerptStore
from playback.positions import resolve_word_range
from program.catalog import fields, row_id
from release.editions import EditionRepository


def capture_excerpt(db, request):
    fields(request, ('edition', 'start', 'end'))
    edition = EditionRepository(db).get(row_id(request['edition'], 'edition'))
    positions = resolve_word_range(edition, request['start'], request['end'])
    excerpt = freeze_excerpt(edition, positions)
    bookmark = SavedExcerptStore(db).add(excerpt)
    return original_result(bookmark, excerpt)

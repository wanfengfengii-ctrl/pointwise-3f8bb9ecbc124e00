from bookmark.saved_store import SavedExcerptStore
from program.catalog import row_id


def original_result(bookmark, excerpt):
    return {'bookmark': bookmark, **excerpt.result()}


def get_original(db, bookmark):
    bookmark = row_id(bookmark, 'bookmark')
    return original_result(bookmark, SavedExcerptStore(db).get(bookmark))

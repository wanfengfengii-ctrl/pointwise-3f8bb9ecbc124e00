from program.catalog import ArchiveError, fields, identifier
from release.editions import EditionRepository
from release.preview import build_preview
from revision.drafts import DraftRepository


def publish_draft(db, request):
    fields(request, ('draft',))
    draft = DraftRepository(db).get(identifier(request['draft'], 'draft'))
    preview = build_preview(draft)
    if not preview.ordered:
        raise ArchiveError(422, 'empty_edition', 'An edition requires at least one cue',
                           preview=preview.result())
    if preview.timing.overlaps:
        raise ArchiveError(422, 'overlapping_cues', 'Oral cues overlap on the same track',
                           preview=preview.result())
    repository = EditionRepository(db)
    edition = repository.freeze(draft.program, draft.parent_edition, draft.id,
                                draft.edit_count, preview.ordered)
    return edition.result()

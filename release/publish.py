from program.catalog import ArchiveError, fields, identifier
from release.cued import require_program_unsettled
from release.editions import EditionRepository
from release.preview import build_preview
from revision.drafts import DraftRepository


def publish_draft(db, request):
    fields(request, ('draft',))
    draft = DraftRepository(db).get(identifier(request['draft'], 'draft'))
    # 同节目凭现场发行结果未明时，普通发行让到 202，待核结束再裁决先后。
    require_program_unsettled(db, draft.program)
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

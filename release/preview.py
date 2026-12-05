from dataclasses import dataclass

from program.catalog import identifier
from release.overlaps import TimingReport, analyze_timing
from release.play_order import ordered_cues
from revision.cue_edits import Cue
from revision.drafts import Draft, DraftRepository


@dataclass(frozen=True)
class Preview:
    draft: Draft
    ordered: tuple[Cue, ...]
    timing: TimingReport

    def result(self):
        return {**self.draft.identity(), 'cues': [cue.result() for cue in self.ordered],
                **self.timing.result()}


def build_preview(draft):
    ordered = ordered_cues(draft.cues)
    return Preview(draft, ordered, analyze_timing(ordered))


def preview_draft(db, draft_id):
    draft = DraftRepository(db).get(identifier(draft_id, 'draft'))
    return build_preview(draft).result()

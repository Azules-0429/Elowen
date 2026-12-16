"""Application navigation use case for persisted multimedia results."""

from elowen.domain.contracts import MediaNavigationResolution, MediaNavigationTarget
from elowen.infrastructure.repositories.multimedia_repository import MultimediaRepository


class MultimediaNavigationService:
    def __init__(self, db_path, repository=None):
        self.repository = repository or MultimediaRepository(db_path)

    def resolve(self, *, case_id, analysis_id, intelligence_run_id, attachment_id):
        row = self.repository.find_navigation_record(case_id=case_id, analysis_id=analysis_id,
            intelligence_run_id=intelligence_run_id, attachment_id=attachment_id)
        if not row:
            return MediaNavigationResolution(None, "NOT_IN_SELECTED_RUN")
        if (row["attachment_analysis_id"] != analysis_id or
                row["analysis_evidence_id"] != row["run_evidence_id"]):
            return MediaNavigationResolution(None, "CONTEXT_MISMATCH")
        target = MediaNavigationTarget(case_id=row["case_id"],
            evidence_id=row["analysis_evidence_id"], work_copy_id=row["analysis_work_copy_id"],
            analysis_id=row["analysis_id"], intelligence_run_id=row["intelligence_run_id"],
            attachment_id=row["attachment_id"], media_type=row["media_type"],
            content_status=row["content_status"], availability=row["availability"],
            sha256=row["sha256"])
        return MediaNavigationResolution(target, "READY" if target.ready else "CONTENT_UNAVAILABLE")

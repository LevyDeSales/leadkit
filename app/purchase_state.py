"""Avisos de mudança para o coletor após o commit da ficha vinculada."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app import purchase_invitation
from app.models import Job, Submission

CANAL = "leadkit_ficha_rss"


def _notify(session: Session, account_id: int, order_id: int) -> None:
    session.execute(sa.select(sa.func.pg_notify(CANAL, f"{account_id}:{order_id}")))


def notify_order(
    session: Session, form_slug: str, account_id: int | None, order_id: int | None
) -> None:
    if (
        form_slug == purchase_invitation.PILOT_FORM_SLUG
        and account_id is not None
        and order_id is not None
    ):
        _notify(session, account_id, order_id)


def notify_submission(session: Session, submission: Submission) -> None:
    notify_order(
        session, submission.form_slug, submission.purchase_account_id, submission.purchase_order_id
    )


def notify_job(session: Session, job_id: UUID) -> None:
    purchase = session.execute(
        sa.select(Submission.purchase_account_id, Submission.purchase_order_id)
        .join(Job, Job.submission_id == Submission.id)
        .where(
            Job.id == job_id,
            Submission.form_slug == purchase_invitation.PILOT_FORM_SLUG,
            Submission.purchase_account_id.is_not(None),
            Submission.purchase_order_id.is_not(None),
        )
    ).one_or_none()
    if purchase is not None:
        _notify(session, *purchase)

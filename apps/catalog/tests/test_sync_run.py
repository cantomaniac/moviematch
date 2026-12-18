import datetime

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import SyncRun

pytestmark = pytest.mark.django_db

Kind, Status = SyncRun.Kind, SyncRun.Status


def finished_run(**extra):
    start = timezone.now() - datetime.timedelta(minutes=5)
    defaults = {
        "kind": Kind.CHANGES,
        "status": Status.SUCCESS,
        "started_at": start,
        "finished_at": start + datetime.timedelta(seconds=90),
    }
    return SyncRun.objects.create(**defaults | extra)


def test_new_run_starts_as_running_with_empty_stats():
    run = SyncRun.objects.create(kind=Kind.GENRES)

    assert run.status == Status.RUNNING
    assert run.finished_at is None
    assert run.stats == {}
    assert run.duration is None


def test_finished_run_keeps_stats_and_duration():
    run = finished_run(stats={"created": 12, "updated": 340, "failed": 1})
    run.refresh_from_db()

    assert run.stats == {"created": 12, "updated": 340, "failed": 1}
    assert run.duration == datetime.timedelta(seconds=90)


def test_latest_run_comes_first():
    older = finished_run(started_at=timezone.now() - datetime.timedelta(days=1))
    newer = finished_run()

    assert list(SyncRun.objects.all()) == [newer, older]
    assert SyncRun.objects.latest() == newer


def test_str_names_kind_and_status():
    run = finished_run(kind=Kind.INITIAL, status=Status.FAILED)

    assert str(run).startswith("Initial import sync, ")
    assert str(run).endswith("(failed)")


@pytest.mark.parametrize(
    ("field", "value"), [("kind", "movies"), ("status", "cancelled")]
)
def test_kind_and_status_must_be_known(field, value):
    with pytest.raises(IntegrityError), transaction.atomic():
        finished_run(**{field: value})


@pytest.mark.parametrize("status", [Status.SUCCESS, Status.FAILED])
def test_finished_run_needs_finished_at(status):
    with pytest.raises(IntegrityError), transaction.atomic():
        finished_run(status=status, finished_at=None)


def test_running_run_cannot_have_finished_at():
    with pytest.raises(IntegrityError), transaction.atomic():
        finished_run(status=Status.RUNNING)


def test_finished_at_cannot_be_before_started_at():
    start = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        finished_run(
            started_at=start, finished_at=start - datetime.timedelta(seconds=1)
        )


def test_admin_lists_runs_but_cannot_add_or_edit(admin_client):
    run = finished_run(error="TMDB returned 503")

    changelist = admin_client.get(reverse("admin:catalog_syncrun_changelist"))
    detail = admin_client.get(reverse("admin:catalog_syncrun_change", args=[run.pk]))
    add = admin_client.get(reverse("admin:catalog_syncrun_add"))

    assert changelist.status_code == 200
    # Without change permission the page is a read-only view.
    assert detail.status_code == 200
    assert "TMDB returned 503" in detail.content.decode()
    assert add.status_code == 403

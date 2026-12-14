"""Carry the request ID from the web process into Celery tasks.

When a task is queued during a request, the ID goes into the message headers.
The worker binds it before running the task, so the task's log lines share
the request's ID. Connected in CoreConfig.ready().
"""

from typing import Any

import structlog
from celery import Task
from celery.signals import before_task_publish, task_postrun, task_prerun

REQUEST_ID_KEY = "request_id"


@before_task_publish.connect
def add_request_id_to_headers(headers: dict[str, Any], **kwargs: Any) -> None:
    request_id = structlog.contextvars.get_contextvars().get(REQUEST_ID_KEY)
    if request_id:
        headers[REQUEST_ID_KEY] = request_id


@task_prerun.connect
def bind_task_context(task_id: str, task: Task, **kwargs: Any) -> None:
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(task_id=task_id, task_name=task.name)
    request_id = getattr(task.request, REQUEST_ID_KEY, None)
    if request_id:
        structlog.contextvars.bind_contextvars(request_id=request_id)


@task_postrun.connect
def clear_task_context(**kwargs: Any) -> None:
    structlog.contextvars.clear_contextvars()

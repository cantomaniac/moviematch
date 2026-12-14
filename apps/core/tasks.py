import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task
def ping() -> str:
    """Debug task: proves the worker receives and runs tasks."""
    logger.info("ping task ran")
    return "pong"

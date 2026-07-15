"""Celery app for chanmama scraping — single-concurrency queue.

Start worker:
    celery -A tasks.celery_app worker -Q chanmama -P solo --concurrency=1 -l info
"""

from celery import Celery

from config.settings import settings

app = Celery(
    "shuju2",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["tasks.scrape_tasks", "tasks.douyin_search_tasks"],
)

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_soft_time_limit=300,
    task_time_limit=360,
    task_default_queue="chanmama",
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1,
)

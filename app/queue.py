"""Redis + RQ job queue. With QUEUE_ASYNC=false, jobs run inline (tests)."""

from functools import lru_cache

from redis import Redis
from rq import Queue, Retry

from app.config import get_settings


@lru_cache
def get_queue() -> Queue:
    s = get_settings()
    if not s.queue_async:
        from fakeredis import FakeRedis

        return Queue("default", connection=FakeRedis(), is_async=False)
    return Queue("default", connection=Redis.from_url(s.redis_url))


def enqueue(func, *args, retry: bool = False):
    """Enqueue a job; retried jobs back off at 5s, 15s, 60s."""
    kwargs = {"retry": Retry(max=3, interval=[5, 15, 60])} if retry else {}
    return get_queue().enqueue(func, *args, job_timeout=300, **kwargs)

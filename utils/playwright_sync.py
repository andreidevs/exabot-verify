"""Выполнение блокирующего Playwright Sync API вне активного цикла asyncio.

Playwright Sync API отказывается запускаться, если в текущем потоке запущен
или привязан цикл событий asyncio. Модуль запускает код в отдельном рабочем
потоке при активном цикле и безопасно сбрасывает неактивный цикл потока.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Callable, Iterator, Optional, TypeVar

T = TypeVar("T")


def _get_thread_event_loop() -> Optional[asyncio.AbstractEventLoop]:
    """Вернуть цикл текущего потока без создания нового и без DeprecationWarning."""
    try:
        policy = asyncio.get_event_loop_policy()
        local = getattr(policy, "_local", None)
        return getattr(local, "_loop", None)
    except Exception:
        return None


def clear_thread_event_loop() -> Optional[asyncio.AbstractEventLoop]:
    """Сбросить неактивный цикл событий текущего потока и вернуть предыдущий.

    Если в потоке уже работает активный цикл asyncio, он не изменяется и
    возвращается вызывающему коду.
    """
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is not None:
        return running

    previous = _get_thread_event_loop()
    if previous is not None:
        try:
            asyncio.set_event_loop(None)
        except Exception:
            pass
    return previous


@contextmanager
def without_thread_event_loop() -> Iterator[None]:
    """Временно убрать неактивный цикл потока на время вызова Playwright Sync API."""
    previous = clear_thread_event_loop()
    try:
        yield
    finally:
        # Восстанавливаем прежний цикл, только если он не запущен и не закрыт.
        if previous is not None:
            try:
                is_running = previous.is_running()
                is_closed = previous.is_closed()
            except Exception:
                is_running = True
                is_closed = True
            if not is_running and not is_closed:
                try:
                    asyncio.set_event_loop(previous)
                except Exception:
                    pass


def run_blocking(func: Callable[[], T]) -> T:
    """Выполнить ``func`` в текущем потоке или в отдельном воркере, если цикл запущен."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        with without_thread_event_loop():
            return func()

    def _worker() -> T:
        clear_thread_event_loop()
        return func()

    with ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="playwright-sync"
    ) as pool:
        return pool.submit(_worker).result()

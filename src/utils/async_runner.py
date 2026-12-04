import asyncio
import threading
from collections.abc import Coroutine
from typing import Any, Self, TypeVar

T = TypeVar("T")


class AsyncRunner:
    """Постоянный event loop в фоновом потоке для вызова async-кода из sync-кода.

    Нужен, чтобы синхронные обработчики Flask могли пользоваться async-клиентом
    solana-py. Все корутины выполняются на одном и том же loop, поэтому
    соединения, блокировки и лимитеры живут между вызовами. Не используйте
    asyncio.run() на каждый запрос: он создаёт новый loop и ломает всё это.
    """

    SHUTDOWN_TIMEOUT_SEC = 5.0

    def __init__(self, name: str = "async-runner") -> None:
        self._loop = asyncio.new_event_loop()
        self._closed = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run_loop, name=name, daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T:
        """Выполнить корутину на фоновом loop и дождаться результата.

        Исключения из корутины пробрасываются как есть. При превышении timeout
        корутина отменяется и бросается TimeoutError.
        """
        if threading.current_thread() is self._thread:
            coro.close()
            raise RuntimeError(
                "AsyncRunner.run() нельзя вызывать из его собственного потока: "
                "используйте await"
            )

        with self._lock:
            if self._closed:
                coro.close()
                raise RuntimeError("AsyncRunner закрыт")
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)

        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise

    def close(self) -> None:
        """Отменить незавершённые задачи и остановить поток. Повторный вызов безопасен."""
        with self._lock:
            if self._closed:
                return
            self._closed = True

        try:
            asyncio.run_coroutine_threadsafe(self._cancel_all(), self._loop).result(
                self.SHUTDOWN_TIMEOUT_SEC
            )
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(self.SHUTDOWN_TIMEOUT_SEC)
            if not self._thread.is_alive():
                self._loop.close()

    async def _cancel_all(self) -> None:
        current = asyncio.current_task()
        tasks = [task for task in asyncio.all_tasks() if task is not current]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._loop.shutdown_asyncgens()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

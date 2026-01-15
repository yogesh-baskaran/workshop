import asyncio
import threading
import time
from typing import Callable, Optional, Dict
from datetime import datetime, timedelta
from enum import Enum


class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Task:
    def __init__(self, task_id: str, func: Callable, delay: float, args=None, kwargs=None, time_func: Callable = None):
        self.task_id = task_id
        self.func = func
        self.delay = delay
        self.args = args or ()
        self.kwargs = kwargs or {}
        self.status = TaskStatus.PENDING
        self.time_func = time_func or time.time
        self.scheduled_time = self.time_func() + delay
        self.result = None
        self.exception = None

    def is_ready(self) -> bool:
        return self.time_func() >= self.scheduled_time

    def execute(self):
        try:
            self.status = TaskStatus.RUNNING
            self.result = self.func(*self.args, **self.kwargs)
            self.status = TaskStatus.COMPLETED
        except Exception as e:
            self.exception = e
            self.status = TaskStatus.FAILED
            raise


class EventDrivenScheduler:
    def __init__(self, max_workers: int = 4, time_func: Callable = None):
        self.max_workers = max_workers
        self.time_func = time_func or time.time
        self.tasks: Dict[str, Task] = {}
        self.lock = threading.RLock()
        self._running = False
        self._executor_thread = None
        self._dispatch_queue = asyncio.Queue()

    def schedule_task(self, task_id: str, func: Callable, delay: float, args=None, kwargs=None) -> Task:
        """Schedule a task with validation of scheduling parameters."""
        if delay < 0:
            raise ValueError(f"Delay cannot be negative: {delay}")
        if task_id in self.tasks:
            raise ValueError(f"Task {task_id} already exists")

        with self.lock:
            task = Task(task_id, func, delay, args, kwargs, time_func=self.time_func)
            self.tasks[task_id] = task
            return task

    def cancel_task(self, task_id: str) -> bool:
        """Cancel a pending task. Returns True if cancelled, False if not found or already running."""
        with self.lock:
            if task_id not in self.tasks:
                return False
            task = self.tasks[task_id]
            if task.status in (TaskStatus.RUNNING, TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.FAILED):
                return False
            task.status = TaskStatus.CANCELLED
            return True

    def get_task_status(self, task_id: str) -> Optional[TaskStatus]:
        """Get the current status of a task."""
        with self.lock:
            return self.tasks.get(task_id).status if task_id in self.tasks else None

    def _dispatch_worker(self):
        """Worker thread that dispatches ready tasks."""
        while self._running:
            ready_tasks = []
            
            with self.lock:
                ready_tasks = [
                    task for task in self.tasks.values()
                    if task.status == TaskStatus.PENDING and task.is_ready()
                ]

            for task in ready_tasks:
                with self.lock:
                    if task.status == TaskStatus.PENDING:
                        try:
                            task.execute()
                        except Exception:
                            pass

            time.sleep(0.001)

    def start(self):
        """Start the scheduler."""
        with self.lock:
            if self._running:
                return
            self._running = True
            self._executor_thread = threading.Thread(target=self._dispatch_worker, daemon=True)
            self._executor_thread.start()

    def stop(self):
        """Stop the scheduler."""
        with self.lock:
            self._running = False
        if self._executor_thread:
            self._executor_thread.join(timeout=2)

    def get_pending_count(self) -> int:
        """Get count of pending tasks."""
        with self.lock:
            return sum(1 for task in self.tasks.values() if task.status == TaskStatus.PENDING)

    def get_completed_count(self) -> int:
        """Get count of completed tasks."""
        with self.lock:
            return sum(1 for task in self.tasks.values() if task.status == TaskStatus.COMPLETED)

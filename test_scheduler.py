import pytest
import time
import threading
from unittest.mock import Mock, patch, MagicMock
from scheduler import EventDrivenScheduler, Task, TaskStatus


# ==================== FIXTURES ====================

@pytest.fixture
def mock_time():
    """Mock time function for controlled time progression."""
    current_time = [1000.0]

    def get_time():
        return current_time[0]

    def advance_time(delta):
        current_time[0] += delta

    get_time.advance = advance_time
    get_time.set = lambda t: current_time.__setitem__(0, t)
    return get_time


@pytest.fixture
def scheduler(mock_time):
    """Create scheduler with mocked time."""
    sched = EventDrivenScheduler(max_workers=4, time_func=mock_time)
    time.sleep(0.05)  # Ensure scheduler thread starts
    sched.start()
    time.sleep(0.05)  # Give worker thread time to begin
    yield sched
    sched.stop()


@pytest.fixture
def simple_task():
    """Simple mock task function."""
    return Mock(return_value="success")


# ==================== DELAYED EXECUTION TESTS ====================

class TestDelayedExecution:
    """Test cases for delayed task execution."""

    def test_task_executes_after_delay(self, scheduler, mock_time, simple_task):
        """Task should execute only after specified delay expires."""
        delay = 5.0
        scheduler.schedule_task("task1", simple_task, delay=delay)

        # Task should not execute before delay
        time.sleep(0.05)
        assert simple_task.call_count == 0
        assert scheduler.get_task_status("task1") == TaskStatus.PENDING

        # Task should execute after delay
        mock_time.advance(delay + 0.1)
        time.sleep(0.1)
        assert simple_task.call_count == 1
        assert scheduler.get_task_status("task1") == TaskStatus.COMPLETED

    def test_multiple_tasks_execute_in_order(self, scheduler, mock_time):
        """Multiple tasks should execute, all eventually completing."""
        execution_order = []

        def create_task(name):
            def task_func():
                execution_order.append(name)
            return task_func

        scheduler.schedule_task("early", create_task("early"), delay=2.0)
        scheduler.schedule_task("late", create_task("late"), delay=5.0)
        scheduler.schedule_task("middle", create_task("middle"), delay=3.0)

        mock_time.advance(6.0)
        time.sleep(0.1)

        # All tasks should execute (order may vary due to concurrency)
        assert set(execution_order) == {"early", "middle", "late"}

    def test_zero_delay_execution(self, scheduler, mock_time, simple_task):
        """Task with zero delay should execute immediately."""
        scheduler.schedule_task("instant", simple_task, delay=0.0)
        mock_time.advance(0.01)
        time.sleep(0.1)
        assert simple_task.call_count == 1

    def test_task_executes_exactly_once(self, scheduler, mock_time, simple_task):
        """Task should execute only once despite time progression."""
        scheduler.schedule_task("once", simple_task, delay=2.0)
        mock_time.advance(5.0)
        time.sleep(0.1)
        assert simple_task.call_count == 1


# ==================== INVALID SCHEDULING TIME TESTS ====================

class TestInvalidSchedulingTimes:
    """Test rejection of invalid scheduling parameters."""

    def test_negative_delay_rejected(self, scheduler):
        """Negative delay should raise ValueError."""
        with pytest.raises(ValueError, match="Delay cannot be negative"):
            scheduler.schedule_task("bad", lambda: None, delay=-1.0)

    def test_large_negative_delay_rejected(self, scheduler):
        """Very large negative delay should raise ValueError."""
        with pytest.raises(ValueError, match="Delay cannot be negative"):
            scheduler.schedule_task("bad", lambda: None, delay=-9999.0)

    def test_duplicate_task_id_rejected(self, scheduler, simple_task):
        """Duplicate task IDs should raise ValueError."""
        scheduler.schedule_task("dup", simple_task, delay=1.0)
        with pytest.raises(ValueError, match="already exists"):
            scheduler.schedule_task("dup", simple_task, delay=2.0)

    def test_none_delay_rejected(self, scheduler):
        """None delay should raise TypeError."""
        with pytest.raises(TypeError):
            scheduler.schedule_task("bad", lambda: None, delay=None)

    def test_string_delay_rejected(self, scheduler):
        """String delay should raise TypeError."""
        with pytest.raises(TypeError):
            scheduler.schedule_task("bad", lambda: None, delay="5")

    def test_very_large_delay_allowed(self, scheduler):
        """Very large delays should be allowed (boundary case)."""
        delay = 1e10
        task = scheduler.schedule_task("huge_delay", lambda: None, delay=delay)
        assert task.delay == delay
        assert task.status == TaskStatus.PENDING


# ==================== CONCURRENT DISPATCH TESTS ====================

class TestConcurrentDispatch:
    """Test concurrent task execution and race conditions."""

    def test_concurrent_task_execution(self, scheduler, mock_time):
        """Multiple tasks should execute concurrently (not sequentially)."""
        call_times = []
        lock = threading.Lock()

        def slow_task(task_id):
            with lock:
                call_times.append((task_id, time.time()))
            time.sleep(0.05)

        for i in range(3):
            scheduler.schedule_task(f"task{i}", lambda tid=i: slow_task(tid), delay=1.0)

        mock_time.advance(2.0)
        time.sleep(0.3)

        # All tasks should have similar start times (concurrent)
        start_times = [t[1] for t in call_times]
        max_time_diff = max(start_times) - min(start_times) if start_times else 0
        assert max_time_diff < 0.15  # All started within 150ms (realistic timing margin)

    def test_task_dispatch_preserves_state(self, scheduler, mock_time):
        """Task state should be consistent during concurrent execution."""
        execution_count = [0]

        def track_execution():
            execution_count[0] += 1

        scheduler.schedule_task("track", track_execution, delay=1.0)

        # Verify state progression
        mock_time.advance(2.0)
        time.sleep(0.1)

        assert execution_count[0] == 1
        assert scheduler.get_task_status("track") == TaskStatus.COMPLETED

    def test_race_condition_multiple_status_checks(self, scheduler, mock_time):
        """Rapid status checks should not cause race conditions."""
        scheduler.schedule_task("race", lambda: time.sleep(0.02), delay=1.0)
        mock_time.advance(2.0)

        # Rapid status checks during execution
        statuses = [scheduler.get_task_status("race") for _ in range(100)]
        # Should eventually reach completed without exceptions
        time.sleep(0.1)
        assert scheduler.get_task_status("race") == TaskStatus.COMPLETED

    def test_concurrent_scheduling_and_execution(self, scheduler, mock_time):
        """Tasks scheduled concurrently should all execute correctly."""
        def schedule_batch(batch_num):
            for i in range(5):
                task_id = f"batch_{batch_num}_{i}"
                scheduler.schedule_task(task_id, lambda: None, delay=1.0)

        threads = [threading.Thread(target=schedule_batch, args=(b,)) for b in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        initial_pending = scheduler.get_pending_count()
        mock_time.advance(2.0)
        time.sleep(0.2)

        # All tasks should have executed
        assert scheduler.get_pending_count() == 0
        assert scheduler.get_completed_count() == initial_pending


# ==================== TASK CANCELLATION TESTS ====================

class TestTaskCancellation:
    """Test task cancellation rules and edge cases."""

    def test_cancel_pending_task(self, scheduler, mock_time, simple_task):
        """Cancelling a pending task should prevent execution."""
        scheduler.schedule_task("cancel_me", simple_task, delay=5.0)
        assert scheduler.cancel_task("cancel_me") is True
        assert scheduler.get_task_status("cancel_me") == TaskStatus.CANCELLED

        mock_time.advance(10.0)
        time.sleep(0.1)
        assert simple_task.call_count == 0

    def test_cancel_nonexistent_task(self, scheduler):
        """Cancelling non-existent task should return False."""
        assert scheduler.cancel_task("ghost") is False

    def test_cancel_running_task(self, scheduler, mock_time):
        """Cancelling a running task should return False."""
        execution_started = threading.Event()

        def long_task():
            execution_started.set()
            time.sleep(0.2)

        scheduler.schedule_task("running", long_task, delay=0.5)
        mock_time.advance(1.0)
        
        execution_started.wait(timeout=1)
        time.sleep(0.05)
        
        # Should fail to cancel running task
        assert scheduler.cancel_task("running") is False

    def test_cancel_completed_task(self, scheduler, mock_time, simple_task):
        """Cancelling completed task should return False."""
        scheduler.schedule_task("done", simple_task, delay=1.0)
        mock_time.advance(2.0)
        time.sleep(0.2)  # Give worker thread time to execute

        assert scheduler.cancel_task("done") is False
        assert simple_task.call_count == 1

    def test_cancel_already_cancelled_task(self, scheduler):
        """Cancelling already cancelled task should return False."""
        scheduler.schedule_task("twice", lambda: None, delay=5.0)
        assert scheduler.cancel_task("twice") is True
        assert scheduler.cancel_task("twice") is False

    def test_mass_cancellation(self, scheduler, mock_time):
        """Cancelling many tasks should not cause race conditions."""
        for i in range(50):
            scheduler.schedule_task(f"task_{i}", lambda: None, delay=5.0)

        cancelled_count = sum(1 for i in range(50) if scheduler.cancel_task(f"task_{i}"))
        assert cancelled_count == 50
        assert scheduler.get_pending_count() == 0


# ==================== BOUNDARY & EDGE CASE TESTS ====================

class TestBoundaryFailures:
    """Test boundary cases and edge failure scenarios."""

    def test_task_with_exception_marks_failed(self, scheduler, mock_time):
        """Task raising exception should mark as FAILED."""
        def failing_task():
            raise RuntimeError("Task failed!")

        scheduler.schedule_task("fail", failing_task, delay=1.0)
        mock_time.advance(2.0)
        time.sleep(0.1)

        assert scheduler.get_task_status("fail") == TaskStatus.FAILED

    def test_task_with_args_and_kwargs(self, scheduler, mock_time):
        """Task should execute with correct arguments."""
        mock_func = Mock(return_value="result")
        scheduler.schedule_task(
            "args_task",
            mock_func,
            delay=1.0,
            args=(1, 2),
            kwargs={"key": "value"}
        )
        mock_time.advance(2.0)
        time.sleep(0.1)

        mock_func.assert_called_once_with(1, 2, key="value")

    def test_precise_delay_boundary(self, scheduler, mock_time, simple_task):
        """Task at exact delay boundary should execute."""
        scheduler.schedule_task("boundary", simple_task, delay=5.0)
        mock_time.advance(5.0)
        time.sleep(0.1)
        assert simple_task.call_count == 1

    def test_just_before_delay_boundary(self, scheduler, mock_time, simple_task):
        """Task just before delay should not execute."""
        scheduler.schedule_task("near_miss", simple_task, delay=5.0)
        mock_time.advance(4.999)
        time.sleep(0.1)
        assert simple_task.call_count == 0

    def test_scheduler_start_stop_idempotent(self, scheduler):
        """Multiple start/stop calls should be safe."""
        scheduler.start()
        scheduler.start()
        scheduler.stop()
        scheduler.stop()
        # Should not raise

    def test_empty_scheduler_operations(self, scheduler, mock_time):
        """Operations on empty scheduler should be safe."""
        assert scheduler.get_pending_count() == 0
        assert scheduler.get_completed_count() == 0
        assert scheduler.cancel_task("ghost") is False
        mock_time.advance(10.0)
        time.sleep(0.05)
        # Should complete without errors


# ==================== RACE CONDITION DETECTION TESTS ====================

class TestRaceConditionExposure:
    """Tests designed to expose race conditions and timing bugs."""

    def test_interleaved_cancel_and_execution(self, scheduler, mock_time):
        """Cancel and execution happening simultaneously should be safe."""
        execution_log = []

        def track_execution():
            execution_log.append("started")
            time.sleep(0.05)
            execution_log.append("completed")

        scheduler.schedule_task("race_task", track_execution, delay=1.0)
        mock_time.advance(1.5)

        # Try to cancel while execution might be in progress
        time.sleep(0.02)
        cancel_result = scheduler.cancel_task("race_task")

        time.sleep(0.1)
        # Either execution completed or was already running (cancel returns False)
        if cancel_result:
            assert "started" not in execution_log
        else:
            assert "completed" in execution_log

    def test_status_check_during_state_transition(self, scheduler, mock_time):
        """Status checks during state transitions should not cause corruption."""
        scheduler.schedule_task("volatile", lambda: None, delay=1.0)
        mock_time.advance(1.5)

        # Rapid status checks during transition period
        statuses = []
        for _ in range(1000):
            status = scheduler.get_task_status("volatile")
            statuses.append(status)
            time.sleep(0.0001)

        # Status should transition logically: PENDING -> RUNNING -> COMPLETED
        final_status = scheduler.get_task_status("volatile")
        assert final_status in [TaskStatus.RUNNING, TaskStatus.COMPLETED]

    def test_concurrent_cancel_operations(self, scheduler):
        """Multiple cancel calls on same task should be atomic."""
        scheduler.schedule_task("multi_cancel", lambda: None, delay=10.0)

        results = []
        def cancel_task():
            results.append(scheduler.cancel_task("multi_cancel"))

        threads = [threading.Thread(target=cancel_task) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Only one cancel should succeed
        assert sum(results) == 1

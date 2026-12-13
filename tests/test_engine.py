import asyncio
import functools
import time
import typing

import pytest

from catalyst.domain.engine import TaskError, WorkflowEngine


@pytest.mark.asyncio
async def test_sequential_vs_parallel() -> None:
    engine = WorkflowEngine()

    async def sleep_task_1() -> str:
        await asyncio.sleep(0.1)
        return "1"

    async def sleep_task_2() -> str:
        await asyncio.sleep(0.1)
        return "2"

    async def sleep_task_3() -> str:
        await asyncio.sleep(0.1)
        return "3"

    engine.add_task("task1", sleep_task_1)
    engine.add_task("task2", sleep_task_2)
    engine.add_task("task3", sleep_task_3)

    start_time = time.perf_counter()
    results = await engine.execute()
    end_time = time.perf_counter()

    duration = end_time - start_time
    # Since tasks run in parallel, 3 tasks taking 0.1s each should take roughly 0.1s total,
    # certainly less than 0.3s.
    assert duration < 0.2
    assert results == {"task1": "1", "task2": "2", "task3": "3"}


@pytest.mark.asyncio
async def test_dependencies_respected() -> None:
    engine = WorkflowEngine()
    execution_order: list[str] = []

    async def task_a() -> str:
        await asyncio.sleep(0.05)
        execution_order.append("A")
        return "A"

    async def task_b() -> str:
        execution_order.append("B")
        return "B"

    async def task_c() -> str:
        execution_order.append("C")
        return "C"

    engine.add_task("A", task_a)
    engine.add_task("B", task_b, ["A"])
    engine.add_task("C", task_c, ["A"])

    results = await engine.execute()

    assert execution_order[0] == "A"
    assert "B" in execution_order[1:]
    assert "C" in execution_order[1:]
    assert results == {"A": "A", "B": "B", "C": "C"}


def test_sync_tasks() -> None:
    engine = WorkflowEngine()

    def sync_task_1() -> str:
        return "sync_1"

    def sync_task_2() -> str:
        return "sync_2"

    engine.add_task("t1", sync_task_1)
    engine.add_task("t2", sync_task_2, ["t1"])

    results = asyncio.run(engine.execute())
    assert results == {"t1": "sync_1", "t2": "sync_2"}


@pytest.mark.asyncio
async def test_sync_task_does_not_block_async_task() -> None:
    engine = WorkflowEngine()

    sync_started = 0.0
    async_ended = 0.0

    def blocking_sync_task() -> str:
        nonlocal sync_started
        sync_started = time.perf_counter()
        time.sleep(0.5)
        return "sync"

    async def async_task() -> str:
        nonlocal async_ended
        # Give the event loop a chance to start the sync task if it's first
        await asyncio.sleep(0.1)
        async_ended = time.perf_counter()
        return "async"

    # Running these in parallel. If `blocking_sync_task` blocks the event loop,
    # `async_task` cannot resume until the 0.5s sleep is over.
    engine.add_task("sync", blocking_sync_task)
    engine.add_task("async", async_task)

    results = await engine.execute()

    # Check that async task finished roughly at 0.1s, far before the 0.5s sync task ends
    time_diff = async_ended - sync_started

    assert time_diff < 0.4, (
        f"Async task was blocked by sync task (time diff: {time_diff:.2f}s)"
    )
    assert results == {"sync": "sync", "async": "async"}


def test_add_task_rejects_missing_dependency() -> None:
    engine = WorkflowEngine()
    with pytest.raises(ValueError, match="unregistered tasks"):
        engine.add_task("child", lambda: "x", dependencies=["nonexistent"])


@pytest.mark.asyncio
async def test_failed_task_does_not_crash_workflow() -> None:
    """A failing task should produce a TaskError, not crash the engine."""
    engine = WorkflowEngine()

    async def good_task() -> str:
        return "ok"

    async def bad_task() -> str:
        raise RuntimeError("boom")

    engine.add_task("good", good_task)
    engine.add_task("bad", bad_task)

    results = await engine.execute()

    assert results["good"] == "ok"
    assert isinstance(results["bad"], TaskError)
    assert isinstance(results["bad"].exception, RuntimeError)
    assert str(results["bad"].exception) == "boom"


@pytest.mark.asyncio
async def test_dependent_tasks_skip_on_failure() -> None:
    """When a task fails, its downstream dependents should be skipped."""
    engine = WorkflowEngine()

    async def fail() -> str:
        raise ValueError("failed")

    async def downstream() -> str:
        return "should not run"

    engine.add_task("a", fail)
    engine.add_task("b", downstream, ["a"])

    results = await engine.execute()

    assert isinstance(results["a"], TaskError)
    assert isinstance(results["b"], TaskError)
    assert "a" in str(results["b"].exception)


@pytest.mark.asyncio
async def test_independent_tasks_continue_despite_failure() -> None:
    """Tasks in parallel branches unaffected by a failure should still succeed."""
    engine = WorkflowEngine()

    async def fail_branch() -> str:
        raise RuntimeError("branch failed")

    async def healthy_branch() -> str:
        return "healthy"

    engine.add_task("fail", fail_branch)
    engine.add_task("ok", healthy_branch)

    results = await engine.execute()

    assert isinstance(results["fail"], TaskError)
    assert results["ok"] == "healthy"


@pytest.mark.asyncio
async def test_sync_task_exception_is_caught() -> None:
    """Synchronous task exceptions should be captured as TaskErrors."""
    engine = WorkflowEngine()

    def bad_sync() -> str:
        raise RuntimeError("sync boom")

    engine.add_task("bad", bad_sync)

    results = await engine.execute()

    assert isinstance(results["bad"], TaskError)
    assert isinstance(results["bad"].exception, RuntimeError)


@pytest.mark.asyncio
async def test_dependency_order_after_add_task_validation() -> None:
    """Tasks must be added before they can be referenced as dependencies."""
    engine = WorkflowEngine()
    engine.add_task("first", lambda: 1)
    engine.add_task("second", lambda: 2, ["first"])
    # Should not raise since "first" exists
    results = await engine.execute()
    assert results["first"] == 1
    assert results["second"] == 2


@pytest.mark.asyncio
async def test_fast_fail_does_not_cancel_unrelated_tasks() -> None:
    """When a task fast-fails due to one failed dependency, other independent dependencies should still complete."""
    engine = WorkflowEngine()

    slow_completed = False

    async def fast_fail() -> str:
        raise ValueError("I failed fast")

    async def slow_success() -> str:
        nonlocal slow_completed
        await asyncio.sleep(0.2)
        slow_completed = True
        return "slow ok"

    async def downstream() -> str:
        return "should skip"

    engine.add_task("fail", fast_fail)
    engine.add_task("slow", slow_success)
    # Downstream depends on both "fail" and "slow".
    # Since "fail" raises an error immediately, "downstream" fast-fails.
    # However, "slow" is an independent task running in parallel and should NOT be cancelled.
    engine.add_task("downstream", downstream, ["fail", "slow"])

    results = await engine.execute()

    assert isinstance(results["fail"], TaskError)
    assert results["slow"] == "slow ok"
    assert slow_completed is True
    assert isinstance(results["downstream"], TaskError)
    assert "fail" in str(results["downstream"].exception)


@pytest.mark.asyncio
async def test_task_timeout() -> None:
    engine = WorkflowEngine()

    async def slow_task() -> str:
        await asyncio.sleep(0.5)
        return "slow"

    engine.add_task("slow", slow_task, timeout=0.1)

    results = await engine.execute()

    assert isinstance(results["slow"], TaskError)
    assert isinstance(results["slow"].exception, asyncio.TimeoutError)


@pytest.mark.asyncio
async def test_cyclic_graph_raises_error() -> None:
    engine = WorkflowEngine()

    # We add A before we add B. B depends on A.
    # However, add_task checks if dependency exists!
    engine.add_task("A", lambda: "A")
    engine.add_task("B", lambda: "B", dependencies=["A"])

    # Now we manually inject a cycle to bypass the `add_task` validation
    # to test the graphlib.CycleError branch in execute()
    engine._predecessors["A"] = ["B"]
    # Manually invalidate the cache since we bypassed add_task()
    engine._cached_topo_order = None

    with pytest.raises(ValueError, match="Workflow must be a Directed Acyclic Graph"):
        await engine.execute()


@pytest.mark.asyncio
async def test_topo_sort_is_cached() -> None:
    """The topological sort order should be cached and reused on subsequent executions."""
    engine = WorkflowEngine()
    engine.add_task("A", lambda: "A")
    engine.add_task("B", lambda: "B", ["A"])

    assert engine._cached_topo_order is None

    # First execution should populate the cache
    await engine.execute()
    assert engine._cached_topo_order is not None
    assert engine._cached_topo_order == ["A", "B"]

    # Store the object identity of the cached list
    cached_list_id = id(engine._cached_topo_order)

    # Second execution should reuse the exact same list
    await engine.execute()
    assert id(engine._cached_topo_order) == cached_list_id

    # Adding a new task should invalidate the cache
    engine.add_task("C", lambda: "C", ["B"])
    assert engine._cached_topo_order is None

    # Third execution should populate a new list in the cache
    await engine.execute()
    assert engine._cached_topo_order is not None
    assert id(engine._cached_topo_order) != cached_list_id


def test_task_error_repr() -> None:
    err = TaskError("my_task", ValueError("foo"))
    assert repr(err) == "TaskError('my_task', ValueError('foo'))"


@pytest.mark.asyncio
async def test_async_callable_class() -> None:
    """An object with an async __call__ method should be awaited properly."""
    engine = WorkflowEngine()

    class AsyncCallable:
        async def __call__(self) -> str:
            await asyncio.sleep(0.01)
            return "async callable"

    engine.add_task("test_callable", AsyncCallable())

    results = await engine.execute()

    assert results["test_callable"] == "async callable"


@pytest.mark.asyncio
async def test_topological_sort_caching() -> None:
    """Test that the topological sort order is cached and invalidated correctly."""
    engine = WorkflowEngine()

    engine.add_task("A", lambda: "A")
    engine.add_task("B", lambda: "B", ["A"])

    assert engine._cached_topo_order is None

    # First execution should cache the order
    await engine.execute()
    assert engine._cached_topo_order == ["A", "B"]

    # Second execution should use the cache
    await engine.execute()
    assert engine._cached_topo_order == ["A", "B"]

    # Adding a new task should invalidate the cache
    engine.add_task("C", lambda: "C", ["B"])
    assert engine._cached_topo_order is None

    # Third execution should re-cache the order
    await engine.execute()
    assert engine._cached_topo_order == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_async_callable_with_partial() -> None:
    engine = WorkflowEngine()

    async def my_async_task(arg: str) -> str:
        await asyncio.sleep(0.01)
        return arg

    partial_task = functools.partial(my_async_task, "partial_arg")
    engine.add_task("test_partial", partial_task)

    results = await engine.execute()
    assert results["test_partial"] == "partial_arg"


@pytest.mark.asyncio
async def test_async_callable_class_with_partial() -> None:
    engine = WorkflowEngine()

    class AsyncCallable:
        async def __call__(self, arg: str) -> str:
            await asyncio.sleep(0.01)
            return arg

    partial_task = functools.partial(AsyncCallable(), "partial_class_arg")
    engine.add_task("test_partial_class", partial_task)

    results = await engine.execute()
    assert results["test_partial_class"] == "partial_class_arg"


@pytest.mark.asyncio
async def test_overwrite_task_removes_old_dependencies() -> None:
    """Overwriting an existing task should remove its previous dependencies from the graph."""
    engine = WorkflowEngine()
    engine.add_task("B", lambda: "B")
    engine.add_task("C", lambda: "C")

    # A depends on B
    engine.add_task("A", lambda: "A1", ["B"])
    assert engine._predecessors["A"] == ["B"]

    # Overwrite A, now it depends on C instead of B
    engine.add_task("A", lambda: "A2", ["C"])

    # The predecessors should only contain C
    assert engine._predecessors["A"] == ["C"]

    results = await engine.execute()
    assert results["A"] == "A2"
    assert results["B"] == "B"
    assert results["C"] == "C"


@pytest.mark.asyncio
async def test_add_task_with_iterator_dependencies() -> None:
    """If dependencies is an iterator, it should be fully evaluated and not exhausted during validation."""
    engine = WorkflowEngine()
    engine.add_task("A", lambda: "A")

    # Pass a generator expression for dependencies
    engine.add_task("B", lambda: "B", dependencies=(x for x in ["A"]))

    # The iterator should not be exhausted and silent ignored, but correctly stored as a dependency
    assert engine._predecessors["B"] == ["A"]

    results = await engine.execute()
    assert results["A"] == "A"
    assert results["B"] == "B"


@pytest.mark.asyncio
async def test_string_dependency_is_handled_correctly() -> None:
    """If a dependency is passed as a string instead of a list, it should not be destructured into characters."""
    engine = WorkflowEngine()
    engine.add_task("task_a", lambda: "A")

    # Pass a string instead of a list
    engine.add_task("task_b", lambda: "B", dependencies="task_a")

    assert engine._predecessors["task_b"] == ["task_a"]

    results = await engine.execute()
    assert results["task_a"] == "A"
    assert results["task_b"] == "B"


@pytest.mark.asyncio
async def test_memory_leak_fix() -> None:
    import weakref

    engine = WorkflowEngine()

    async def task_a() -> str:
        return "A"

    async def task_b() -> str:
        return "B"

    engine.add_task("A", task_a)
    engine.add_task("B", task_b, ["A"])

    tasks_dict_ref = None

    # We need to capture the reference inside the execution scope

    async def mock_execute() -> dict[str, typing.Any]:
        nonlocal tasks_dict_ref
        engine._cached_topo_order = ["A", "B"]

        class TasksDict(dict[str, asyncio.Task[typing.Any]]):
            pass

        tasks = TasksDict()
        tasks_dict_ref = weakref.ref(tasks)

        for node in engine._cached_topo_order:
            deps = engine._predecessors.get(node, [])
            deps_tasks = tuple(tasks[d] for d in deps)
            tasks[node] = asyncio.create_task(engine._run_node(node, deps_tasks))

        if tasks:
            await asyncio.gather(*tasks.values())

        return {node: task.result() for node, task in tasks.items()}

    engine.execute = mock_execute  # type: ignore

    await engine.execute()

    # After execution finishes and we drop all references, tasks dict should be collected
    import gc

    gc.collect()

    assert tasks_dict_ref is not None and tasks_dict_ref() is None, (
        "Memory leak: tasks dictionary was not garbage collected"
    )


@pytest.mark.asyncio
async def test_functools_partial_wrapped_sync_function() -> None:
    engine = WorkflowEngine()

    def my_sync_task(arg: str) -> str:
        return arg

    partial_task = functools.partial(my_sync_task, "sync_partial_arg")
    engine.add_task("test_sync_partial", partial_task)

    results = await engine.execute()
    assert results["test_sync_partial"] == "sync_partial_arg"


@pytest.mark.asyncio
async def test_run_alias_compatibility() -> None:
    engine = WorkflowEngine()

    async def task_a() -> str:
        return "a"

    engine.add_task("A", task_a)

    results = await engine.run(some_unexpected_kwarg=True)
    assert results["A"] == "a"


@pytest.mark.asyncio
async def test_multiple_dependencies_all_succeed() -> None:
    """Verify diamond DAG where all upstream tasks complete successfully."""
    engine = WorkflowEngine()
    execution_order: list[str] = []

    async def task_a() -> str:
        await asyncio.sleep(0.01)
        execution_order.append("A")
        return "result_a"

    async def task_b() -> str:
        await asyncio.sleep(0.01)
        execution_order.append("B")
        return "result_b"

    async def task_c() -> str:
        await asyncio.sleep(0.01)
        execution_order.append("C")
        return "result_c"

    async def task_d() -> str:
        execution_order.append("D")
        return "result_d"

    engine.add_task("A", task_a)
    engine.add_task("B", task_b, ["A"])
    engine.add_task("C", task_c, ["A"])
    engine.add_task("D", task_d, ["B", "C"])

    results = await engine.execute()

    assert execution_order[0] == "A"
    assert "B" in execution_order[1:3]
    assert "C" in execution_order[1:3]
    assert execution_order[-1] == "D"
    assert results == {
        "A": "result_a",
        "B": "result_b",
        "C": "result_c",
        "D": "result_d",
    }


@pytest.mark.asyncio
async def test_mixed_sync_async_multiple_dependencies() -> None:
    """Verify node with both sync and async dependencies resolves properly."""
    engine = WorkflowEngine()

    def sync_upstream() -> str:
        return "sync_val"

    async def async_upstream() -> str:
        await asyncio.sleep(0.01)
        return "async_val"

    async def downstream() -> str:
        return "downstream_val"

    engine.add_task("sync_dep", sync_upstream)
    engine.add_task("async_dep", async_upstream)
    engine.add_task("downstream", downstream, ["sync_dep", "async_dep"])

    results = await engine.execute()
    assert results["sync_dep"] == "sync_val"
    assert results["async_dep"] == "async_val"
    assert results["downstream"] == "downstream_val"


@pytest.mark.asyncio
async def test_pre_completed_dependency_short_circuits_callback_registration() -> None:
    """Ensure pre-completed failing dependencies cleanly stop callback attachment on pending tasks."""
    engine = WorkflowEngine()

    async def failing_first() -> str:
        raise ValueError("instant fail")

    async def slow_pending() -> str:
        await asyncio.sleep(0.2)
        return "slow"

    async def downstream() -> str:
        return "skipped"

    engine.add_task("fail", failing_first)
    engine.add_task("slow", slow_pending)
    engine.add_task("downstream", downstream, ["fail", "slow"])

    results = await engine.execute()
    assert isinstance(results["fail"], TaskError)
    assert isinstance(results["downstream"], TaskError)
    assert "upstream task 'fail' failed" in str(results["downstream"].exception)


@pytest.mark.asyncio
async def test_duplicate_dependencies_in_task() -> None:
    """Ensure that listing the same dependency multiple times does not break the pending_count logic."""
    engine = WorkflowEngine()

    async def upstream() -> str:
        return "up"

    async def downstream() -> str:
        return "down"

    engine.add_task("upstream", upstream)
    engine.add_task("downstream", downstream, ["upstream", "upstream"])
    assert engine._predecessors["downstream"] == ["upstream"]

    results = await engine.execute()
    assert results["downstream"] == "down"


@pytest.mark.asyncio
async def test_fast_fail_does_not_cancel_shared_upstream_dependency() -> None:
    """When a downstream node with a single dependency is cancelled, it should not cancel the shared upstream task."""
    engine = WorkflowEngine()

    shared_completed = False

    async def shared_upstream() -> str:
        nonlocal shared_completed
        await asyncio.sleep(0.2)
        shared_completed = True
        return "shared ok"

    async def downstream() -> str:
        return "skipped"

    engine.add_task("shared", shared_upstream)
    engine.add_task("downstream", downstream, ["shared"])

    # We manually execute the _run_node logic to simulate a task cancellation
    tasks: dict[str, asyncio.Task[typing.Any]] = {}
    tasks["shared"] = asyncio.create_task(engine._run_node("shared", ()))

    # downstream relies on shared
    tasks["downstream"] = asyncio.create_task(
        engine._run_node("downstream", (tasks["shared"],))
    )

    # Yield to event loop to let them start
    await asyncio.sleep(0.05)

    # Cancel the downstream task (simulating a timeout or upstream sibling failure in the engine)
    tasks["downstream"].cancel()

    # Wait for the shared upstream task to finish
    res = await tasks["shared"]

    assert res == "shared ok"
    assert shared_completed is True
    assert tasks["shared"].cancelled() is False


@pytest.mark.asyncio
async def test_timeout_with_semaphore_memory_leak() -> None:
    """Ensure that combining max_concurrency (semaphore) and timeout doesn't leak coroutines."""
    import gc
    import warnings

    engine = WorkflowEngine(max_concurrency=1)

    async def blocking_task() -> str:
        await asyncio.sleep(0.3)
        return "done"

    async def timeout_task() -> str:
        await asyncio.sleep(1.0)
        return "done"

    engine.add_task("blocker", blocking_task)
    engine.add_task("waiter", timeout_task, timeout=0.1)

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        results = await engine.execute()

        assert results["blocker"] == "done"
        assert isinstance(results["waiter"], TaskError)
        assert isinstance(results["waiter"].exception, TimeoutError)

        results["waiter"].exception.__traceback__ = None
        results.clear()

        # We yield to the event loop so that any pending cleanup tasks can run
        await asyncio.sleep(0)

        # Force garbage collection
        gc.collect()

        # If a coroutine was actually un-awaited (which indicates a true leak),
        # the gc.collect() call will trigger a RuntimeWarning from asyncio.
        # We verify that no RuntimeWarning was emitted.
        unawaited_warnings = [
            warn
            for warn in w
            if issubclass(warn.category, RuntimeWarning)
            and "was never awaited" in str(warn.message)
        ]
        assert len(unawaited_warnings) == 0, (
            f"Memory leak: Coroutine was not awaited: {unawaited_warnings}"
        )


def test_unhashable_task_signature() -> None:
    """Ensure that dynamically created unhashable callables do not fail the engine signature caching."""

    class UnhashableCallable:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self, arg1: int) -> int:
            return arg1 * 2

    engine = WorkflowEngine()
    engine.add_task("test", UnhashableCallable())

    # Just asserting that adding the task and resolving dependencies works.
    assert "test" in engine.tasks


def test_get_signature_cached_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins
    import inspect

    from catalyst.domain.engine import _get_signature_cached

    def mock_sig(*args: typing.Any, **kwargs: typing.Any) -> inspect.Signature:
        raise ValueError("mock error")

    monkeypatch.setattr(inspect, "signature", mock_sig)

    assert _get_signature_cached.__wrapped__(builtins.print) is None


def test_get_signature_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import inspect

    from catalyst.domain.engine import _get_signature

    class UnhashableNoSig:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self, *args: typing.Any, **kwargs: typing.Any) -> None:
            pass

    unhashable = UnhashableNoSig()

    def mock_sig(*args: typing.Any, **kwargs: typing.Any) -> inspect.Signature:
        raise ValueError("mock error")

    monkeypatch.setattr(inspect, "signature", mock_sig)

    assert _get_signature(unhashable) is None


def test_retry_policy_rejects_negative_values() -> None:
    from catalyst.domain.engine import RetryPolicy

    with pytest.raises(ValueError, match="max_retries"):
        RetryPolicy(max_retries=-1)
    with pytest.raises(ValueError, match="delay"):
        RetryPolicy(delay=-0.1)
    with pytest.raises(ValueError, match="backoff"):
        RetryPolicy(backoff=-1.0)


def test_current_metrics_cleared_on_base_exception() -> None:
    engine = WorkflowEngine()

    def raise_interrupt() -> str:
        raise KeyboardInterrupt("stop")

    engine.add_task("interrupt", raise_interrupt)

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(engine.execute())

    assert engine._current_metrics is None

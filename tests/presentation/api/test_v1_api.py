from fastapi.testclient import TestClient

from catalyst.presentation.api.main import app

client = TestClient(app)


def test_declarative_workflow_run() -> None:
    payload = {
        "name": "etl_pipeline",
        "tasks": [
            {"name": "extract", "operation": "echo", "payload": [10, 20, 30]},
            {
                "name": "sleep_step",
                "operation": "sleep",
                "payload": 0.01,
                "dependencies": ["extract"],
            },
            {"name": "aggregate", "operation": "compute", "dependencies": ["extract"]},
        ],
        "max_concurrency": 2,
    }

    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "success"
    assert "run_id" in data
    assert data["results"]["extract"] == [10, 20, 30]
    assert "Slept 0.01s" in data["results"]["sleep_step"]
    assert data["results"]["aggregate"] == 60.0

    run_id = data["run_id"]

    # Verify run history inspection
    get_res = client.get(f"/api/v1/workflows/runs/{run_id}")
    assert get_res.status_code == 200
    assert get_res.json()["run_id"] == run_id
    assert get_res.json()["name"] == "etl_pipeline"


def test_declarative_workflow_with_failure_and_retries() -> None:
    payload = {
        "name": "faulty_pipeline",
        "tasks": [
            {
                "name": "bad_task",
                "operation": "fail",
                "payload": "Database down",
                "retries": 1,
            },
            {
                "name": "dependent_task",
                "operation": "echo",
                "payload": "ok",
                "dependencies": ["bad_task"],
            },
        ],
    }

    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "failure"
    assert data["results"]["bad_task"]["error"] == "Database down"
    assert (
        "Skipped: upstream task 'bad_task' failed"
        in data["results"]["dependent_task"]["error"]
    )
    assert data["task_metrics"]["bad_task"]["retries_count"] == 1


def test_list_workflow_runs() -> None:
    response = client.get("/api/v1/workflows/runs?limit=10")
    assert response.status_code == 200
    data = response.json()
    assert "total" in data
    assert isinstance(data["runs"], list)


def test_system_health() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "operational"
    assert "version" in data
    assert "uptime_seconds" in data


def test_dashboard_ui_html() -> None:
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Catalyst Engine" in response.text
    assert "Interactive DAG Topology" in response.text


def test_stream_sse_endpoint() -> None:
    with client.stream("GET", "/api/v1/stream") as stream:
        lines = []
        for line in stream.iter_lines():
            if line:
                lines.append(line)
            if len(lines) >= 2:
                break
        assert any("event: connected" in l or "connected" in l for l in lines)


def test_run_not_found() -> None:
    response = client.get("/api/v1/workflows/runs/non_existent_id")
    assert response.status_code == 404


def test_declarative_workflow_unregistered_dependency_returns_422() -> None:
    payload = {
        "name": "invalid_dag",
        "tasks": [{"name": "a", "operation": "echo", "dependencies": ["missing"]}],
    }
    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 422
    assert "unregistered tasks" in response.json()["detail"]


def test_run_registry_evicts_old_runs_from_lookup_dict() -> None:
    from catalyst.presentation.api.main import RunRegistry

    local_registry = RunRegistry(maxlen=3)
    for i in range(5):
        local_registry.record_run({"run_id": f"run_{i}", "name": f"dag_{i}"})

    assert len(local_registry.runs) == 3
    assert local_registry.get_run("run_0") is None
    assert local_registry.get_run("run_1") is None
    assert local_registry.get_run("run_2") is not None
    assert local_registry.get_run("run_4") is not None

    zero_registry = RunRegistry(maxlen=0)
    zero_registry.record_run({"run_id": "run_zero", "name": "dag_zero"})
    assert zero_registry.get_run("run_zero") is None


def test_dashboard_escapes_untrusted_html() -> None:
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "function escapeHtml(" in response.text
    assert "escapeHtml(name)" in response.text
    assert "escapeHtml(r.name" in response.text
    assert "'task_retrying'" in response.text
    assert "Engine Engine Status" not in response.text


def test_declarative_workflow_sleep_bounds_and_zero() -> None:
    payload = {
        "name": "sleep_bounds",
        "tasks": [
            {"name": "zero", "operation": "sleep", "payload": 0},
            {"name": "negative", "operation": "sleep", "payload": -1},
            {"name": "excessive", "operation": "sleep", "payload": 9999},
        ],
    }
    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["results"]["zero"] == "Slept 0.0s"
    assert "between 0 and" in data["results"]["negative"]["error"]
    assert "between 0 and" in data["results"]["excessive"]["error"]


def test_declarative_workflow_invalid_timeout_returns_422() -> None:
    payload = {
        "name": "bad_timeout",
        "tasks": [{"name": "a", "operation": "echo", "timeout": 0}],
    }
    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 422


def test_declarative_workflow_compute_ignores_booleans() -> None:
    payload = {
        "name": "bool_compute",
        "tasks": [
            {"name": "src", "operation": "echo", "payload": [True, False, 7.5]},
            {"name": "sum", "operation": "compute", "dependencies": ["src"]},
        ],
    }
    response = client.post("/api/v1/workflows/run", json=payload)
    assert response.status_code == 200
    assert response.json()["results"]["sum"] == 7.5

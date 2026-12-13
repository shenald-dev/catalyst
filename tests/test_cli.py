import json
import tempfile
from unittest.mock import patch

import pytest

from catalyst.cli import main


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.argv", ["catalyst", "version"]):
        main()
    captured = capsys.readouterr()
    assert "Catalyst Engine" in captured.out


def test_cli_benchmark(capsys: pytest.CaptureFixture[str]) -> None:
    with patch(
        "sys.argv", ["catalyst", "benchmark", "--nodes", "15", "--concurrency", "5"]
    ):
        main()
    captured = capsys.readouterr()
    assert "Catalyst Engine Benchmark" in captured.out
    assert "Total Executed Tasks: 15" in captured.out
    assert "Throughput:" in captured.out


def test_cli_run_workflow(capsys: pytest.CaptureFixture[str]) -> None:
    dag_def = {
        "name": "cli_test_dag",
        "tasks": [
            {"name": "fetch", "operation": "echo", "payload": "hello"},
            {
                "name": "reply",
                "operation": "echo",
                "payload": "world",
                "dependencies": ["fetch"],
            },
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dag_def, f)
        temp_path = f.name

    with patch("sys.argv", ["catalyst", "run", temp_path, "--json"]):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "Running workflow 'cli_test_dag'" in captured.out
    assert '"status": "success"' in captured.out


def test_cli_validate_workflow(capsys: pytest.CaptureFixture[str]) -> None:
    valid_dag = {
        "tasks": [
            {"name": "A"},
            {"name": "B", "dependencies": ["A"]},
        ]
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(valid_dag, f)
        temp_path = f.name

    with patch("sys.argv", ["catalyst", "validate", temp_path]):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "valid Directed Acyclic Graph (DAG)" in captured.out


def test_cli_validate_cycle_detection(capsys: pytest.CaptureFixture[str]) -> None:
    cycle_dag = {
        "tasks": [
            {"name": "A", "dependencies": []},
            {"name": "B", "dependencies": ["A"]},
            {"name": "A", "dependencies": ["B"]},  # Cycle
        ]
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cycle_dag, f)
        temp_path = f.name

    with (
        pytest.raises(SystemExit),
        patch("sys.argv", ["catalyst", "validate", temp_path]),
    ):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "Cycle Detected" in captured.err


def test_cli_serve(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch("sys.argv", ["catalyst", "serve", "--port", "9090"]),
        patch("uvicorn.run") as mock_uvicorn,
    ):
        main()
        assert mock_uvicorn.called
    captured = capsys.readouterr()
    assert "Starting Catalyst Server" in captured.out

def test_cli_help(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.argv", ["catalyst"]):
        main()
    captured = capsys.readouterr()
    assert "usage: catalyst" in captured.out.lower()

def test_cli_run_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.argv", ["catalyst", "run", "missing_file.json"]), pytest.raises(SystemExit):
            main()
    captured = capsys.readouterr()
    assert "Workflow file not found" in captured.err

def test_cli_run_invalid_json(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        f.write("{ invalid json")
        temp_path = f.name
    with patch("sys.argv", ["catalyst", "run", temp_path]), pytest.raises(SystemExit):
            main()
    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "Error reading JSON workflow" in captured.err

def test_cli_validate_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.argv", ["catalyst", "validate", "missing_file.json"]), pytest.raises(SystemExit):
            main()
    captured = capsys.readouterr()
    assert "Workflow file not found" in captured.err

def test_cli_validate_invalid_json(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        f.write("{ invalid json")
        temp_path = f.name
    with patch("sys.argv", ["catalyst", "validate", temp_path]), pytest.raises(SystemExit):
            main()
    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "Invalid JSON" in captured.err

def test_cli_validate_missing_task_definition(capsys: pytest.CaptureFixture[str]) -> None:
    valid_dag = {
        "tasks": [
            {"name": "A", "dependencies": ["missing"]},
        ]
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(valid_dag, f)
        temp_path = f.name

    with (
        pytest.raises(SystemExit),
        patch("sys.argv", ["catalyst", "validate", temp_path]),
    ):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert "depends on unregistered task" in captured.err

def test_cli_run_workflow_operations(capsys: pytest.CaptureFixture[str]) -> None:
    dag_def = {
        "name": "cli_test_dag_ops",
        "tasks": [
            {"name": "fetch", "operation": "echo", "payload": "hello"},
            {"name": "sleep_op", "operation": "sleep", "payload": 0.01},
            {"name": "compute_op", "operation": "compute", "payload": 10},
            {"name": "compute_dep", "operation": "compute", "dependencies": ["compute_op", "compute_op"]},
            {"name": "unknown_op", "operation": "unknown", "payload": "res"},
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dag_def, f)
        temp_path = f.name

    with patch("sys.argv", ["catalyst", "run", temp_path, "--json"]):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert '"status": "success"' in captured.out


def test_cli_run_workflow_fail(capsys: pytest.CaptureFixture[str]) -> None:
    dag_def = {
        "name": "cli_test_dag_fail",
        "tasks": [
            {"name": "fail_op", "operation": "fail", "payload": "err"},
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dag_def, f)
        temp_path = f.name

    with patch("sys.argv", ["catalyst", "run", temp_path, "--json"]):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert '"status": "failure"' in captured.out

def test_cli_run_workflow_compute_iter(capsys: pytest.CaptureFixture[str]) -> None:
    dag_def = {
        "name": "cli_test_dag_iter",
        "tasks": [
            {"name": "gen_list", "operation": "echo", "payload": [1, 2.5, "not_num", 3]},
            {"name": "compute_op", "operation": "compute", "dependencies": ["gen_list"]},
        ],
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dag_def, f)
        temp_path = f.name

    with patch("sys.argv", ["catalyst", "run", temp_path, "--json"]):
        main()

    captured = capsys.readouterr()
    import os
    if os.path.exists(temp_path): os.remove(temp_path)
    assert '"status": "success"' in captured.out


def test_cli_run_workflow_unregistered_dependency(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import os

    bad_dag = {
        "name": "bad_dag",
        "tasks": [{"name": "A", "dependencies": ["missing"]}],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(bad_dag, f)
        temp_path = f.name

    try:
        with (
            patch("sys.argv", ["catalyst", "run", temp_path]),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 1
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

    captured = capsys.readouterr()
    assert "Workflow Error" in captured.err


@pytest.mark.parametrize("nodes", [1, 2, 3])
def test_cli_benchmark_small_node_counts(
    capsys: pytest.CaptureFixture[str], nodes: int
) -> None:
    with patch("sys.argv", ["catalyst", "benchmark", "--nodes", str(nodes)]):
        main()
    captured = capsys.readouterr()
    assert f"Total Executed Tasks: {nodes}" in captured.out
    assert "Failures / Errors:    0" in captured.out


def test_cli_benchmark_invalid_node_count(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch("sys.argv", ["catalyst", "benchmark", "--nodes", "0"]),
        pytest.raises(SystemExit) as exc_info,
    ):
        main()
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "--nodes must be at least 1" in captured.err


@pytest.mark.parametrize("payload", [[], {"tasks": "not_a_list"}, {"tasks": [123]}])
@pytest.mark.parametrize("cmd", ["run", "validate"])
def test_cli_malformed_json_structure_exits_cleanly(
    capsys: pytest.CaptureFixture[str], payload: object, cmd: str
) -> None:
    import os

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(payload, f)
        temp_path = f.name

    try:
        with (
            patch("sys.argv", ["catalyst", cmd, temp_path]),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 1
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

    captured = capsys.readouterr()
    assert captured.err.strip() != ""


def test_cli_run_sleep_zero_negative_and_compute_bool(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import os

    dag_def = {
        "name": "edge_ops",
        "tasks": [
            {"name": "zero_sleep", "operation": "sleep", "payload": 0},
            {"name": "neg_sleep", "operation": "sleep", "payload": -1},
            {"name": "bool_src", "operation": "echo", "payload": [True, False, 5]},
            {"name": "sum_op", "operation": "compute", "dependencies": ["bool_src"]},
        ],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(dag_def, f)
        temp_path = f.name

    try:
        with patch("sys.argv", ["catalyst", "run", temp_path, "--json"]):
            main()
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

    captured = capsys.readouterr()
    json_body = captured.out[captured.out.index("{") :]
    parsed = json.loads(json_body)
    assert parsed["results"]["zero_sleep"] == "Slept 0.0s"
    assert "non-negative finite number" in parsed["results"]["neg_sleep"]["error"]
    assert parsed["results"]["sum_op"] == 5.0

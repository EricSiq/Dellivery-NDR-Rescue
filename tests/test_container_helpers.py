from types import SimpleNamespace

from evals import container_smoke


def test_docker_ignores_pull_progress_on_stderr(monkeypatch):
    monkeypatch.setattr(container_smoke.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout="container-id\n", stderr="pull progress"))
    assert container_smoke.docker("run") == "container-id"

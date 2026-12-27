"""A crashed service is started again (pipeline/keep_running.py)."""
from pipeline.keep_running import main

COUNT = "import sys,pathlib; p=pathlib.Path(sys.argv[1]); n=len(p.read_text()) if p.exists() else 0; p.write_text('x'*(n+1)); sys.exit(0 if n >= int(sys.argv[2]) else 3)"


def test_restarts_after_a_crash_and_keeps_the_trace(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    (tmp_path / "svc.err.log").write_text("Fatal Python error: here")
    assert main("svc", ["-c", COUNT, str(tmp_path / "n"), "2"], starting=0, logs=str(tmp_path)) == 0
    assert len((tmp_path / "n").read_text()) == 3
    trace = (tmp_path / "crashes.log").read_text()
    assert trace.count("svc ended with code 3") == 2 and "Fatal Python error" in trace


def test_gives_up_when_it_cannot_start_or_keeps_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert main("svc", ["-c", COUNT, str(tmp_path / "a"), "99"], starting=60, logs=str(tmp_path)) == 3
    assert len((tmp_path / "a").read_text()) == 1
    assert main("svc", ["-c", COUNT, str(tmp_path / "b"), "99"], starting=0, logs=str(tmp_path)) == 3
    assert len((tmp_path / "b").read_text()) == 6

"""
Self-tests for progresso.py (the progress board and the end-of-run notice),
on synthetic FreeSurfer folders only. The macOS notice (osascript) is a stub.

    python -m pytest tests/test_progresso.py -q
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthetic as s  # noqa: E402


@pytest.fixture
def ctx(tmp_path):
    """CBR with 2 subjects: sub-CBR901 (ses-1, ses-2) and sub-CBR902 (ses-1):
    3 cross + 1 base + 2 long = 6 expected FreeSurfer runs."""
    projects = s.make_projects(tmp_path)
    bids = projects / "CBR" / "bids"
    for sub, ses in (("sub-CBR901", "ses-1"), ("sub-CBR901", "ses-2"),
                     ("sub-CBR902", "ses-1")):
        anat = bids / sub / ses / "anat"
        anat.mkdir(parents=True)
        (anat / f"{sub}_{ses}_T1w.nii.gz").write_bytes(b"")
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    calls = tmp_path / "osascript_calls.txt"
    fakebin = s.fake_bin(tmp_path, "osascript", f'echo "$@" >> "{calls}"')
    env = s.env_for(projects, extra_path=[fakebin], HOME=home,
                    PIPELINE_STATUS_DIR=tmp_path / "status")
    return {"projects": projects, "fs": bids / "derivatives" / "freesurfer",
            "env": env, "home": home, "calls": calls, "status": tmp_path / "status"}


ALL = ["sub-CBR901_ses-1", "sub-CBR901_ses-2", "sub-CBR902_ses-1", "sub-CBR901",
       "sub-CBR901_ses-1.long.sub-CBR901", "sub-CBR901_ses-2.long.sub-CBR901"]


def done(ctx, fs_id, hours=2.0):
    scripts = ctx["fs"] / fs_id / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "recon-all.done").write_text(f"SUBJECT {fs_id}\nRUNTIME_HOURS {hours}\n")
    for name in ("stats/aseg.stats", "stats/lh.aparc.stats", "stats/rh.aparc.stats",
                 "mri/aparc+aseg.mgz"):              # what a finished run holds
        (ctx["fs"] / fs_id / name).parent.mkdir(parents=True, exist_ok=True)
        (ctx["fs"] / fs_id / name).write_text("stub\n")


def running(ctx, fs_id, pid):
    scripts = ctx["fs"] / fs_id / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "IsRunning.lh+rh").write_text(f"SUBJECT {fs_id}\nPROCESSID {pid}\n")


def failed(ctx, fs_id):
    scripts = ctx["fs"] / fs_id / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "recon-all.error").write_text("stub\n")


def board(ctx, *args):
    return s.run("progresso.py", "CBR", ctx["env"], *args, timeout=60)


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_board_while_running(ctx):
    done(ctx, "sub-CBR901_ses-1", hours=2.0)
    running(ctx, "sub-CBR901_ses-2", os.getpid())       # this process: alive
    failed(ctx, "sub-CBR902_ses-1")
    proc = board(ctx)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert "1/6  (16%)" in out
    assert "SITUACAO : RODANDO" in out
    assert "agora    : sub-CBR901_ses-2 (cross)" in out
    assert "falhas   : sub-CBR902_ses-1" in out
    assert "previsao : ~" in out and "media 2.0 h por sessao" in out
    saved = (ctx["status"] / "status_CBR.txt").read_text()
    assert "SITUACAO : RODANDO" in saved
    assert not ctx["calls"].exists()                      # no notice without --avisar


def test_stale_running_marker_means_stopped(ctx):
    done(ctx, "sub-CBR901_ses-1")
    running(ctx, "sub-CBR901_ses-2", dead_pid())          # left by a killed run
    out = board(ctx).stdout
    assert "SITUACAO : PAROU ANTES DE TERMINAR" in out
    assert "agora" not in out


def test_avisar_when_all_done_notifies_and_writes_desktop_file(ctx):
    for fs_id in ALL:
        done(ctx, fs_id)
    proc = board(ctx, "--avisar", "--intervalo", "0.001")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "6/6  (100%)" in proc.stdout and "SITUACAO : TERMINOU" in proc.stdout
    desktop = ctx["home"] / "Desktop" / "CBR_TERMINOU.txt"
    assert "SITUACAO : TERMINOU" in desktop.read_text()
    deadline = time.time() + 10
    while not ctx["calls"].exists() and time.time() < deadline:
        time.sleep(0.05)
    assert "display dialog" in ctx["calls"].read_text()


def test_avisar_started_before_the_run_waits_for_it(ctx):
    """Turned on before anything runs: no notice until the run starts and ends."""
    watcher = subprocess.Popen(
        [sys.executable, str(s.CODE / "progresso.py"), "--project", "CBR",
         "--avisar", "--intervalo", "0.005"],
        env=ctx["env"], cwd=str(s.REPO), stdout=subprocess.PIPE, text=True)
    time.sleep(1.0)
    assert watcher.poll() is None, "it notified before anything ran"
    assert not (ctx["home"] / "Desktop" / "CBR_PAROU.txt").exists()
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    running(ctx, "sub-CBR901_ses-1", holder.pid)          # the run starts
    holder.wait()                                         # ... and stops half-way
    out, _ = watcher.communicate(timeout=30)
    assert "Aviso dado (PAROU ANTES DE TERMINAR)" in out
    assert (ctx["home"] / "Desktop" / "CBR_PAROU.txt").is_file()


def hold_batch_lock(ctx, project):
    """Hold the machine-wide batch lock as a batch of `project` would."""
    sys.path.insert(0, str(s.CODE))
    import batch_lock
    return batch_lock.acquire(str(ctx["projects"] / ".batch.lock"),
                              {"project": project, "pid": os.getpid(),
                               "started": "2026-12-01T00:00:00"})


def test_all_done_while_the_batch_still_runs_is_not_finished_yet(ctx):
    """The batch still has the tables to make after the last recon-all."""
    for fs_id in ALL:
        done(ctx, fs_id)
    lock = hold_batch_lock(ctx, "CBR")
    try:
        out = board(ctx).stdout
    finally:
        lock.close()
    assert "SITUACAO : RODANDO" in out
    assert "batch ativo, entre uma etapa e outra (tabelas)" in out
    lock = hold_batch_lock(ctx, "COGAGING")          # another study's batch
    try:
        out = board(ctx).stdout
    finally:
        lock.close()
    assert "SITUACAO : TERMINOU" in out and "RODANDO" not in out


def test_all_done_but_the_batch_got_an_error_code_is_a_problem(ctx):
    for fs_id in ALL:
        done(ctx, fs_id)
    run = ctx["projects"] / "CBR" / "logs" / "batch" / "20261208-090000"
    run.mkdir(parents=True)
    (run / "08_recon.log").write_text("[OK] sub-CBR901_ses-1\n"
                                      "[FAILED(rc=1)] sub-CBR901_ses-2\n")
    proc = board(ctx, "--avisar", "--intervalo", "0.001")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert "SITUACAO : TERMINOU COM PROBLEMAS" in out
    assert "suspeitas: sub-CBR901_ses-2 (terminaram com sinal de erro)" in out
    assert "detalhes : bids/derivatives/qc/verificacao_freesurfer.tsv" in out
    desktop = ctx["home"] / "Desktop" / "CBR_TERMINOU_COM_PROBLEMAS.txt"
    assert "SITUACAO : TERMINOU COM PROBLEMAS" in desktop.read_text()
    assert not (ctx["home"] / "Desktop" / "CBR_TERMINOU.txt").exists()
    deadline = time.time() + 10
    while not ctx["calls"].exists() and time.time() < deadline:
        time.sleep(0.05)
    assert "COM PROBLEMAS" in ctx["calls"].read_text()


def test_all_done_but_the_last_batch_failed_is_a_problem(ctx):
    for fs_id in ALL:
        done(ctx, fs_id)
    batch = ctx["projects"] / "CBR" / "logs" / "batch"
    batch.mkdir(parents=True)
    (batch / "last_summary.tsv").write_text(
        "section\tstep\titem\tstatus\tdetail\n"
        "run\t\tfinished\t\t2099-01-01T00:00:00\n"
        "run\t\tresult\tFAILED\t\n"
        "step\tstats\t\tfailed\taseg_volumes.tsv\n")
    out = board(ctx).stdout
    assert "SITUACAO : TERMINOU COM PROBLEMAS" in out
    assert "batch    : FAILED (stats), terminou 01/01 00:00" in out

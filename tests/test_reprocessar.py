"""
Self-tests for reprocessar_CBR.command (the double-click that re-runs all of
CBR's FreeSurfer), with macOS's own Bash 3.2, a synthetic CBR, a stub
FreeSurfer and no windows opened. The old FreeSurfer folder must be MOVED to
archive/, never deleted, and the script must stop before touching anything
when something heavy is running or the answer is not SIM.

    python -m pytest tests/test_reprocessar.py -q
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthetic as s  # noqa: E402

SCRIPT = s.REPO / "reprocessar_CBR.command"


@pytest.fixture
def ctx(tmp_path):
    projects = s.make_projects(tmp_path)
    cbr = projects / "CBR"
    for ses in ("ses-1", "ses-2"):
        anat = cbr / "bids" / "sub-CBR901" / ses / "anat"
        anat.mkdir(parents=True)
        (anat / f"sub-CBR901_{ses}_T1w.nii.gz").write_bytes(b"")
    old = cbr / "bids" / "derivatives" / "freesurfer" / "sub-CBR901_ses-1"
    (old / "scripts").mkdir(parents=True)
    (old / "scripts" / "recon-all.done").write_text("old run\n")
    (old / "mri").mkdir()
    (old / "mri" / "aseg.mgz").write_text("old segmentation\n")
    qc = cbr / "bids" / "derivatives" / "qc"
    qc.mkdir(parents=True)
    (qc / "qc_status.tsv").write_text("subject\tsession\tkind\tstatus\nsub-CBR901\tses-1\trecon\tpass\n")
    fs = s.make_freesurfer(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env = s.env_for(projects, fs, HOME=home, REPROC_REPO=s.REPO, REPROC_SKIP_UPDATE=1,
                    REPROC_PYTHON=sys.executable, REPROC_FS_HOME=fs,
                    REPROC_NO_WINDOWS=1, REPROC_BATCH_ARGS="--min-free-gb 0")
    yield {"root": tmp_path, "cbr": cbr, "env": env, "home": home, "old": old}
    for p in (cbr / "archive").rglob("*"):         # let pytest clean the temp dir
        os.chmod(p, 0o755)


def run(ctx, answer="SIM\n", env=None):
    return subprocess.run(["/bin/bash", str(SCRIPT)], input=answer, text=True,
                          capture_output=True, env=env or ctx["env"], timeout=300)


def test_moves_the_old_run_and_prepares_both_windows(ctx):
    proc = run(ctx)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    archived = list((ctx["cbr"] / "archive").glob("reprocessamento_*/freesurfer_antes"))
    assert len(archived) == 1
    kept = archived[0] / "sub-CBR901_ses-1"
    assert (kept / "mri" / "aseg.mgz").read_text() == "old segmentation\n"   # not deleted
    assert (archived[0].parent / "qc_status.tsv").is_file()
    assert not (ctx["cbr"] / "bids" / "derivatives" / "freesurfer").exists()
    assert not (ctx["cbr"] / "bids" / "derivatives" / "qc" / "qc_status.tsv").exists()
    assert "recon        5 to do" in out          # 2 cross + 1 base + 2 long
    logs = ctx["cbr"] / "logs" / "reprocessamento"
    batch = (logs / "janela_processamento.command").read_text()
    assert "run_batch.py --project CBR --retry-failed --jobs 1" in batch
    assert "progresso.py --project CBR --avisar" in (logs / "janela_progresso.command").read_text()
    assert os.access(logs / "janela_processamento.command", os.X_OK)
    assert "PRONTO" in out
    assert list(logs.glob("reprocessar_*.log"))


def test_second_run_resumes_without_archiving_again(ctx):
    assert run(ctx).returncode == 0
    proc = run(ctx)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RETOMAR" in proc.stdout
    assert len(list((ctx["cbr"] / "archive").glob("reprocessamento_*"))) == 1


def test_anything_but_sim_changes_nothing(ctx):
    proc = run(ctx, answer="nao\n")
    assert proc.returncode == 0
    assert "Cancelado. Nada foi mudado." in proc.stdout
    assert (ctx["old"] / "mri" / "aseg.mgz").is_file()
    assert not (ctx["cbr"] / "archive").exists()


def test_stops_when_freesurfer_is_running(ctx):
    fakebin = s.fake_bin(ctx["root"], "pgrep", 'echo "4242 recon-all -s GER00999 -all"')
    env = dict(ctx["env"], PATH=f"{fakebin}{os.pathsep}{ctx['env']['PATH']}")
    proc = run(ctx, env=env)
    assert proc.returncode == 1
    assert "ha FreeSurfer rodando" in proc.stdout
    assert (ctx["old"] / "mri" / "aseg.mgz").is_file()
    assert not (ctx["cbr"] / "archive").exists()


def test_stops_when_giovannas_batch_holds_its_lock(ctx):
    (ctx["home"] / "COGAGING" / "logs_recon-all_8.2.0" / ".lote_em_execucao").mkdir(parents=True)
    proc = run(ctx)
    assert proc.returncode == 1
    assert "lote da Giovanna esta rodando" in proc.stdout
    assert (ctx["old"] / "mri" / "aseg.mgz").is_file()

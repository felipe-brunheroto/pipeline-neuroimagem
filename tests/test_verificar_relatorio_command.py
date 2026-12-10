"""
Self-tests for verificar_e_relatorio_CBR.command (the double-click that checks
CBR's FreeSurfer, remakes its tables, runs the intensity QC and writes the
analysis report), with macOS's own Bash 3.2, a synthetic CBR (fs_tree.py), a
stub FreeSurfer, no dialogs and no windows. The FreeSurfer subject folders
must not change, and nothing may start while CBR's batch runs.

    python -m pytest tests/test_verificar_relatorio_command.py -q
"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fs_tree  # noqa: E402
import synthetic as s  # noqa: E402

SCRIPT = s.REPO / "verificar_e_relatorio_CBR.command"
STUDY = {"sub-CBR901": ["ses-1", "ses-2"], "sub-CBR902": ["ses-1", "ses-2"],
         "sub-CBR903": ["ses-1", "ses-2"], "sub-CBR904": ["ses-1"]}


@pytest.fixture
def ctx(tmp_path):
    projects = s.make_projects(tmp_path)
    fs = fs_tree.make_study(projects / "CBR", STUDY, seed=5)
    run = projects / "CBR" / "logs" / "batch" / "20261208-090000"
    run.mkdir(parents=True)
    (run / "08_recon.log").write_text("[OK] sub-CBR901_ses-1\n"
                                      "[FAILED(rc=1)] sub-CBR903_ses-1\n")
    fs_home = s.make_freesurfer(tmp_path)
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    env = s.env_for(projects, fs_home, HOME=home, VERIF_REPO=s.REPO, VERIF_SKIP_UPDATE=1,
                    VERIF_PYTHON=sys.executable, VERIF_FS_HOME=fs_home,
                    VERIF_NO_DIALOGS=1, VERIF_NO_OPEN=1, VERIF_SKIP_QC=1,
                    VERIF_DESKTOP_CLOUD=0, PIPELINE_CHROME="")
    return {"root": tmp_path, "projects": projects, "cbr": projects / "CBR", "fs": fs,
            "env": env, "home": home, "fs_home": fs_home}


def run(ctx, **extra):
    env = dict(ctx["env"], **{k: str(v) for k, v in extra.items()})
    for key in [k for k, v in extra.items() if v is None]:
        env.pop(key, None)
    return subprocess.run(["/bin/bash", str(SCRIPT)], text=True, capture_output=True,
                          env=env, timeout=600, stdin=subprocess.DEVNULL)


def digest(fs):
    """Hash of every file of the FreeSurfer subject folders (not stats/)."""
    h = hashlib.sha256()
    for p in sorted(fs.glob("sub-*/**/*")):
        if p.is_file():
            h.update(str(p.relative_to(fs)).encode() + p.read_bytes())
    return h.hexdigest()


def desktop_folder(ctx):
    found = list((ctx["home"] / "Desktop").glob("CBR_relatorio_*"))
    assert len(found) == 1, found
    return found[0]


def test_syntax_with_bash_3_2():
    proc = subprocess.run(["/bin/bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert os.access(SCRIPT, os.X_OK)


def test_checks_remakes_tables_and_puts_the_report_on_the_desktop(ctx):
    before = digest(ctx["fs"])
    proc = run(ctx)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert digest(ctx["fs"]) == before                      # nothing reprocessed
    assert "tabelas refeitas" in out
    assert "sub-CBR903_ses-1 (cross, suspeita)" in out
    assert "tabelas: 14 conferidas, completas" in out
    assert "TERMINOU" in out and "FOTOGRAFE A PARTIR DAQUI" in out
    assert "QC de intensidade     : nao feito" in out
    folder = desktop_folder(ctx)
    for name in ("relatorio_CBR.html", "LEIA-ME.txt", "verificacao.txt",
                 "tabelas/mudanca_global_resumo.tsv",
                 "tabelas_freesurfer/cross/aseg_volumes.tsv",
                 "tabelas_freesurfer/long/lh.aparc.thickness.tsv",
                 "tabelas_freesurfer/LEIA-ME.txt"):
        assert (folder / name).is_file(), name
    assert "Ficaram fora das análises: sub-CBR903" in \
        (folder / "relatorio_CBR.html").read_text(encoding="utf-8")
    assert "/Users/" not in (folder / "verificacao.txt").read_text()
    assert list((ctx["cbr"] / "relatorios").glob("*/relatorio_CBR.html"))
    assert list((ctx["cbr"] / "logs" / "verificacao").glob("verificar_e_relatorio_*.log"))


def test_cancel_changes_nothing(ctx):
    proc = run(ctx, VERIF_ANSWER="Cancelar")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Cancelado. Nada foi mudado." in proc.stdout
    assert not (ctx["fs"] / "stats").exists()
    assert not (ctx["cbr"] / "relatorios").exists()
    assert not list((ctx["home"] / "Desktop").iterdir())


def test_stops_while_the_cbr_batch_runs(ctx):
    sys.path.insert(0, str(s.CODE))
    import batch_lock
    lock = batch_lock.acquire(str(ctx["projects"] / ".batch.lock"),
                              {"project": "CBR", "pid": os.getpid(),
                               "started": "2026-12-10T10:00:00"})
    try:
        proc = run(ctx)
    finally:
        lock.close()
    assert proc.returncode == 1
    assert "PAROU: o processamento do CBR (batch) esta rodando agora" in proc.stdout
    assert not (ctx["fs"] / "stats").exists()
    assert not list((ctx["home"] / "Desktop").iterdir())


def fake_fspython(ctx):
    """A stand-in for FreeSurfer's Python: records its calls and, for
    qc_intensity.py, writes a two-session sessions.tsv."""
    calls = ctx["root"] / "fspython_calls.txt"
    calls.write_text("")
    out_dir = ctx["cbr"] / "bids" / "derivatives" / "qc-intensidade"
    fake = ctx["root"] / "fspython"
    fake.write_text(f"""#!/bin/sh
echo "$@" >> "{calls}"
if [ "$1" = code/qc_intensity.py ]; then
    mkdir -p "{out_dir}"
    printf 'fs_subject\\tsubject\\tsession\\tstream\\tnorm_wm_poles_minus_centre\\tnot_measured\\n' > "{out_dir}/sessions.tsv"
    printf 'sub-CBR901_ses-1\\tsub-CBR901\\tses-1\\tcross\\t-1.5\\t\\n' >> "{out_dir}/sessions.tsv"
    printf 'sub-CBR902_ses-1\\tsub-CBR902\\tses-1\\tcross\\t-7.0\\tn4_field: x\\n' >> "{out_dir}/sessions.tsv"
    echo " DONE: 2 session(s)"
fi
exit 0
""")
    fake.chmod(0o755)
    return {"VERIF_SKIP_QC": None, "VERIF_FSPYTHON": fake}, calls


def test_intensity_qc_runs_with_freesurfers_python(ctx):
    extra, calls = fake_fspython(ctx)
    proc = run(ctx, **extra)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "code/qc_intensity.py --project CBR --no-synthseg" in calls.read_text()
    assert "QC de intensidade feito" in out
    assert "QC de intensidade     : 2 sessoes medidas, 1 com alguma medida faltando" in out
    folder = desktop_folder(ctx)
    assert (folder / "qc_intensidade" / "sessions.tsv").is_file()
    assert "Uniformidade de intensidade" in \
        (folder / "relatorio_CBR.html").read_text(encoding="utf-8")


def test_intensity_qc_runs_alongside_giovannas_lot(ctx):
    (ctx["home"] / "COGAGING" / "logs_recon-all_8.2.0" / ".lote_em_execucao").mkdir(parents=True)
    extra, calls = fake_fspython(ctx)
    proc = run(ctx, **extra)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "o lote da Giovanna esta rodando; tudo bem" in out
    assert "code/qc_intensity.py" in calls.read_text()
    assert "QC de intensidade feito" in out


def test_another_studys_batch_leaves_only_the_qc_for_later(ctx):
    sys.path.insert(0, str(s.CODE))
    import batch_lock
    extra, calls = fake_fspython(ctx)
    lock = batch_lock.acquire(str(ctx["projects"] / ".batch.lock"),
                              {"project": "COGAGING", "pid": os.getpid(),
                               "started": "2026-12-10T10:00:00"})
    try:
        proc = run(ctx, **extra)
    finally:
        lock.close()
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "pulado: um batch de COGAGING esta rodando" in out
    assert "code/qc_intensity.py" not in calls.read_text()
    assert "QC de intensidade     : nao feito" in out
    assert (desktop_folder(ctx) / "relatorio_CBR.html").is_file()


def test_without_freesurfer_it_still_checks_and_reports(ctx):
    proc = run(ctx, VERIF_FS_HOME=ctx["root"] / "nao-existe", VERIF_SKIP_QC=None)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "FreeSurfer nao encontrado" in out
    assert "tabelas do FreeSurfer : nao refeitas (sem FreeSurfer)" in out
    assert (desktop_folder(ctx) / "relatorio_CBR.html").is_file()


def test_a_desktop_synced_to_the_cloud_gets_nothing(ctx):
    proc = run(ctx, VERIF_DESKTOP_CLOUD=1)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "a Mesa deste Mac e sincronizada com a nuvem" in out
    assert not list((ctx["home"] / "Desktop").iterdir())
    kept = list((ctx["cbr"] / "relatorios").glob("*/relatorio_CBR.html"))
    assert len(kept) == 1
    assert (kept[0].parent / "tabelas_freesurfer" / "long" / "aseg_volumes.tsv").is_file()
    assert f"relatorio             : {kept[0].parent}" in out

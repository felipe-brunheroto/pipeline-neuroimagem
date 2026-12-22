"""
Self-tests for verificar_freesurfer.py (the automatic check of every FreeSurfer
run) and the per-group tables of extract_fs_stats.py, on synthetic FreeSurfer
folders only (fs_tree.py).

    python -m pytest tests/test_verificar.py -q
"""

import csv
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fs_tree  # noqa: E402
import synthetic as s  # noqa: E402

STUDY = {"sub-CBR901": ["ses-1", "ses-2"], "sub-CBR902": ["ses-1", "ses-2"],
         "sub-CBR903": ["ses-1", "ses-2", "ses-3"], "sub-CBR904": ["ses-1"],
         "sub-CBR905": ["ses-1", "ses-2"]}
# 10 cross + 4 base + 9 long
N_RUNS = 23


@pytest.fixture
def ctx(tmp_path):
    projects = s.make_projects(tmp_path)
    fs = fs_tree.make_study(projects / "CBR", STUDY, seed=3)
    home = s.make_freesurfer(tmp_path)
    env = s.env_for(projects, fs_home=home)
    env.pop("SUBJECTS_DIR")                 # the tables read bids/derivatives/freesurfer
    return {"projects": projects, "fs": fs, "env": env,
            "batch": projects / "CBR" / "logs" / "batch",
            "tsv": projects / "CBR" / "bids" / "derivatives" / "qc"
            / "verificacao_freesurfer.tsv"}


def check(ctx, *args):
    proc = s.run("verificar_freesurfer.py", "CBR", ctx["env"], *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def tables(ctx, *extra_env):
    env = dict(ctx["env"], **dict(extra_env))
    return s.run("extract_fs_stats.py", "CBR", env)


def rows(ctx):
    with open(ctx["tsv"], newline="", encoding="utf-8") as f:
        return {r["fs_id"]: r for r in csv.DictReader(f, delimiter="\t")}


def batch_summary(ctx, result="FAILED", failed=("recon",), finished="2099-01-01T00:00:00"):
    ctx["batch"].mkdir(parents=True, exist_ok=True)
    lines = ["section\tstep\titem\tstatus\tdetail",
             "run\t\tstarted\t\t2026-11-30T09:00:00",
             f"run\t\tfinished\t\t{finished}",
             f"run\t\tresult\t{result}\t"]
    lines += [f"step\t{step}\t\tfailed\tsomething" for step in failed]
    (ctx["batch"] / "last_summary.tsv").write_text("\n".join(lines) + "\n")


def batch_recon_log(ctx, run, text):
    folder = ctx["batch"] / run
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "08_recon.log").write_text(text)


def test_all_runs_ok_and_tables_split_by_kind(ctx):
    proc = tables(ctx)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    stats = ctx["fs"] / "stats"
    cross = (stats / "cross" / "aseg_volumes.tsv").read_text().splitlines()
    long_ = (stats / "long" / "aseg_volumes.tsv").read_text().splitlines()
    assert len(cross) == 1 + 10 and len(long_) == 1 + 9
    assert all(".long." not in line for line in cross)
    assert all(".long." in line for line in long_[1:])
    assert not any(line.split("\t")[0] in STUDY for line in cross + long_)  # no base
    assert "\t" in cross[0]
    assert "cross/" in (stats / "LEIA-ME.txt").read_text()

    out = check(ctx)
    assert f"rodadas previstas: {N_RUNS}   ok: {N_RUNS}" in out
    assert "tabelas: 14 conferidas, completas" in out
    assert "Nada fora do esperado." in out
    found = rows(ctx)
    assert len(found) == N_RUNS and {r["status"] for r in found.values()} == {"ok"}
    assert found["sub-CBR903_ses-3.long.sub-CBR903"]["stage"] == "long"
    assert found["sub-CBR901"]["stage"] == "base"


def test_done_runs_with_signs_of_error_are_suspect(ctx):
    fs = ctx["fs"]
    # 1. FreeSurfer's log ends in ERRORS although recon-all.done is there
    fs_tree.write_run(fs, "sub-CBR901_ses-1", result="errors",
                      error="ERROR: mris_ca_label failed on /Users/someone/x/y/z/w.annot")
    # 2. a recon-all.error left next to recon-all.done
    fs_tree.write_run(fs, "sub-CBR902_ses-2", error_file=True)
    # 3. the batch got an error code for a run that has recon-all.done (seen
    #    in a real re-run); the newest batch run wins
    batch_recon_log(ctx, "20261201-090000", "[FAILED(rc=1)] sub-CBR905_ses-1\n")
    batch_recon_log(ctx, "20261130-090000", "[OK] sub-CBR905_ses-1\n")
    out = check(ctx)
    found = rows(ctx)
    assert found["sub-CBR901_ses-1"]["status"] == "suspeita"
    assert "termina com ERROS" in found["sub-CBR901_ses-1"]["reason"]
    assert found["sub-CBR901_ses-1"]["last_step"] == "Cortical Parc 3"
    assert ".../y/z/w.annot" in found["sub-CBR901_ses-1"]["error_line"]
    assert "/Users/someone" not in ctx["tsv"].read_text()
    assert found["sub-CBR902_ses-2"]["status"] == "suspeita"
    assert "ha recon-all.error" in found["sub-CBR902_ses-2"]["reason"]
    assert found["sub-CBR905_ses-1"]["status"] == "suspeita"
    assert "codigo de erro 1" in found["sub-CBR905_ses-1"]["reason"]
    assert found["sub-CBR905_ses-1"]["batch"] == "codigo 1 (20261201-090000)"
    assert "suspeitas: 3" in out
    assert "SUSPEITAS E ERROS" in out and "sub-CBR905_ses-1 (cross, suspeita)" in out
    assert "Nada fora do esperado." not in out


def test_failed_missing_and_running_runs(ctx):
    import shutil
    fs = ctx["fs"]
    shutil.rmtree(fs / "sub-CBR903_ses-3.long.sub-CBR903")            # never ran
    (fs / "sub-CBR903_ses-2.long.sub-CBR903" / "scripts" / "recon-all.done").unlink()
    fs_tree.write_run(fs, "sub-CBR905_ses-2.long.sub-CBR905", done=False, result="errors")
    (fs / "sub-CBR904_ses-1" / "scripts" / "recon-all.done").unlink()
    (fs / "sub-CBR904_ses-1" / "scripts" / "IsRunning.lh+rh").write_text(
        f"SUBJECT sub-CBR904_ses-1\nPROCESSID {os.getpid()}\n")
    out = check(ctx)
    found = rows(ctx)
    assert found["sub-CBR903_ses-3.long.sub-CBR903"]["status"] == "faltando"
    assert found["sub-CBR903_ses-2.long.sub-CBR903"]["status"] == "faltando"
    assert found["sub-CBR905_ses-2.long.sub-CBR905"]["status"] == "erro"
    assert found["sub-CBR904_ses-1"]["status"] == "rodando"
    assert "FALTANDO: sub-CBR903_ses-2.long.sub-CBR903, sub-CBR903_ses-3.long" in out


def test_values_out_of_the_ordinary_go_first_in_the_visual_qc(tmp_path):
    projects = s.make_projects(tmp_path)
    fs = fs_tree.make_study(projects / "CBR", STUDY, seed=3,
                            holes={"sub-CBR902_ses-1": 180})
    # eTIV 9% off in one session of sub-CBR903 (bad Talairach registration)
    aseg = fs / "sub-CBR903_ses-2" / "stats" / "aseg.stats"
    text = aseg.read_text().splitlines()
    for i, line in enumerate(text):
        if line.startswith("# Measure EstimatedTotalIntraCranialVol"):
            parts = line.split(", ")
            parts[3] = f"{float(parts[3]) * 1.09:.6f}"
            text[i] = ", ".join(parts)
    aseg.write_text("\n".join(text) + "\n")
    proc = s.run("verificar_freesurfer.py", "CBR", s.env_for(projects))
    out = proc.stdout
    assert "OLHAR PRIMEIRO NO QC VISUAL" in out
    assert "sub-CBR902_ses-1: buracos na superficie muito acima dos demais" in out
    assert "sub-CBR903: volume intracraniano (eTIV) difere mais de 5% entre as sessoes" in out
    assert "180" not in out                        # no measures on screen (photo)
    with open(projects / "CBR" / "bids" / "derivatives" / "qc" /
              "verificacao_freesurfer.tsv", newline="") as f:
        found = {r["fs_id"]: r for r in csv.DictReader(f, delimiter="\t")}
    assert found["sub-CBR902_ses-1"]["qc_first"].startswith("buracos na superficie: 180")
    assert "eTIV difere" in found["sub-CBR903_ses-1"]["qc_first"]
    assert found["sub-CBR902_ses-1"]["status"] == "ok"    # a flag is not an error


def test_tables_checked_for_missing_rows_and_bad_cells(ctx):
    assert tables(ctx).returncode == 0
    lh = ctx["fs"] / "stats" / "long" / "lh.aparc.thickness.tsv"
    lines = lh.read_text().splitlines()
    lh.write_text("\n".join(lines[:-1]) + "\n")                       # a row missing
    rh = ctx["fs"] / "stats" / "cross" / "rh.aparc.area.tsv"
    lines = rh.read_text().splitlines()
    cells = lines[1].split("\t")
    cells[1] = "nan"
    rh.write_text("\n".join([lines[0], "\t".join(cells)] + lines[2:]) + "\n")
    (ctx["fs"] / "stats" / "cross" / "lh.aparc.volume.tsv").unlink()
    out = check(ctx)
    assert "TABELAS COM PROBLEMA:" in out
    assert "long/lh.aparc.thickness.tsv: faltam 1 rodada(s)" in out
    assert "cross/rh.aparc.area.tsv: 1 linha(s) com celula vazia ou nao numerica" in out
    assert "tabela cross/lh.aparc.volume.tsv nao existe" in out


def test_aseg_table_retried_with_all_segs_and_old_tables_moved(ctx):
    stats = ctx["fs"] / "stats"
    stats.mkdir(parents=True)
    (stats / "aseg_volumes.tsv").write_text("old mixed table\n")
    proc = tables(ctx, ("STUB_ASEG_SEGS", "1"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "trying again with --all-segs" in proc.stdout
    assert "same segmentations" in proc.stdout          # FreeSurfer's message shown
    assert (stats / "cross" / "aseg_volumes.tsv").is_file()
    assert not (stats / "aseg_volumes.tsv").exists()
    old = list(stats.glob("antigas_*/aseg_volumes.tsv"))
    assert len(old) == 1 and old[0].read_text() == "old mixed table\n"


def test_old_failed_table_step_stops_counting_once_tables_are_complete(ctx):
    sys.path.insert(0, str(s.CODE))
    batch_summary(ctx, failed=("stats",))
    out = check(ctx)
    assert "ultimo batch: FAILED (stats)" in out
    assert "Nada fora do esperado." not in out          # tables not made yet
    assert tables(ctx).returncode == 0
    out = check(ctx)
    assert "as tabelas ja foram refeitas e estao completas" in out
    assert "Nada fora do esperado." in out
    # a failed recon step still counts
    batch_summary(ctx, failed=("recon", "stats"))
    assert "Nada fora do esperado." not in check(ctx)
    # a batch older than the newest run does not count at all
    batch_summary(ctx, failed=("recon",), finished="2001-01-01T00:00:00")
    assert "Nada fora do esperado." in check(ctx)


def test_nothing_written_with_no_write(ctx):
    check(ctx, "--no-write")
    assert not ctx["tsv"].exists()


def test_done_run_missing_key_outputs_is_suspect_and_left_out_of_that_table(ctx):
    (ctx["fs"] / "sub-CBR902_ses-1" / "stats" / "lh.aparc.stats").unlink()
    proc = tables(ctx)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert ("[warn] cross/lh.aparc.thickness.tsv: left out (no stats file): "
            "sub-CBR902_ses-1") in proc.stdout
    rh = (ctx["fs"] / "stats" / "cross" / "rh.aparc.area.tsv").read_text()
    assert "sub-CBR902_ses-1" in rh                       # other tables keep it
    out = check(ctx)
    found = rows(ctx)
    assert found["sub-CBR902_ses-1"]["status"] == "suspeita"
    assert "faltam lh.aparc.stats" in found["sub-CBR902_ses-1"]["reason"]
    assert "cross/lh.aparc.thickness.tsv: faltam 1 rodada(s), ex.: sub-CBR902_ses-1" in out
    assert found["sub-CBR901"]["status"] == "ok"          # bases are not held to it

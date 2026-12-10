"""
verificar_freesurfer.py
=======================

Automatic, read-only check of every FreeSurfer run of a project: did each
recon-all really finish well, are the tables complete, and which sessions
should a person look at first in the visual QC. Nothing is run or changed.

    python code/verificar_freesurfer.py --project CBR

For each expected run (cross, base and long: the plan of run_recon_long.py) it
reads
  * scripts/recon-all.done, recon-all.error and IsRunning.*;
  * the end of scripts/recon-all.log and recon-all-status.log: the last
    "finished without error" / "exited with ERRORS" line, the last step
    (#@# ...) and, when it did not end well, the last error line;
  * the recon logs of the batch runs (logs/batch/<run>/NN_recon.log): the last
    "[OK]" / "[FAILED(rc=N)]" line of each FreeSurfer id, so a recon-all that
    returned an error code while leaving recon-all.done behind is caught;
and classifies the run:
  ok        recon-all.done and nothing says it failed;
  suspeita  recon-all.done exists BUT FreeSurfer's log ends in ERRORS, a
            recon-all.error is there too, the last batch that ran it got an
            error code, or (cross and long) a key output is missing
            (stats/aseg.stats, ?h.aparc.stats, mri/aparc+aseg.mgz): leave it
            out of analyses until a person decides;
  erro      no recon-all.done, and an error marker;
  rodando   recon-all is running on it now;
  faltando  never ran, or started and stopped without any marker.

Among the finished cross runs it also flags values out of the ordinary, which
make a session worth reviewing FIRST in the visual QC (they are not errors):
  * SurfaceHoles (topological defects before the fix) far above the others:
    above median + 3.5 x 1.4826 x MAD and at least 1.5 x the median;
  * eTIV differing more than 5 % between the sessions of one person (it should
    not change; a large difference points to a bad Talairach registration).

And it checks the tables of extract_fs_stats.py (stats/cross and stats/long):
each finished run must be one row of every table, with numbers in every cell.

Output: bids/derivatives/qc/verificacao_freesurfer.tsv (one row per run, with
the values) and, on screen, a short summary in Portuguese with study codes
only (no measures, so a photo of the screen can be shared). run_batch.py,
progresso.py and relatorio_analise.py call verify() from here.
"""

import argparse
import contextlib
import csv
import glob
import io
import os
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

import paths
import run_recon_long as rrl
import extract_fs_stats as efs
from qc_intensity import CROSS, LONG, parse_measures

STATUSES = ("ok", "suspeita", "erro", "rodando", "faltando")
TSV_NAME = "verificacao_freesurfer.tsv"
TSV_COLUMNS = ["fs_id", "subject", "session", "stage", "status", "reason",
               "freesurfer_log", "last_step", "error_line", "batch",
               "surface_holes", "etiv", "qc_first"]
TAIL_BYTES = 256 * 1024
RESULT_OK = re.compile(r"finished without error", re.IGNORECASE)
RESULT_ERR = re.compile(r"exited with ERRORS", re.IGNORECASE)
STEP_LINE = re.compile(r"^#@#\s*(.*?)\s*(?:\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b.*)?$")
ERROR_LINE = re.compile(r"^\s*ERROR|ERROR:|Segmentation fault|Abort trap|Bus error|"
                        r"No such file or directory|command not found|Killed\b|"
                        r"Assertion failed")
BATCH_LINE = re.compile(r"\[(OK|FAILED\(rc=(-?\d+)\))\]\s+(\S+)")
BATCH_RUN = re.compile(r"^\d{8}-\d{6}(-\d+)?$")
HOLES_Z, HOLES_RATIO, ETIV_PCT = 3.5, 1.5, 5.0
# What a finished cross or long run must hold for the tables and the analyses.
KEY_OUTPUTS = ("stats/aseg.stats", "stats/lh.aparc.stats", "stats/rh.aparc.stats",
               "mri/aparc+aseg.mgz")


# ---------------------------------------------------------------------------
# reading the files of one run
# ---------------------------------------------------------------------------

def tail_lines(path, nbytes=TAIL_BYTES):
    """The last lines of a (possibly large) text file, or None if unreadable."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            data = f.read()
    except OSError:
        return None
    return data.decode("utf-8", "replace").splitlines()


def short(text, limit=200):
    """One line for a report: long absolute paths cut to their last parts (no
    user or machine folders), at most `limit` characters."""
    text = " ".join(str(text).split())
    text = re.sub(r"(?:/[^/\s:'\"]+){4,}",
                  lambda m: ".../" + "/".join(m.group(0).split("/")[-3:]), text)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def read_logs(folder, stage_log=None):
    """What FreeSurfer's own logs say about the last run in this folder:
    {'log': bool, 'result': 'ok' | 'erros' | None, 'step': str, 'error': str}."""
    out = {"log": False, "result": None, "step": "", "error": ""}
    errors = []
    for name in ("recon-all.log", "recon-all-status.log"):
        lines = tail_lines(os.path.join(folder, "scripts", name))
        if lines is None:
            continue
        out["log"] = out["log"] or name == "recon-all.log"
        for line in lines:
            if RESULT_OK.search(line):
                out["result"], errors = "ok", []
            elif RESULT_ERR.search(line):
                out["result"] = "erros"
            elif line.startswith("#@#") and not line.startswith("#@#%#"):
                m = STEP_LINE.match(line.strip())
                if m and m.group(1):
                    out["step"] = m.group(1)
            elif name == "recon-all.log" and ERROR_LINE.search(line):
                errors.append(line)
    if stage_log and out["result"] != "ok":
        for line in tail_lines(stage_log) or []:
            if ERROR_LINE.search(line) and not RESULT_ERR.search(line):
                errors.append(line)
    if out["result"] != "ok" and errors:
        out["error"] = short(errors[-1])
    return out


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


def is_running(folder):
    for marker in glob.glob(os.path.join(folder, "scripts", "IsRunning.*")):
        try:
            m = re.search(r"PROCESSID\s+(\d+)", Path(marker).read_text(errors="replace"))
        except OSError:
            continue
        if m and pid_alive(int(m.group(1))):
            return True
    return False


def batch_recon_results(batch_dir):
    """{fs_id: {'ok': bool, 'rc': int | None, 'run': name}}: the last line about
    each FreeSurfer id in the recon logs of the batch runs (newest wins)."""
    results = {}
    if not os.path.isdir(batch_dir):
        return results
    for run in sorted(p for p in os.listdir(batch_dir) if BATCH_RUN.match(p)):
        for log in sorted(glob.glob(os.path.join(batch_dir, run, "*_recon.log"))):
            try:
                with open(log, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        m = BATCH_LINE.search(line)
                        if m:
                            results[m.group(3)] = {
                                "ok": m.group(1) == "OK",
                                "rc": int(m.group(2)) if m.group(2) else None,
                                "run": run}
            except OSError:
                continue
    return results


def last_batch(batch_dir):
    """The last batch summary (last_summary.tsv) as {'result', 'started',
    'finished', 'failed_steps', 'path'}, or None."""
    path = os.path.join(batch_dir, "last_summary.tsv")
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
    except OSError:
        return None
    info = {r.get("item"): r for r in rows if r.get("section") == "run"}
    if "result" not in info:
        return None
    return {"result": info["result"].get("status", ""),
            "started": info.get("started", {}).get("detail", ""),
            "finished": info.get("finished", {}).get("detail", ""),
            "failed_steps": [r.get("step", "") for r in rows
                             if r.get("section") == "step" and r.get("status") == "failed"],
            "path": os.path.join(batch_dir, "last_summary.md")}


def expected_runs(bids_root, fs_dir):
    """[(fs_id, stage)] of every run the project's recon plan foresees."""
    with contextlib.redirect_stdout(io.StringIO()):
        tree = rrl.discover(str(bids_root))
        plan = rrl.build_plan(tree, str(fs_dir), "none", 1)
    return [(fs_id, stage) for stage in ("cross", "base", "long")
            for _label, fs_id, _cmd in plan[stage]]


def ids_of(fs_id):
    """(subject, session) of a FreeSurfer id ('' for the session of a base)."""
    m = LONG.match(fs_id) or CROSS.match(fs_id)
    if m:
        return m.group(1), m.group(2)
    return fs_id, ""


# ---------------------------------------------------------------------------
# classifying
# ---------------------------------------------------------------------------

def classify(fs_dir, fs_id, stage, batch):
    """One row of the check for this run."""
    subject, session = ids_of(fs_id)
    row = {"fs_id": fs_id, "subject": subject, "session": session, "stage": stage,
           "status": "", "reason": "", "freesurfer_log": "", "last_step": "",
           "error_line": "", "batch": "", "surface_holes": "", "etiv": "",
           "qc_first": ""}
    folder = os.path.join(fs_dir, fs_id)
    b = batch.get(fs_id)
    if b:
        row["batch"] = "ok" if b["ok"] else f"codigo {b['rc']} ({b['run']})"
    if not os.path.isdir(folder):
        row.update(status="faltando", reason="nunca rodou")
        return row
    if is_running(folder):
        row.update(status="rodando", reason="recon-all rodando agora")
        return row
    scripts = os.path.join(folder, "scripts")
    done = os.path.isfile(os.path.join(scripts, "recon-all.done"))
    error_file = os.path.isfile(os.path.join(scripts, "recon-all.error"))
    log = read_logs(folder, os.path.join(fs_dir, "logs", f"{fs_id}.{stage}.log"))
    row["freesurfer_log"] = {"ok": "terminou sem erro", "erros": "saiu com ERROS",
                             None: "sem linha final" if log["log"] else "sem recon-all.log"
                             }[log["result"]]
    row["last_step"], row["error_line"] = log["step"], log["error"]
    reasons = []
    if error_file:
        reasons.append("ha recon-all.error")
    if log["result"] == "erros":
        reasons.append("o log do FreeSurfer termina com ERROS")
    if b and not b["ok"]:
        reasons.append(f"o batch registrou codigo de erro {b['rc']}")
    if done and stage in ("cross", "long"):
        missing = [k.split("/")[-1] for k in KEY_OUTPUTS
                   if not os.path.isfile(os.path.join(folder, k))]
        if missing:
            reasons.append("faltam " + ", ".join(missing))
    if done:
        row["status"] = "suspeita" if reasons else "ok"
        if reasons:
            reasons.append("mas ha recon-all.done")
    elif reasons:
        row["status"] = "erro"
    else:
        row["status"] = "faltando"
        reasons.append("comecou e parou sem recon-all.done nem recon-all.error")
    row["reason"] = "; ".join(reasons)
    if done:
        aseg = os.path.join(folder, "stats", "aseg.stats")
        measures = parse_measures(aseg) if os.path.isfile(aseg) else {}
        if "SurfaceHoles" in measures:
            row["surface_holes"] = int(measures["SurfaceHoles"])
        if "eTIV" in measures:
            row["etiv"] = round(measures["eTIV"], 1)
    return row


def flag_outliers(rows):
    """Mark, in rows['qc_first'], the finished cross runs with values out of the
    ordinary. Returns [(fs_id, text)] for the summary (no values in the text)."""
    cross = [r for r in rows if r["stage"] == "cross" and r["status"] in ("ok", "suspeita")]
    flags = []
    holes = [r["surface_holes"] for r in cross if r["surface_holes"] != ""]
    if len(holes) >= 5:
        med = statistics.median(holes)
        mad = statistics.median(abs(h - med) for h in holes)
        limit = med + HOLES_Z * 1.4826 * mad if mad > 0 else 2 * med
        for r in cross:
            h = r["surface_holes"]
            if h != "" and h > limit and h >= HOLES_RATIO * med and h > 0:
                r["qc_first"] = f"buracos na superficie: {h} (mediana {med:g})"
                flags.append((r["fs_id"], "buracos na superficie muito acima dos demais"))
    by_subject = {}
    for r in cross:
        if r["etiv"] != "":
            by_subject.setdefault(r["subject"], []).append(r)
    for subject, runs in sorted(by_subject.items()):
        if len(runs) < 2:
            continue
        values = [r["etiv"] for r in runs]
        med = statistics.median(values)
        spread = 100.0 * (max(values) - min(values)) / med if med else 0.0
        if spread > ETIV_PCT:
            for r in runs:
                note = f"eTIV difere {spread:.1f}% entre as sessoes desta pessoa"
                r["qc_first"] = "; ".join(x for x in (r["qc_first"], note) if x)
            flags.append((subject, f"volume intracraniano (eTIV) difere mais de "
                                   f"{ETIV_PCT:g}% entre as sessoes"))
    return flags


def read_table(path):
    """(header, rows) of a FreeSurfer table (tab or space separated)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = [ln.rstrip("\n") for ln in f if ln.strip()]
    if not lines:
        return [], []
    sep = "\t" if "\t" in lines[0] else None
    split = (lambda ln: ln.split("\t")) if sep else (lambda ln: ln.split())
    return split(lines[0]), [split(ln) for ln in lines[1:]]


def check_tables(rows, stats_dir, measures=efs.MEASURES):
    """Problems of the tables of extract_fs_stats.py, as short Portuguese texts
    (study codes at most). Returns (n_tables_checked, [problem, ...])."""
    problems, checked = [], 0
    finished = {g: sorted(r["fs_id"] for r in rows
                          if r["status"] in ("ok", "suspeita") and r["stage"] == g)
                for g in efs.GROUPS}
    for group in efs.GROUPS:
        if not finished[group]:
            continue
        names = efs.table_names(measures)
        absent = [n for n in names if not os.path.isfile(os.path.join(stats_dir, group, n))]
        if len(absent) == len(names):
            problems.append(f"{group}: nenhuma tabela (a extracao ainda nao foi feita "
                            "neste formato)")
            continue
        for name in names:
            path = os.path.join(stats_dir, group, name)
            if name in absent:
                problems.append(f"tabela {group}/{name} nao existe")
                continue
            checked += 1
            header, body = read_table(path)
            in_table = {r[0] for r in body if r}
            missing = [i for i in finished[group] if i not in in_table]
            if missing:
                problems.append(f"{group}/{name}: faltam {len(missing)} rodada(s), "
                                f"ex.: {', '.join(missing[:3])}")
            bad = 0
            for r in body:
                if len(r) != len(header):
                    bad += 1
                    continue
                for cell in r[1:]:
                    try:
                        value = float(cell)
                    except ValueError:
                        bad += 1
                        break
                    if value != value:          # NaN
                        bad += 1
                        break
            if bad:
                problems.append(f"{group}/{name}: {bad} linha(s) com celula vazia "
                                "ou nao numerica")
    return checked, problems


# ---------------------------------------------------------------------------
# the whole check
# ---------------------------------------------------------------------------

def verify(fs_dir=None, bids_root=None, batch_dir=None, outliers=True, tables=True):
    """Check every expected run. Returns a dict:
    rows, counts {status: n}, flags [(id, text)], batch (last summary or None),
    batch_relevant (the last batch ran after the newest recon-all.done),
    tables_checked, table_problems, when."""
    fs_dir = str(fs_dir or paths.FREESURFER_DIR)
    bids_root = str(bids_root or paths.BIDS_ROOT)
    batch_dir = str(batch_dir or paths.BATCH_DIR)
    batch = batch_recon_results(batch_dir)
    rows = [classify(fs_dir, fs_id, stage, batch)
            for fs_id, stage in expected_runs(bids_root, fs_dir)]
    flags = flag_outliers(rows) if outliers else []
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    summary = last_batch(batch_dir)
    relevant = False
    if summary and summary.get("finished"):
        newest = max((os.path.getmtime(os.path.join(fs_dir, r["fs_id"], "scripts",
                                                    "recon-all.done"))
                      for r in rows if r["status"] in ("ok", "suspeita")), default=0)
        try:
            finished = datetime.fromisoformat(summary["finished"]).timestamp()
            relevant = finished + 60 >= newest
        except ValueError:
            relevant = False
    checked, problems = (check_tables(rows, os.path.join(fs_dir, "stats"))
                         if tables else (0, []))
    return {"rows": rows, "counts": counts, "flags": flags, "batch": summary,
            "batch_relevant": relevant, "tables_checked": checked,
            "table_problems": problems, "when": datetime.now()}


def batch_failed(result):
    """The last batch, run after the newest recon-all.done, did not end OK for a
    reason this check does not settle by itself: a failed table step ('stats')
    no longer counts once the tables were checked and found complete."""
    b = result["batch"]
    if not (result["batch_relevant"] and b and b["result"] not in ("OK", "")):
        return False
    steps = set(b["failed_steps"])
    if result["tables_checked"] and not result["table_problems"]:
        steps.discard("stats")
    return bool(steps) or not b["failed_steps"]


def problems(result):
    """True if something needs a person before the analysis: a suspect or
    failed run, incomplete tables, or a failed last batch (see batch_failed)."""
    c = result["counts"]
    return bool(c["suspeita"] or c["erro"] or result["table_problems"]
                or batch_failed(result))


def excluded_subjects(result):
    """Subjects with a suspect or failed run: left out of the analyses."""
    return sorted({r["subject"] for r in result["rows"]
                   if r["status"] in ("suspeita", "erro")})


def write_tsv(result, path=None):
    """Write the check (only when it changed: a batch with nothing new must not
    touch bids/)."""
    path = Path(path or paths.QC_FILE.parent / TSV_NAME)
    buffer = io.StringIO()
    w = csv.DictWriter(buffer, fieldnames=TSV_COLUMNS, delimiter="\t",
                       lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows(result["rows"])
    text = buffer.getvalue()
    try:
        if path.read_text(encoding="utf-8") == text:
            return path
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def fmt_when(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return iso or "?"


def summary_lines(result, project=None, limit=12):
    """The check in Portuguese, codes only (no measures)."""
    project = project or paths.PROJECT_NAME
    c, rows = result["counts"], result["rows"]
    lines = [f"VERIFICACAO DO FREESURFER - {project}  ({result['when']:%d/%m/%Y %H:%M})",
             f"  rodadas previstas: {len(rows)}   ok: {c['ok']}   suspeitas: {c['suspeita']}"
             f"   erro: {c['erro']}   faltando: {c['faltando']}   rodando: {c['rodando']}"]
    b = result["batch"]
    if b:
        steps = f" ({', '.join(b['failed_steps'])})" if b["failed_steps"] else ""
        fixed = (b["result"] not in ("OK", "") and result["batch_relevant"]
                 and not batch_failed(result))
        lines.append(f"  ultimo batch: {b['result']}{steps}, terminou {fmt_when(b['finished'])}"
                     + ("; as tabelas ja foram refeitas e estao completas" if fixed else ""))
    bad = [r for r in rows if r["status"] in ("suspeita", "erro")]
    if bad:
        lines.append("  SUSPEITAS E ERROS (ficam fora das analises ate alguem decidir):")
        for r in bad[:limit]:
            lines.append(f"    {r['fs_id']} ({r['stage']}, {r['status']}): {r['reason']}")
            detail = [f"FreeSurfer: {r['freesurfer_log']}"]
            if r["last_step"]:
                detail.append(f"ultima etapa: {r['last_step']}")
            lines.append("      " + "; ".join(detail))
            if r["error_line"]:
                lines.append(f"      erro: {r['error_line']}")
        if len(bad) > limit:
            lines.append(f"    ... e mais {len(bad) - limit} (veja {TSV_NAME})")
    missing = [r["fs_id"] for r in rows if r["status"] == "faltando"]
    if missing:
        lines.append(f"  FALTANDO: {', '.join(missing[:8])}"
                     + (f" e mais {len(missing) - 8}" if len(missing) > 8 else ""))
    if result["flags"]:
        lines.append("  OLHAR PRIMEIRO NO QC VISUAL (valores fora do padrao):")
        for ident, text in result["flags"][:limit]:
            lines.append(f"    {ident}: {text}")
        if len(result["flags"]) > limit:
            lines.append(f"    ... e mais {len(result['flags']) - limit}")
    if result["tables_checked"] or result["table_problems"]:
        if result["table_problems"]:
            lines.append("  TABELAS COM PROBLEMA:")
            lines += [f"    {p}" for p in result["table_problems"][:limit]]
        else:
            lines.append(f"  tabelas: {result['tables_checked']} conferidas, completas")
    if not problems(result) and not missing and not result["flags"]:
        lines.append("  Nada fora do esperado.")
    return lines


def main():
    parser = argparse.ArgumentParser(
        description="Read-only check of every FreeSurfer run of the project.")
    parser.add_argument("--no-write", action="store_true",
                        help="Only print; do not write verificacao_freesurfer.tsv.")
    args = parser.parse_args()
    result = verify()
    print("\n".join(summary_lines(result)))
    if not args.no_write:
        path = write_tsv(result)
        try:
            path = path.relative_to(paths.PROJECT_ROOT)
        except ValueError:
            pass
        print(f"\n  detalhes (com os valores): {path}")


if __name__ == "__main__":
    main()

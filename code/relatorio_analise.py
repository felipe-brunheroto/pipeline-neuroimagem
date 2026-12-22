"""
relatorio_analise.py
====================

Exploratory analysis report of a project's FreeSurfer results, in Portuguese,
built ONLY from what the pipeline already produced: no image is processed and
nothing in bids/ is changed. Standard library only (the Mac Mini's Python has
no numpy), so it runs anywhere the pipeline runs.

    python code/relatorio_analise.py --project CBR
    python code/relatorio_analise.py --project CBR --out ~/Desktop/CBR_relatorio

Sections
  1. Resumo
  2. Amostra e modalidades: participants, sessions, and which MRI sequences
     exist (what each allows: a functional connectome needs resting-state BOLD,
     tractography needs DWI with gradient directions).
  3. Verificacao e controle de qualidade: verificar_freesurfer.py (suspect runs
     are left out of every analysis), SurfaceHoles, the visual QC record
     (qc_status.tsv; sessions marked 'fail' are left out) and, when
     qc_intensity.py has run, its white-matter intensity summary.
  4. Morfometria longitudinal: global measures and regional cortical thickness
     of the longitudinal stream (Reuter et al., 2012), each follow-up session
     against session 1 of the same person: mean % change, 95% CI, paired t-test
     (FDR for the regions).
  5. Conectoma morfometrico: a morphometric similarity network per session
     (Seidlitz et al., 2018): 68 Desikan-Killiany regions x 7 FreeSurfer
     features (area, grey volume, thickness, mean and Gaussian curvature,
     folding and curvature indices), z-scored across regions, Pearson r between
     regions. Group mean at session 1, change of regional strength, and how well
     each person's network identifies them at follow-up (fingerprinting).
  6. Multimodal: what exists per sequence and what it would take.
  7. Limitacoes e proximos passos, metodos, referencias.

Outputs (--out, default projects/<NAME>/relatorios/<YYYYMMDD-HHMM>/):
  relatorio_<NAME>.html   the report (any browser; Safari: File > Export as PDF)
  relatorio_<NAME>.pdf    when Google Chrome is installed (headless print)
  tabelas/*.tsv           the numbers behind every figure, per participant
  LEIA-ME.txt
Group figures carry no study codes; the codes appear only where a person must
act (suspect runs, sessions to review first). tabelas/ has one row per
participant: it stays in the lab (pendrive), never in a cloud service.
"""

import argparse
import base64
import contextlib
import csv
import gzip
import html
import io
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import zlib
from datetime import datetime
from pathlib import Path

import paths
import qc_status
import run_recon_long as rrl
import verificar_freesurfer as vf
from qc_intensity import CROSS, LONG, parse_measures, parse_stats_table

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

LOBES = [
    ("frontal", ["superiorfrontal", "rostralmiddlefrontal", "caudalmiddlefrontal",
                 "parsopercularis", "parstriangularis", "parsorbitalis",
                 "lateralorbitofrontal", "medialorbitofrontal", "precentral",
                 "paracentral", "frontalpole"]),
    ("parietal", ["superiorparietal", "inferiorparietal", "supramarginal",
                  "postcentral", "precuneus"]),
    ("temporal", ["superiortemporal", "middletemporal", "inferiortemporal", "bankssts",
                  "fusiform", "transversetemporal", "entorhinal", "temporalpole",
                  "parahippocampal"]),
    ("occipital", ["lateraloccipital", "lingual", "cuneus", "pericalcarine"]),
    ("cingulado", ["rostralanteriorcingulate", "caudalanteriorcingulate",
                   "posteriorcingulate", "isthmuscingulate"]),
    ("insula", ["insula"]),
]
LOBE_OF = {r: lobe for lobe, regions in LOBES for r in regions}
REGIONS = [f"{h}.{r}" for h in ("lh", "rh") for _lobe, rs in LOBES for r in rs]
HEMI_PT = {"lh": "E", "rh": "D"}
MSN_FEATURES = ["SurfArea", "GrayVol", "ThickAvg", "MeanCurv", "GausCurv",
                "FoldInd", "CurvInd"]


def _vol(*names):
    def get(run):
        total = 0.0
        for alternatives in names:
            value = next((run["vols"][n] for n in alternatives if n in run["vols"]), None)
            if value is None:
                return None
            total += value
        return total
    return get


def _mean_thickness(run):
    values = [v for v in run["mean_thickness"].values() if v is not None]
    return sum(values) / len(values) if len(values) == 2 else None


GLOBAL = [
    ("etiv", "Volume intracraniano estimado (eTIV)", "mm³",
     lambda run: run["measures"].get("eTIV")),
    ("cerebro", "Cérebro sem ventrículos", "mm³",
     lambda run: run["measures"].get("BrainSegVolNotVent")),
    ("cortex", "Substância cinzenta cortical", "mm³",
     lambda run: run["measures"].get("CortexVol")),
    ("sbranca", "Substância branca cerebral", "mm³",
     lambda run: run["measures"].get("CerebralWhiteMatterVol")),
    ("espessura", "Espessura cortical média", "mm", _mean_thickness),
    ("hipocampo", "Hipocampos (E + D)", "mm³",
     _vol(("Left-Hippocampus",), ("Right-Hippocampus",))),
    ("talamo", "Tálamos (E + D)", "mm³",
     _vol(("Left-Thalamus", "Left-Thalamus-Proper"),
          ("Right-Thalamus", "Right-Thalamus-Proper"))),
    ("ventriculos", "Ventrículos laterais (E + D)", "mm³",
     _vol(("Left-Lateral-Ventricle",), ("Right-Lateral-Ventricle",))),
]

# Light document palette: the validated reference slots of the dataviz method
# (slot 1 blue, slot 2 orange) and its blue <-> red diverging pair with a gray
# midpoint.
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, RED, MID = "#257de0", "#f47230", "#ec4647", "#efefef"
FAINT = "#b9b9b9"


# ---------------------------------------------------------------------------
# small statistics (standard library)
# ---------------------------------------------------------------------------

def _betacf(a, b, x):
    """Continued fraction of the incomplete beta function (Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return h


def betainc(a, b, x):
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t, df):
    """Two-sided p-value of Student's t."""
    if df <= 0 or t != t:
        return None
    if math.isinf(t):
        return 0.0
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def t_quantile_975(df):
    """t such that P(|T| > t) = 0.05 (bisection on t_two_sided_p)."""
    lo, hi = 0.0, 1000.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if t_two_sided_p(mid, df) > 0.05:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def describe(values):
    """{'n', 'mean', 'sd', 'lo', 'hi', 't', 'p'}: mean with 95% CI and the
    one-sample t-test against 0 (= paired test on differences)."""
    values = [v for v in values if v is not None and v == v]
    n = len(values)
    out = {"n": n, "mean": None, "sd": None, "lo": None, "hi": None, "t": None, "p": None}
    if not n:
        return out
    out["mean"] = statistics.fmean(values)
    if n < 2:
        return out
    sd = statistics.stdev(values)
    se = sd / math.sqrt(n)
    q = t_quantile_975(n - 1)
    out.update(sd=sd, lo=out["mean"] - q * se, hi=out["mean"] + q * se)
    if se > 0:
        out["t"] = out["mean"] / se
        out["p"] = t_two_sided_p(abs(out["t"]), n - 1)
    return out


def fdr(pvalues):
    """Benjamini-Hochberg q-values (None stays None)."""
    idx = [i for i, p in enumerate(pvalues) if p is not None]
    q = [None] * len(pvalues)
    m = len(idx)
    prev = 1.0
    for rank, i in reversed(list(enumerate(sorted(idx, key=lambda j: pvalues[j]), 1))):
        prev = min(prev, pvalues[i] * m / rank)
        q[i] = prev
    return q


def pearson(a, b):
    n = len(a)
    if n < 3:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    da = [x - ma for x in a]
    db = [y - mb for y in b]
    sa = math.sqrt(sum(x * x for x in da))
    sb = math.sqrt(sum(y * y for y in db))
    if sa == 0 or sb == 0:
        return None
    return sum(x * y for x, y in zip(da, db)) / (sa * sb)


# ---------------------------------------------------------------------------
# reading the FreeSurfer outputs
# ---------------------------------------------------------------------------

def ses_key(session):
    m = re.search(r"(\d+)", session or "")
    return (int(m.group(1)) if m else 10 ** 6, session or "")


def load_run(folder):
    """Measures of one finished FreeSurfer run, or None if a stats file is
    missing: {'measures', 'vols', 'mean_thickness', 'regions'}."""
    stats = os.path.join(folder, "stats")
    aseg = os.path.join(stats, "aseg.stats")
    if not os.path.isfile(aseg):
        return None
    run = {"measures": parse_measures(aseg),
           "vols": {str(r.get("StructName")): r.get("Volume_mm3")
                    for r in parse_stats_table(aseg)
                    if isinstance(r.get("Volume_mm3"), float)},
           "mean_thickness": {}, "regions": {}}
    for hemi in ("lh", "rh"):
        path = os.path.join(stats, f"{hemi}.aparc.stats")
        if not os.path.isfile(path):
            return None
        run["mean_thickness"][hemi] = parse_measures(path).get("MeanThickness")
        for r in parse_stats_table(path):
            name = str(r.get("StructName"))
            if name in LOBE_OF:
                run["regions"][f"{hemi}.{name}"] = r
    return run


def qc_failed_sessions(qc_file):
    return {(r["subject"], r["session"]) for r in qc_status.failed(str(qc_file))
            if r.get("kind") == "recon"}


def collect(fs_dir, check, qc_file):
    """Runs usable for analysis, after the exclusions. Returns
    {'cross': {(sub, ses): run}, 'long': {(sub, ses): run}, 'excluded': [...],
     'qc_failed': set, 'unreadable': [...]}."""
    excluded = set(vf.excluded_subjects(check))
    failed_qc = qc_failed_sessions(qc_file)
    data = {"cross": {}, "long": {}, "excluded": sorted(excluded),
            "qc_failed": failed_qc, "unreadable": []}
    for row in check["rows"]:
        if row["status"] != "ok" or row["stage"] not in ("cross", "long"):
            continue
        key = (row["subject"], row["session"])
        if row["subject"] in excluded or key in failed_qc:
            continue
        run = load_run(os.path.join(fs_dir, row["fs_id"]))
        if run is None:
            data["unreadable"].append(row["fs_id"])
            continue
        data[row["stage"]][key] = run
    return data


# ---------------------------------------------------------------------------
# modalities present in the dataset
# ---------------------------------------------------------------------------

def _bvec_directions(bvec_path):
    """Number of distinct non-zero gradient directions in a .bvec file."""
    try:
        rows = [[float(x) for x in line.split()]
                for line in Path(bvec_path).read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return 0
    if len(rows) != 3:
        return 0
    seen = set()
    for x, y, z in zip(*rows):
        if abs(x) + abs(y) + abs(z) > 1e-6:
            seen.add((round(x, 3), round(y, 3), round(z, 3)))
    return len(seen)


MODALITIES = [
    ("t1w", "T1 3D (MPRAGE)", "morfometria (FreeSurfer)"),
    ("t2w", "T2 3D", "razão T1w/T2w (indicador de mielina), após registro à T1"),
    ("flair", "FLAIR 3D", "lesões de substância branca (SAMSEG); já usada no FreeSurfer"),
    ("dwi_dir", "DWI com direções de gradiente", "DTI e tractografia: conectoma estrutural"),
    ("dwi_trace", "DWI clínica (traço) e mapa ADC", "difusividade (ADC) por região; "
                                                     "não permite tractografia"),
    ("swi", "SWI (magnitude e fase)", "suscetibilidade (QSM) e microssangramentos"),
    ("asl", "ASL (perfusão)", "fluxo sanguíneo cerebral regional"),
    ("bold", "fMRI (BOLD)", "conectividade funcional: conectoma funcional"),
    ("fmap", "Mapa de campo", "correção de distorção (fMRI/DWI)"),
]


def inventory(bids_root):
    """{modality: set of (sub, ses)} over the raw BIDS and scanner-derived maps."""
    found = {key: set() for key, _name, _use in MODALITIES}
    root = Path(bids_root)
    for ses_dir in sorted(root.glob("sub-*/ses-*")):
        key = (ses_dir.parent.name, ses_dir.name)
        for nii in ses_dir.glob("*/*.nii*"):
            datatype, name = nii.parent.name, nii.name
            suffix = re.sub(r"\.nii(\.gz)?$", "", name).split("_")[-1]
            if datatype == "anat" and "_ce-" not in name:
                kind = {"T1w": "t1w", "T2w": "t2w", "FLAIR": "flair"}.get(suffix)
                if kind:
                    found[kind].add(key)
            elif datatype == "dwi":
                bvec = re.sub(r"\.nii(\.gz)?$", ".bvec", str(nii))
                kind = "dwi_dir" if _bvec_directions(bvec) >= 6 else "dwi_trace"
                found[kind].add(key)
            elif datatype == "func" and suffix == "bold":
                found["bold"].add(key)
            elif datatype == "perf" and suffix == "asl":
                found["asl"].add(key)
            elif datatype == "swi":
                found["swi"].add(key)
            elif datatype == "fmap":
                found["fmap"].add(key)
    derived = root / "derivatives" / "scanner-derived"
    for nii in derived.glob("sub-*/ses-*/*/*.nii*"):
        key = (nii.parent.parent.parent.name, nii.parent.parent.name)
        category, name = nii.parent.name, nii.name.lower()
        if category == "dwi":
            found["dwi_trace"].add(key)
        elif category == "swi":
            found["swi"].add(key)
        elif category == "perf":
            found["asl"].add(key)
    asl_held = root / "sourcedata" / "asl"
    for nii in asl_held.glob("**/*.nii*"):
        parts = [p for p in nii.parts if p.startswith(("sub-", "ses-"))]
        if len(parts) >= 2:
            found["asl"].add((parts[0], parts[1]))
    return found


T1_PARAMS = [("ManufacturersModelName", "aparelho"), ("SoftwareVersions", "software"),
             ("MagneticFieldStrength", "campo (T)"), ("RepetitionTime", "TR (s)"),
             ("InversionTime", "TI (s)"), ("EchoTime", "TE (s)"), ("FlipAngle", "ângulo (°)"),
             ("SliceThickness", "espessura do corte (mm)"), ("shape", "matriz (voxels)")]


def nifti_shape(path):
    """(x, y, z) of a NIfTI-1 image (plain or gzip), or None."""
    try:
        opener = gzip.open if str(path).endswith(".gz") else open
        with opener(path, "rb") as f:
            header = f.read(348)
    except (OSError, EOFError):
        return None
    if len(header) < 348:
        return None
    for endian in "<>":
        if struct.unpack(endian + "i", header[:4])[0] == 348:
            dims = struct.unpack(endian + "8h", header[40:56])
            return tuple(dims[1:1 + max(0, min(dims[0], 3))])
    return None


def t1_protocols(bids_root):
    """{(sub, ses): {parameter: value}} of the T1w each FreeSurfer cross run
    used (the choice of run_recon_long.discover), from its JSON sidecar and
    NIfTI header."""
    with contextlib.redirect_stdout(io.StringIO()):
        tree = rrl.discover(str(bids_root))
    out = {}
    for sub, sessions in tree.items():
        for ses, roles in sessions.items():
            t1 = roles.get("T1w")
            if not t1:
                continue
            try:
                with open(re.sub(r"\.nii(\.gz)?$", ".json", t1), encoding="utf-8") as f:
                    sidecar = json.load(f)
            except (OSError, ValueError):
                sidecar = {}
            info = {key: sidecar[key] for key, _label in T1_PARAMS if key in sidecar}
            shape = nifti_shape(t1)
            if shape:
                info["shape"] = list(shape)
            out[(sub, ses)] = info
    return out


def fmt_param(value):
    if value is None:
        return "n/d"
    if isinstance(value, (list, tuple)):
        return "×".join(str(v) for v in value)
    if isinstance(value, float):
        return f"{value:g}".replace(".", ",")
    return str(value)


def protocol_differences(protocols):
    """[(subject, ['TR (s): ses-1 1,7; ses-2 2,3', ...])] for the people whose
    T1 was acquired differently between sessions."""
    by_subject = {}
    for (sub, ses), info in protocols.items():
        by_subject.setdefault(sub, {})[ses] = info
    out = []
    for sub, sessions in sorted(by_subject.items()):
        if len(sessions) < 2:
            continue
        diffs = []
        for key, label in T1_PARAMS:
            values = {ses: info.get(key) for ses, info in sessions.items()}
            if len({json.dumps(v) for v in values.values() if v is not None}) > 1:
                diffs.append(f"{label}: " + "; ".join(
                    f"{ses} {fmt_param(v)}"
                    for ses, v in sorted(values.items(), key=lambda kv: ses_key(kv[0]))))
        if diffs:
            out.append((sub, diffs))
    return out


# ---------------------------------------------------------------------------
# analyses
# ---------------------------------------------------------------------------

def by_subject(runs):
    subjects = {}
    for (sub, ses), run in runs.items():
        subjects.setdefault(sub, {})[ses] = run
    return subjects


def baseline_of(sessions):
    """The first session label of a person, if it is session 1."""
    first = sorted(sessions, key=ses_key)[0]
    return first if ses_key(first)[0] == 1 else None


def followups(long_runs):
    """{follow-up session label: [(sub, base_run, follow_run)]} with session 1
    as the baseline of each person."""
    pairs = {}
    for sub, sessions in sorted(by_subject(long_runs).items()):
        base = baseline_of(sessions)
        if not base:
            continue
        for ses in sorted(sessions, key=ses_key):
            if ses != base:
                pairs.setdefault(ses, []).append((sub, sessions[base], sessions[ses]))
    return dict(sorted(pairs.items(), key=lambda kv: ses_key(kv[0])))


def pct(new, old):
    if new is None or old in (None, 0):
        return None
    return 100.0 * (new - old) / old


def global_change(pairs):
    """[{measure, label, unit, session, n, mean, lo, hi, p}] per follow-up and
    measure, plus the per-participant rows for the table."""
    summary, per_person = [], []
    for ses, items in pairs.items():
        for key, label, unit, get in GLOBAL:
            changes = []
            for sub, base, follow in items:
                c = pct(get(follow), get(base))
                if c is not None:
                    changes.append(c)
                    per_person.append({"subject": sub, "session": ses, "measure": key,
                                       "baseline": _num(get(base)),
                                       "followup": _num(get(follow)),
                                       "pct_change": _num(c, 3)})
            d = describe(changes)
            summary.append(dict(d, measure=key, label=label, unit=unit, session=ses))
    return summary, per_person


def regional_change(items, feature="ThickAvg"):
    """[{region, n, mean, lo, hi, p, q}] of % change of a regional feature."""
    rows = []
    for region in REGIONS:
        changes = []
        for _sub, base, follow in items:
            b, f = base["regions"].get(region), follow["regions"].get(region)
            if b and f:
                c = pct(f.get(feature), b.get(feature))
                if c is not None:
                    changes.append(c)
        rows.append(dict(describe(changes), region=region))
    for row, q in zip(rows, fdr([r["p"] for r in rows])):
        row["q"] = q
    return rows


def msn(run):
    """68 x 68 morphometric similarity matrix of one run (None if incomplete)."""
    vectors = []
    for feature in MSN_FEATURES:
        column = []
        for region in REGIONS:
            value = run["regions"].get(region, {}).get(feature)
            if not isinstance(value, float):
                return None
            column.append(value)
        mean = statistics.fmean(column)
        sd = statistics.pstdev(column)
        if sd == 0:
            return None
        vectors.append([(v - mean) / sd for v in column])
    profiles = []
    for i in range(len(REGIONS)):
        x = [vectors[f][i] for f in range(len(MSN_FEATURES))]
        m = sum(x) / len(x)
        d = [v - m for v in x]
        norm = math.sqrt(sum(v * v for v in d))
        profiles.append([v / norm for v in d] if norm > 0 else None)
    n = len(REGIONS)
    matrix = [[1.0 if i == j else None for j in range(n)] for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if profiles[i] is None or profiles[j] is None:
                r = None
            else:
                r = sum(a * b for a, b in zip(profiles[i], profiles[j]))
            matrix[i][j] = matrix[j][i] = r
    return matrix


def strength(matrix):
    n = len(matrix)
    out = []
    for i in range(n):
        values = [matrix[i][j] for j in range(n) if j != i and matrix[i][j] is not None]
        out.append(statistics.fmean(values) if values else None)
    return out


def edges(matrix):
    n = len(matrix)
    return [matrix[i][j] for i in range(n) for j in range(i + 1, n)]


def connectome(long_runs, pairs):
    """MSN results: group mean at session 1, regional strength change for the
    main follow-up, and fingerprinting (session 1 vs last session)."""
    subjects = by_subject(long_runs)
    nets = {}
    for sub, sessions in subjects.items():
        for ses, run in sessions.items():
            m = msn(run)
            if m is not None:
                nets[(sub, ses)] = m
    out = {"n_networks": len(nets), "mean_baseline": None, "n_baseline": 0,
           "strength_change": [], "strength_rows": [], "fingerprint": None,
           "main_session": None}
    base_nets = [m for (sub, ses), m in nets.items()
                 if ses == baseline_of(subjects[sub])]
    if base_nets:
        n = len(REGIONS)
        mean = [[None] * n for _ in range(n)]
        for i in range(n):
            for j in range(n):
                vals = [m[i][j] for m in base_nets if m[i][j] is not None]
                mean[i][j] = statistics.fmean(vals) if vals else None
        out["mean_baseline"], out["n_baseline"] = mean, len(base_nets)
    for (sub, ses), m in sorted(nets.items()):
        for region, s in zip(REGIONS, strength(m)):
            out["strength_rows"].append({"subject": sub, "session": ses,
                                         "region": region, "strength": _num(s, 4)})
    main = main_followup(pairs)
    if main:
        out["main_session"] = main
        rows = []
        for idx, region in enumerate(REGIONS):
            deltas = []
            for sub, _b, _f in pairs[main]:
                b, f = nets.get((sub, baseline_of(subjects[sub]))), nets.get((sub, main))
                if b and f:
                    sb, sf = strength(b)[idx], strength(f)[idx]
                    if sb is not None and sf is not None:
                        deltas.append(sf - sb)
            rows.append(dict(describe(deltas), region=region))
        for row, q in zip(rows, fdr([r["p"] for r in rows])):
            row["q"] = q
        out["strength_change"] = rows
    # fingerprinting: session 1 network of each person against the last
    # session network of everyone
    firsts, lasts = {}, {}
    for sub, sessions in subjects.items():
        base = baseline_of(sessions)
        later = [s for s in sorted(sessions, key=ses_key) if s != base]
        if base and later and (sub, base) in nets and (sub, later[-1]) in nets:
            firsts[sub] = edges(nets[(sub, base)])
            lasts[sub] = edges(nets[(sub, later[-1])])
    if len(firsts) >= 3:
        hits, within, between = 0, [], []
        for s, e1 in firsts.items():
            scores = {t: pearson(e1, e2) for t, e2 in lasts.items()}
            scores = {t: v for t, v in scores.items() if v is not None}
            if not scores:
                continue
            if max(scores, key=scores.get) == s:
                hits += 1
            within += [v for t, v in scores.items() if t == s]
            between += [v for t, v in scores.items() if t != s]
        out["fingerprint"] = {"n": len(firsts), "hits": hits,
                              "within": statistics.fmean(within) if within else None,
                              "between": statistics.fmean(between) if between else None}
    return out


def main_followup(pairs):
    """The follow-up session with most pairs (the latest on ties)."""
    if not pairs:
        return None
    return max(pairs, key=lambda s: (len(pairs[s]), ses_key(s)))


def _num(value, digits=2):
    if value is None:
        return ""
    return f"{value:.{digits}f}"


# ---------------------------------------------------------------------------
# SVG charts (light document; native tooltips through <title>)
# ---------------------------------------------------------------------------

def esc(text):
    return html.escape(str(text), quote=True)


def fmt_br(value, digits=1):
    """Number in Brazilian notation (comma as the decimal separator)."""
    if value is None:
        return "n/d"
    text = f"{value:,.{digits}f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def nice_ticks(lo, hi, n=5):
    """Round ticks from <= lo to >= hi."""
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw * (1 - 1e-9))
    ticks = [round(math.floor(lo / step + 1e-9) * step, 10)]
    while ticks[-1] < hi - 1e-9 * step:
        ticks.append(round(ticks[-1] + step, 10))
    return ticks


def tick_digits(ticks):
    """Decimals that show every tick exactly (0 for whole numbers)."""
    for d in range(5):
        if all(abs(t * 10 ** d - round(t * 10 ** d)) < 1e-6 for t in ticks):
            return d
    return 4


def svg_open(width, height, label):
    return [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="{esc(label)}" xmlns="http://www.w3.org/2000/svg" '
            'font-family="system-ui, -apple-system, Segoe UI, sans-serif">']


def svg_strip(values, title, xlabel, flagged=(), width=640, height=150):
    """Dots of one measure per session, jittered; flagged ones in slot 2."""
    out = svg_open(width, height, title)
    vals = [(v, i in flagged) for i, v in enumerate(values) if v is not None]
    if not vals:
        return ""
    lo, hi = min(v for v, _f in vals), max(v for v, _f in vals)
    ticks = nice_ticks(lo, hi)
    lo, hi = ticks[0], ticks[-1]
    digits = tick_digits(ticks)
    left, right, top, base = 40, width - 20, 30, height - 40
    x = lambda v: left + (right - left) * (v - lo) / ((hi - lo) or 1)
    for t in ticks:
        out.append(f'<line x1="{x(t):.1f}" y1="{top}" x2="{x(t):.1f}" y2="{base}" '
                   f'stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{x(t):.1f}" y="{base + 16}" font-size="11" fill="{INK2}" '
                   f'text-anchor="middle">{fmt_br(t, digits)}</text>')
    out.append(f'<line x1="{left}" y1="{base}" x2="{right}" y2="{base}" stroke="{AXIS}"/>')
    out.append(f'<text x="{(left + right) / 2}" y="{height - 6}" font-size="11" '
               f'fill="{INK2}" text-anchor="middle">{esc(xlabel)}</text>')
    for k, (v, flag) in enumerate(vals):
        y = top + 8 + ((k * 37) % 29) * (base - top - 16) / 28
        color = ORANGE if flag else BLUE
        out.append(f'<circle cx="{x(v):.1f}" cy="{y:.1f}" r="4" fill="{color}" '
                   f'stroke="#ffffff" stroke-width="2"><title>{fmt_br(v, 1)}</title></circle>')
    if flagged:
        out.append(f'<circle cx="{left + 6}" cy="12" r="4" fill="{BLUE}"/>'
                   f'<text x="{left + 14}" y="16" font-size="11" fill="{INK2}">dentro do padrão</text>'
                   f'<circle cx="{left + 130}" cy="12" r="4" fill="{ORANGE}"/>'
                   f'<text x="{left + 138}" y="16" font-size="11" fill="{INK2}">olhar primeiro no QC</text>')
    out.append("</svg>")
    return "\n".join(out)


def svg_trajectories(title, sessions, people, means, width=320, height=210):
    """Small multiple: % of session 1 per person (thin gray) and the group mean
    with its 95% CI (blue line, light band)."""
    out = svg_open(width, height, title)
    ys = [y for line in people for _x, y in line] + \
         [v for m in means for v in (m["lo"], m["hi"], m["mean"]) if v is not None]
    if not ys:
        return ""
    lo, hi = min(ys + [100.0]), max(ys + [100.0])
    pad = (hi - lo) * 0.08 or 1
    ticks = nice_ticks(lo - pad, hi + pad, 4)
    lo, hi = ticks[0], ticks[-1]
    digits = tick_digits(ticks)
    left, right, top, base = 44, width - 14, 34, height - 30
    x = lambda i: left + (right - left) * (i / max(1, len(sessions) - 1))
    y = lambda v: base - (base - top) * (v - lo) / ((hi - lo) or 1)
    out.append(f'<text x="0" y="14" font-size="12.5" font-weight="600" fill="{INK}">'
               f'{esc(title)}</text>')
    for t in ticks:
        out.append(f'<line x1="{left}" y1="{y(t):.1f}" x2="{right}" y2="{y(t):.1f}" '
                   f'stroke="{GRID if t != 100 else AXIS}" stroke-width="1"/>')
        out.append(f'<text x="{left - 6}" y="{y(t) + 4:.1f}" font-size="10.5" fill="{INK2}" '
                   f'text-anchor="end">{fmt_br(t, digits)}</text>')
    for i, ses in enumerate(sessions):
        out.append(f'<text x="{x(i):.1f}" y="{base + 16}" font-size="10.5" fill="{INK2}" '
                   f'text-anchor="middle">{esc(ses)}</text>')
    for line in people:
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in line)
        if len(line) > 1:
            out.append(f'<polyline points="{pts}" fill="none" stroke="{FAINT}" '
                       'stroke-width="1" stroke-linejoin="round" stroke-linecap="round"/>')
    band = [(i, m) for i, m in enumerate(means) if m["lo"] is not None]
    if len(band) > 1:
        upper = " ".join(f"{x(i):.1f},{y(m['hi']):.1f}" for i, m in band)
        lower = " ".join(f"{x(i):.1f},{y(m['lo']):.1f}" for i, m in reversed(band))
        out.append(f'<polygon points="{upper} {lower}" fill="{BLUE}" fill-opacity="0.12"/>')
    pts = [(i, m) for i, m in enumerate(means) if m["mean"] is not None]
    if len(pts) > 1:
        out.append('<polyline points="' + " ".join(f"{x(i):.1f},{y(m['mean']):.1f}"
                                                   for i, m in pts)
                   + f'" fill="none" stroke="{BLUE}" stroke-width="2" '
                     'stroke-linejoin="round" stroke-linecap="round"/>')
    for i, m in pts:
        tip = f"{sessions[i]}: média {fmt_br(m['mean'], 1)}% (n = {m['n']})"
        out.append(f'<circle cx="{x(i):.1f}" cy="{y(m["mean"]):.1f}" r="4" fill="{BLUE}" '
                   f'stroke="#ffffff" stroke-width="2"><title>{esc(tip)}</title></circle>')
    out.append("</svg>")
    return "\n".join(out)


def region_label(region):
    hemi, name = region.split(".", 1)
    return f"{HEMI_PT[hemi]} {name}"


def svg_diverging_bars(rows, title, unit, top_n=20, width=640, digits=2):
    """Horizontal bars from zero, the top_n largest |mean|, with 95% CI
    whiskers; decreases in red, increases in blue."""
    rows = [r for r in rows if r["mean"] is not None]
    rows = sorted(rows, key=lambda r: abs(r["mean"]), reverse=True)[:top_n]
    rows.sort(key=lambda r: r["mean"])
    if not rows:
        return ""
    bar, gap = 12, 6
    top = 26
    height = top + len(rows) * (bar + gap) + 34
    ext = [v for r in rows for v in (r["lo"], r["hi"], r["mean"]) if v is not None] + [0.0]
    ticks = nice_ticks(min(ext), max(ext), 5)
    lo, hi = ticks[0], ticks[-1]
    tdigits = tick_digits(ticks)
    left, right = 210, width - 70
    x = lambda v: left + (right - left) * (v - lo) / ((hi - lo) or 1)
    out = svg_open(width, height, title)
    base_y = top + len(rows) * (bar + gap)
    for t in ticks:
        out.append(f'<line x1="{x(t):.1f}" y1="{top - 4}" x2="{x(t):.1f}" y2="{base_y}" '
                   f'stroke="{GRID if t else AXIS}" stroke-width="1"/>')
        out.append(f'<text x="{x(t):.1f}" y="{base_y + 15}" font-size="10.5" fill="{INK2}" '
                   f'text-anchor="middle">{fmt_br(t, tdigits)}</text>')
    out.append(f'<text x="{(left + right) / 2}" y="{base_y + 30}" font-size="11" '
               f'fill="{INK2}" text-anchor="middle">{esc(unit)}</text>')
    for k, r in enumerate(rows):
        yy = top + k * (bar + gap)
        x0, x1 = sorted((x(0), x(r["mean"])))
        color = RED if r["mean"] < 0 else BLUE
        radius = min(4, max(0.0, (x1 - x0) / 2))
        tip = (f"{region_label(r['region'])}: {fmt_br(r['mean'], digits)} "
               f"(IC95% {fmt_br(r['lo'], digits)} a {fmt_br(r['hi'], digits)}; n = {r['n']})")
        out.append(f'<text x="{left - 8}" y="{yy + bar - 2}" font-size="11" fill="{INK}" '
                   f'text-anchor="end">{esc(region_label(r["region"]))}</text>')
        out.append(f'<rect x="{x0:.1f}" y="{yy}" width="{max(1.0, x1 - x0):.1f}" '
                   f'height="{bar}" rx="{radius:.1f}" fill="{color}">'
                   f'<title>{esc(tip)}</title></rect>')
        if r["lo"] is not None:
            cy = yy + bar / 2
            out.append(f'<line x1="{x(r["lo"]):.1f}" y1="{cy}" x2="{x(r["hi"]):.1f}" '
                       f'y2="{cy}" stroke="{INK}" stroke-width="1"/>')
        label_x = x(max(r["mean"], r["hi"] if r["hi"] is not None else r["mean"], 0)) + 6
        out.append(f'<text x="{label_x:.1f}" y="{yy + bar - 2}" font-size="10.5" '
                   f'fill="{INK2}">{fmt_br(r["mean"], digits)}</text>')
    out.append("</svg>")
    return "\n".join(out)


def mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(p + (q - p) * t):02x}" for p, q in zip(a, b))


def diverging_color(r):
    if r is None:
        return "#ffffff"
    r = max(-1.0, min(1.0, r))
    return mix(MID, RED, r) if r >= 0 else mix(MID, BLUE, -r)


def png_bytes(width, height, pixel):
    """A small RGB PNG (standard library only); pixel(x, y) -> (r, g, b)."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixel(x, y))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def svg_heatmap(matrix, title, cell=6):
    """Group-mean similarity matrix, regions ordered by hemisphere and lobe. The
    cells are one PNG (a 68 x 68 grid of SVG rects would weigh ~0.7 MB); the
    values ride on a transparent layer for the hover tooltip."""
    n = len(matrix)
    left, top = 92, 20
    size = n * cell
    width, height = left + size + 90, top + size + 40
    out = svg_open(width, height, title)
    colors = [[rgb(diverging_color(matrix[i][j])) for j in range(n)] for i in range(n)]
    image = base64.b64encode(png_bytes(size, size,
                                       lambda x, y: colors[y // cell][x // cell])).decode()
    out.append(f'<image x="{left}" y="{top}" width="{size}" height="{size}" '
               f'href="data:image/png;base64,{image}" preserveAspectRatio="none" '
               'style="image-rendering:pixelated"/>')
    start = 0
    for hemi in ("lh", "rh"):
        for lobe, regions in LOBES:
            k = len(regions)
            mid = top + (start + k / 2) * cell
            out.append(f'<text x="{left - 6}" y="{mid + 3:.1f}" font-size="9.5" '
                       f'fill="{INK2}" text-anchor="end">{HEMI_PT[hemi]} {lobe}</text>')
            if start:
                out.append(f'<line x1="{left}" y1="{top + start * cell}" '
                           f'x2="{left + size}" y2="{top + start * cell}" stroke="#ffffff" '
                           'stroke-width="1"/>')
                out.append(f'<line x1="{left + start * cell}" y1="{top}" '
                           f'x2="{left + start * cell}" y2="{top + size}" stroke="#ffffff" '
                           'stroke-width="1"/>')
            start += k
    half = top + size / 2
    out.append(f'<line x1="{left}" y1="{half}" x2="{left + size}" y2="{half}" '
               f'stroke="{INK}" stroke-width="1"/>')
    out.append(f'<line x1="{left + size / 2}" y1="{top}" x2="{left + size / 2}" '
               f'y2="{top + size}" stroke="{INK}" stroke-width="1"/>')
    values = ",".join("" if v is None else f"{v:.2f}" for row in matrix for v in row)
    labels = "|".join(region_label(r) for r in REGIONS)
    out.append(f'<rect class="hm-hit" x="{left}" y="{top}" width="{size}" height="{size}" '
               f'fill="transparent" data-n="{n}" data-labels="{esc(labels)}" '
               f'data-r="{values}"/>')
    # colour scale
    lx = left + size + 24
    for k in range(41):
        r = 1 - k / 20
        out.append(f'<rect x="{lx}" y="{top + k * size / 41:.1f}" width="12" '
                   f'height="{size / 41 + 0.5:.1f}" fill="{diverging_color(r)}"/>')
    for r, label in ((1, "+1"), (0, "0"), (-1, "−1")):
        yy = top + (1 - r) / 2 * size
        out.append(f'<text x="{lx + 18}" y="{yy + 4:.1f}" font-size="10.5" '
                   f'fill="{INK2}">{label}</text>')
    out.append(f'<text x="{lx - 2}" y="{top + size + 18}" font-size="10.5" '
               f'fill="{INK2}">r de Pearson</text>')
    out.append("</svg>")
    return "\n".join(out)


# Hover tooltip of the heatmap (the other charts use the SVG <title>).
SCRIPT = """
(function () {
  var tip = document.createElement('div');
  tip.className = 'tip';
  document.body.appendChild(tip);
  Array.prototype.forEach.call(document.querySelectorAll('.hm-hit'), function (hit) {
    var n = +hit.getAttribute('data-n');
    var labels = hit.getAttribute('data-labels').split('|');
    var r = hit.getAttribute('data-r').split(',');
    hit.addEventListener('mousemove', function (e) {
      var b = hit.getBoundingClientRect();
      var j = Math.floor((e.clientX - b.left) / b.width * n);
      var i = Math.floor((e.clientY - b.top) / b.height * n);
      if (i < 0 || j < 0 || i >= n || j >= n) { tip.style.display = 'none'; return; }
      var v = r[i * n + j];
      tip.textContent = labels[i] + ' \u00d7 ' + labels[j] + ': r = '
        + (v === '' ? 'n/d' : v.replace('.', ','));
      tip.style.display = 'block';
      tip.style.left = (e.pageX + 12) + 'px';
      tip.style.top = (e.pageY + 12) + 'px';
    });
    hit.addEventListener('mouseleave', function () { tip.style.display = 'none'; });
  });
})();
"""


# ---------------------------------------------------------------------------
# the document
# ---------------------------------------------------------------------------

CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #f9f9f9; color: #191919;
       font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 820px; margin: 0 auto; background: #ffffff; padding: 40px 48px 56px; }
h1 { font-size: 24px; line-height: 1.25; margin: 0 0 6px; }
h2 { font-size: 18px; margin: 34px 0 10px; padding-top: 8px;
     border-top: 1px solid #e7e7e7; }
h3 { font-size: 15px; margin: 22px 0 6px; }
p, li { max-width: 72ch; }
.sub { color: #666666; margin: 0 0 4px; }
.meta { color: #666666; font-size: 12.5px; }
.aviso { border-left: 3px solid #f2a600; background: #fff8e6; padding: 10px 14px;
         margin: 16px 0; font-size: 13.5px; }
.tiles { display: flex; flex-wrap: wrap; gap: 12px; margin: 12px 0; }
.tile { flex: 1 1 170px; border: 1px solid rgba(11,11,11,0.10); border-radius: 8px;
        padding: 10px 12px; }
.tile .label { color: #666666; font-size: 12.5px; }
.tile .value { font-size: 24px; font-weight: 600; }
.tile .note { color: #666666; font-size: 12px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 14px; font-size: 12.5px; }
th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid #e7e7e7;
         vertical-align: top; }
th { color: #666666; font-weight: 600; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.grid { display: flex; flex-wrap: wrap; gap: 8px 22px; }
figure { margin: 12px 0 18px; break-inside: avoid; }
figcaption { color: #666666; font-size: 12.5px; margin-top: 4px; max-width: 72ch; }
.legend { color: #666666; font-size: 12.5px; display: flex; gap: 16px; align-items: center; }
.key { display: inline-block; width: 18px; height: 0; border-top: 2px solid; margin-right: 6px;
       vertical-align: middle; }
.refs li { font-size: 12.5px; }
.tip { position: absolute; display: none; pointer-events: none; background: #ffffff;
       border: 1px solid rgba(11,11,11,0.10); border-radius: 6px; padding: 4px 8px;
       font-size: 12px; box-shadow: 0 2px 8px rgba(0,0,0,0.12); }
code { font-size: 12.5px; }
@page { size: A4; margin: 14mm 12mm; }
@media print {
  body { background: #ffffff; }
  main { max-width: none; padding: 0; }
  h2 { break-after: avoid; }
  table, .tiles { break-inside: avoid; }
}
"""


def table(header, rows, numeric=()):
    out = ["<table><thead><tr>"]
    for i, h in enumerate(header):
        out.append(f'<th class="{"num" if i in numeric else ""}">{esc(h)}</th>')
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>" + "".join(
            f'<td class="{"num" if i in numeric else ""}">{esc(c)}</td>'
            for i, c in enumerate(row)) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def tile(label, value, note=""):
    return (f'<div class="tile"><div class="label">{esc(label)}</div>'
            f'<div class="value">{esc(value)}</div>'
            + (f'<div class="note">{esc(note)}</div>' if note else "") + "</div>")


def p_text(p):
    if p is None:
        return "n/d"
    return "< 0,001" if p < 0.001 else fmt_br(p, 3)


def git_version():
    try:
        return subprocess.run(["git", "-C", str(paths.REPO_ROOT), "rev-parse", "--short",
                               "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def fs_versions(fs_dir, check):
    stamps = {}
    for row in check["rows"]:
        if row["status"] != "ok":
            continue
        f = os.path.join(fs_dir, row["fs_id"], "scripts", "build-stamp.txt")
        try:
            stamp = Path(f).read_text(errors="replace").strip()
        except OSError:
            continue
        stamps[stamp] = stamps.get(stamp, 0) + 1
    return stamps


def qc_intensity_summary(qc_dir):
    """Rows of qc-intensidade/sessions.tsv, or []."""
    path = os.path.join(qc_dir, "sessions.tsv")
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f, delimiter="\t"))
    except OSError:
        return []


def to_float(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value else None


def build(project, title, fs_dir, bids_root, qc_file, batch_dir):
    """All the numbers of the report: (context dict)."""
    check = vf.verify(fs_dir=fs_dir, bids_root=bids_root, batch_dir=batch_dir)
    data = collect(fs_dir, check, qc_file)
    pairs = followups(data["long"])
    glob_summary, glob_people = global_change(pairs)
    main = main_followup(pairs)
    thickness = regional_change(pairs[main]) if main else []
    net = connectome(data["long"], pairs)
    inv = inventory(bids_root)
    protocols = t1_protocols(bids_root)
    qc_rows = qc_status.load(str(qc_file))
    finished_cross = [r for r in check["rows"] if r["stage"] == "cross"
                      and r["status"] in ("ok", "suspeita")]
    reviewed = {(s, ses) for (s, ses, kind), r in qc_rows.items() if kind == "recon"}
    return {"project": project, "title": title, "check": check, "data": data,
            "pairs": pairs, "global": glob_summary, "global_people": glob_people,
            "main": main, "thickness": thickness, "net": net, "inventory": inv,
            "t1_protocols": protocols, "t1_diffs": protocol_differences(protocols),
            "qc_rows": qc_rows, "finished_cross": finished_cross,
            "reviewed": reviewed, "fs_versions": fs_versions(fs_dir, check),
            "qc_intensity": qc_intensity_summary(
                os.path.join(bids_root, "derivatives", "qc-intensidade")),
            "now": datetime.now(), "git": git_version()}


def render(ctx):
    """The report as one HTML document (Portuguese)."""
    c = ctx
    check, data, pairs, net = c["check"], c["data"], c["pairs"], c["net"]
    counts = check["counts"]
    sessions_all = sorted({(r["subject"], r["session"]) for r in check["rows"]
                           if r["stage"] == "cross"})
    subjects_all = sorted({s for s, _ in sessions_all})
    per_subject = {}
    for s, _ses in sessions_all:
        per_subject[s] = per_subject.get(s, 0) + 1
    multi = sorted(s for s, n in per_subject.items() if n >= 2)
    long_subjects = sorted({s for s, _ in data["long"]})
    out = ["<!DOCTYPE html>", '<html lang="pt-BR"><head><meta charset="utf-8">',
           f"<title>{esc(c['project'])}: relatório exploratório</title>",
           f"<style>{CSS}</style></head><body><main>"]
    out.append(f"<h1>{esc(c['title'])}: relatório exploratório de neuroimagem estrutural</h1>")
    out.append('<p class="sub">Morfometria longitudinal, conectoma morfométrico e '
               'inventário multimodal, a partir do FreeSurfer já processado</p>')
    stamps = "; ".join(f"{k} ({v} rodadas)" for k, v in c["fs_versions"].items()) or "n/d"
    out.append(f'<p class="meta">Gerado em {c["now"]:%d/%m/%Y %H:%M} no computador de '
               f'processamento. Pipeline {esc(c["git"])}. FreeSurfer: {esc(stamps)}.</p>')
    out.append('<div class="aviso"><strong>Documento exploratório.</strong> Os números '
               'vêm direto do FreeSurfer, antes de terminar o controle de qualidade visual; '
               'não incluem dados clínicos nem correção para comparações múltiplas (salvo '
               'onde indicado). Servem para planejar a análise, não para conclusões.</div>')

    # ---- 1. resumo -----------------------------------------------------------
    out.append("<h2>1. Resumo</h2><ul>")
    out.append(f"<li>{len(subjects_all)} participantes e {len(sessions_all)} sessões de RM; "
               f"{len(multi)} participantes com duas ou mais sessões.</li>")
    out.append(f"<li>Verificação automática: {counts['ok']} de {len(check['rows'])} "
               f"rodadas do FreeSurfer sem sinal de erro; {counts['suspeita']} suspeita(s), "
               f"{counts['erro']} com erro, {counts['faltando']} faltando.")
    if data["excluded"]:
        out.append(f" Ficaram fora das análises: {esc(', '.join(data['excluded']))}.")
    out.append("</li>")
    n_rev = len({k for k in c["reviewed"]
                 if k in {(r["subject"], r["session"]) for r in c["finished_cross"]}})
    out.append(f"<li>Controle de qualidade visual: {n_rev} de {len(c['finished_cross'])} "
               "sessões revisadas.</li>")
    main = c["main"]
    thick = next((g for g in c["global"] if g["measure"] == "espessura"
                  and g["session"] == main), None)
    if thick and thick["mean"] is not None:
        out.append(f"<li>Da sessão 1 para a {esc(main)} ({thick['n']} pares), a espessura "
                   f"cortical média variou {fmt_br(thick['mean'], 2)}% (IC95% "
                   f"{fmt_br(thick['lo'], 2)} a {fmt_br(thick['hi'], 2)}).</li>")
    fp = net["fingerprint"]
    if fp:
        out.append(f"<li>Conectoma morfométrico: a rede da sessão 1 de cada pessoa "
                   f"reconheceu a mesma pessoa na última sessão em {fp['hits']} de "
                   f"{fp['n']} casos (ao acaso, seria 1 em {fp['n']}).</li>")
    inv = c["inventory"]
    gaps = []
    if not inv["bold"]:
        gaps.append("fMRI em repouso (conectoma funcional)")
    if not inv["dwi_dir"]:
        gaps.append("DWI com direções de gradiente (tractografia)")
    if c["t1_diffs"]:
        out.append(f"<li>{len(c['t1_diffs'])} participante(s) com a T1 adquirida com "
                   "parâmetros diferentes entre as sessões (seção 2): neles, parte da "
                   "mudança medida pode vir do protocolo.</li>")
    if gaps:
        out.append("<li>O protocolo não tem " + " nem ".join(gaps) + ": essas análises "
                   "não são possíveis com os exames atuais.</li>")
    out.append("</ul>")

    # ---- 2. amostra -----------------------------------------------------------
    out.append("<h2>2. Amostra e modalidades</h2>")
    dist = {}
    for n in per_subject.values():
        dist[n] = dist.get(n, 0) + 1
    out.append(table(["Sessões por participante", "Participantes"],
                     [[str(k), str(v)] for k, v in sorted(dist.items())], numeric=(1,)))
    by_label = {}
    for _s, ses in sessions_all:
        by_label[ses] = by_label.get(ses, 0) + 1
    out.append(table(["Sessão", "Exames"], [[k, str(v)] for k, v in
                                           sorted(by_label.items(), key=lambda kv: ses_key(kv[0]))],
                     numeric=(1,)))
    out.append("<h3>Sequências disponíveis</h3>")
    total_sessions = len({k for keys in inv.values() for k in keys} | set(sessions_all)) or 1
    rows = []
    for key, name, use in MODALITIES:
        n = len(inv[key])
        rows.append([name, f"{n} de {total_sessions}", use if n else "não adquirida"])
    out.append(table(["Sequência", "Sessões", "O que permite"], rows, numeric=(1,)))
    out.append("<p>Contagem feita nos arquivos do BIDS (DWI com direções = arquivo "
               "<code>.bvec</code> com 6 ou mais direções distintas).</p>")
    out.append("<h3>Protocolo da T1 entre as sessões</h3>")
    if not any(c["t1_protocols"].values()):
        out.append("<p>Parâmetros não disponíveis (as T1 não têm o arquivo JSON).</p>")
    elif c["t1_diffs"]:
        out.append(table(["Participante", "O que muda entre as sessões"],
                         [[sub, "; ".join(d)] for sub, d in c["t1_diffs"]]))
        out.append("<p>Mudanças de protocolo alteram as medidas do FreeSurfer por si só. "
                   "Nesses participantes, a mudança entre sessões deve ser lida com "
                   "cautela (ou analisada à parte).</p>")
    else:
        out.append("<p>A T1 usada pelo FreeSurfer tem os mesmos parâmetros em todas as "
                   "sessões de cada participante (aparelho, software, TR, TI, TE, ângulo, "
                   "espessura do corte e matriz).</p>")

    # ---- 3. verificação e QC --------------------------------------------------
    out.append("<h2>3. Verificação e controle de qualidade</h2>")
    out.append(table(["Situação", "Rodadas"],
                     [[k, str(counts[k])] for k in vf.STATUSES], numeric=(1,)))
    bad = [r for r in check["rows"] if r["status"] in ("suspeita", "erro")]
    if bad:
        out.append("<h3>Rodadas com sinal de erro (fora das análises)</h3>")
        out.append(table(["Rodada", "Etapa", "Situação", "Motivo", "Log do FreeSurfer"],
                         [[r["fs_id"], r["stage"], r["status"], r["reason"],
                           "; ".join(x for x in (r["freesurfer_log"], r["last_step"],
                                                 r["error_line"]) if x)] for r in bad]))
    b = check["batch"]
    if b:
        out.append(f"<p>Último processamento automático (batch): <strong>{esc(b['result'])}"
                   f"</strong>, terminou {esc(vf.fmt_when(b['finished']))}"
                   + (f"; etapas com falha: {esc(', '.join(b['failed_steps']))}"
                      if b["failed_steps"] else "") + ".</p>")
    if check["table_problems"]:
        out.append("<p>Tabelas do FreeSurfer com problema: "
                   + esc("; ".join(check["table_problems"])) + ".</p>")
    elif check["tables_checked"]:
        out.append(f"<p>Tabelas do FreeSurfer: {check['tables_checked']} conferidas, "
                   "todas completas (cada rodada terminada é uma linha, só números).</p>")
    cross_rows = [r for r in check["rows"] if r["stage"] == "cross"
                  and r["surface_holes"] != ""]
    if cross_rows:
        flagged = {i for i, r in enumerate(cross_rows) if "buracos" in r["qc_first"]}
        out.append("<figure>" + svg_strip([r["surface_holes"] for r in cross_rows],
                                          "Buracos na superfície por sessão",
                                          "buracos topológicos antes da correção (SurfaceHoles)",
                                          flagged)
                   + "<figcaption>Cada ponto é uma sessão (rodada cross). Muitos buracos "
                     "costumam indicar imagem ruim ou superfície com defeito; em laranja, "
                     "as sessões bem acima das demais, para olhar primeiro.</figcaption>"
                     "</figure>")
    first = [r for r in check["rows"] if r["qc_first"]]
    if first:
        out.append("<h3>Olhar primeiro no QC visual</h3>")
        out.append(table(["Rodada", "Por quê"], [[r["fs_id"], r["qc_first"]] for r in first]))
    pending = len(c["finished_cross"]) - n_rev
    out.append(f"<p>QC visual (<code>qc_status.tsv</code>): {n_rev} sessões revisadas, "
               f"{pending} pendentes, {len(data['qc_failed'])} reprovadas (fora das "
               "análises). A revisão é feita no menu dos alunos, item C.</p>")
    qi = c["qc_intensity"]
    if qi:
        diffs = [to_float(r.get("norm_wm_poles_minus_centre")) for r in qi]
        valid = [d for d in diffs if d is not None]
        flagged = {i for i, d in enumerate(diffs) if d is not None and abs(d) > 5}
        out.append("<h3>Uniformidade de intensidade (qc_intensity.py)</h3>")
        out.append("<figure>" + svg_strip(diffs, "Substância branca: polos menos centro",
                                          "diferença de intensidade (norm.mgz, alvo 110)",
                                          flagged)
                   + f"<figcaption>{len(valid)} sessões medidas. Perto de 0 é o esperado; "
                     "valores além de ±5 sugerem viés de campo residual nos polos "
                     "(frontal, temporal, orbitofrontal) e pedem olhar a segmentação "
                     "dessas regiões.</figcaption></figure>")

    # ---- 4. morfometria longitudinal ---------------------------------------------
    out.append("<h2>4. Morfometria longitudinal</h2>")
    if not pairs:
        out.append("<p>Não há participantes com a sessão 1 e uma sessão seguinte entre as "
                   "rodadas longitudinais sem problema.</p>")
    else:
        labels = sorted({ses for _s, ses in data["long"]}, key=ses_key)
        out.append(f"<p>Rodadas longitudinais (FreeSurfer <em>long</em>) de "
                   f"{len(long_subjects)} participantes. Cada valor é a porcentagem da "
                   "sessão 1 da mesma pessoa (100 = sem mudança). Linhas cinza: cada "
                   "participante; azul: média e intervalo de confiança de 95%.</p>")
        out.append('<p class="legend"><span><span class="key" style="border-color:'
                   f'{BLUE}"></span>média (IC 95%)</span><span><span class="key" '
                   f'style="border-color:{FAINT}"></span>cada participante</span></p>')
        charts = []
        subjects = by_subject(data["long"])
        for key, label, unit, get in GLOBAL:
            people = []
            per_ses = {ses: [] for ses in labels}
            for sub, sessions in subjects.items():
                base = baseline_of(sessions)
                if not base or get(sessions[base]) in (None, 0):
                    continue
                line = []
                for i, ses in enumerate(labels):
                    if ses in sessions and get(sessions[ses]) is not None:
                        v = 100.0 * get(sessions[ses]) / get(sessions[base])
                        line.append((i, v))
                        per_ses[ses].append(v)
                if len(line) > 1:
                    people.append(line)
            means = [dict(describe(per_ses[ses])) for ses in labels]
            charts.append(svg_trajectories(label, labels, people, means))
        out.append('<div class="grid">' + "".join(f"<figure>{ch}</figure>" for ch in charts
                                                  if ch) + "</div>")
        rows = []
        for g in c["global"]:
            rows.append([g["label"], g["session"], str(g["n"]), fmt_br(g["mean"], 2),
                         f"{fmt_br(g['lo'], 2)} a {fmt_br(g['hi'], 2)}", p_text(g["p"])])
        out.append("<h3>Mudança em relação à sessão 1</h3>")
        out.append(table(["Medida", "Sessão", "n", "Média (%)", "IC 95% (%)", "p"],
                         rows, numeric=(2, 3, 5)))
        out.append("<p>Teste t pareado (mudança diferente de zero), sem correção para as "
                   "oito medidas. O eTIV serve de controle: no fluxo longitudinal ele deve "
                   "ficar praticamente constante.</p>")
        if c["t1_diffs"]:
            out.append("<p>Incluídos acima, com T1 diferente entre sessões (seção 2): "
                       + esc(", ".join(sub for sub, _d in c["t1_diffs"])) + ".</p>")
        if c["thickness"]:
            n_sig = sum(1 for r in c["thickness"] if r.get("q") is not None and r["q"] < 0.05)
            out.append(f"<h3>Espessura cortical por região: sessão 1 para {esc(main)}</h3>")
            out.append("<figure>" + svg_diverging_bars(
                c["thickness"], "Mudança de espessura por região",
                "mudança média da espessura (%), com IC 95%")
                + f"<figcaption>As 20 regiões (de 68, atlas Desikan-Killiany) com maior "
                  f"mudança média, em {len(pairs[main])} pares. Vermelho: afinamento; azul: "
                  f"espessamento. {n_sig} região(ões) com q &lt; 0,05 após correção FDR. "
                  "Todas as regiões estão em <code>tabelas/espessura_regional.tsv</code>."
                  "</figcaption></figure>")

    # ---- 5. conectoma morfométrico ------------------------------------------------
    out.append("<h2>5. Conectoma morfométrico</h2>")
    out.append("<p>Sem fMRI nem DWI com direções, a forma de estudar redes com este "
               "protocolo é pela <strong>similaridade morfométrica</strong> (Seidlitz et al., "
               "2018): em cada sessão, cada uma das 68 regiões corticais recebe 7 medidas do "
               "FreeSurfer (área, volume de substância cinzenta, espessura, curvaturas média "
               "e gaussiana, índices de dobramento e de curvatura), padronizadas entre as "
               "regiões; a semelhança entre duas regiões é a correlação entre esses perfis. "
               "O resultado é uma rede individual por sessão, que pode mudar com o "
               "tratamento.</p>")
    if net["mean_baseline"]:
        out.append("<figure>" + svg_heatmap(net["mean_baseline"],
                                            "Rede morfométrica média na sessão 1")
                   + f"<figcaption>Média de {net['n_baseline']} redes individuais na sessão 1 "
                     "(regiões ordenadas por hemisfério e lobo; E = esquerdo, D = direito). "
                     "Vermelho: regiões com perfis parecidos; azul: perfis opostos."
                     "</figcaption></figure>")
    tiles = []
    if fp:
        tiles.append(tile("Identificação pela própria rede",
                          f"{fp['hits']} de {fp['n']}",
                          f"sessão 1 contra a última sessão; acaso = 1 de {fp['n']}"))
        tiles.append(tile("Semelhança da rede da mesma pessoa", fmt_br(fp["within"], 2),
                          "r médio entre sessão 1 e última sessão"))
        tiles.append(tile("Semelhança entre pessoas diferentes", fmt_br(fp["between"], 2),
                          "r médio entre redes de pessoas distintas"))
    if tiles:
        out.append('<div class="tiles">' + "".join(tiles) + "</div>")
        out.append("<p>Se a rede da mesma pessoa é bem mais parecida entre sessões do que "
                   "com a de outras pessoas, a medida é individual e estável o bastante para "
                   "acompanhar mudanças (lógica do <em>fingerprinting</em>, Finn et al., "
                   "2015).</p>")
    if net["strength_change"]:
        out.append(f"<h3>Força regional na rede: sessão 1 para {esc(net['main_session'])}</h3>")
        out.append("<figure>" + svg_diverging_bars(
            net["strength_change"], "Mudança da força regional",
            "mudança da força regional (r médio com as demais regiões)", digits=3)
            + "<figcaption>Força regional = semelhança média de uma região com as outras "
              "67. Vermelho: a região ficou menos parecida com o resto do córtex; azul: "
              "mais parecida. As 20 maiores mudanças médias.</figcaption></figure>")
    if not (net["mean_baseline"] or fp):
        out.append("<p>Ainda não há redes suficientes (são necessárias rodadas "
                   "longitudinais completas).</p>")
    out.append("<p>Próximo passo metodológico: a versão MIND (Sebenius et al., 2023), mais "
               "robusta, usa a distribuição dos valores em cada vértice da superfície em vez "
               "das médias regionais; precisa ler as superfícies do FreeSurfer (nibabel).</p>")

    # ---- 6. multimodal -------------------------------------------------------------
    out.append("<h2>6. Multimodal: o que existe e o que daria para fazer</h2>")
    rows = []
    plan = {
        "t2w": "registrar a T2 à T1 (bbregister) e medir T1w/T2w por região",
        "flair": "ligar o SAMSEG no CBR (cerca de 30 min por sessão)",
        "dwi_trace": "registrar o mapa ADC à T1 e medir a difusividade por estrutura "
                     "(cortes axiais clínicos: mais confiável em estruturas grandes)",
        "swi": "QSM de eco único com a fase salva (processamento especializado)",
        "asl": "poucos exames; precisa do físico (M0, supressão de fundo)",
        "bold": "fMRIPrep + XCP-D (como no CogAging)",
        "dwi_dir": "QSIPrep / tractografia (como no CogAging)",
    }
    for key, name, use in MODALITIES:
        if key in ("t1w", "fmap"):
            continue
        n = len(inv[key])
        rows.append([name, str(n), use if n else "não adquirida",
                     plan.get(key, "") if n else "incluir no protocolo"])
    out.append(table(["Sequência", "Sessões", "Medida possível", "O que falta"], rows,
                     numeric=(1,)))
    out.append("<p>Essas medidas regionais podem entrar como novas características na rede "
               "morfométrica (seção 5), o que daria uma rede multimodal. Para um conectoma "
               "estrutural ou funcional nos próximos exames, o protocolo precisaria incluir "
               "fMRI em repouso e DWI com várias direções de gradiente.</p>")

    # ---- 7. limitações, métodos, referências -----------------------------------------
    out.append("<h2>7. Limitações e próximos passos</h2><ul>")
    out.append("<li>Sem dados clínicos: datas e esquemas de quimioterapia, testes "
               "cognitivos e grupo controle ainda não estão ligados às medidas.</li>")
    out.append("<li>QC visual incompleto: as sessões ainda não revisadas entram nas análises; "
               "as reprovadas e as rodadas suspeitas ficam de fora.</li>")
    out.append("<li>Muitas comparações: os valores de p da seção 4 não são corrigidos, "
               "exceto o FDR das regiões.</li>")
    out.append("<li>Intervalos entre sessões variam entre participantes; aqui só a ordem das "
               "sessões é usada.</li>")
    if c["t1_diffs"]:
        out.append("<li>Participantes com T1 adquirida de outro modo em alguma sessão "
                   "continuam nas análises; vale repetir sem eles.</li>")
    out.append("</ul>")
    out.append("<h3>Métodos</h3><p>FreeSurfer 8, fluxo longitudinal (Reuter et al., 2012), "
               "atlas Desikan-Killiany (Desikan et al., 2006). Mudança percentual de cada "
               "pessoa em relação à sessão 1; média, IC 95% pela distribuição t e teste t "
               "pareado; FDR de Benjamini e Hochberg (1995) nas 68 regiões. Rede "
               "morfométrica: 7 características por região, padronizadas entre regiões em "
               "cada sessão, correlação de Pearson entre regiões (Seidlitz et al., 2018). "
               "Identificação: correlação entre as 2.278 arestas da rede da sessão 1 e as "
               "da última sessão de cada participante. Exclusões: participantes com rodada "
               "suspeita ou com erro na verificação automática e sessões reprovadas no QC "
               "visual. Cálculos em Python (biblioteca padrão), no computador de "
               "processamento; nenhuma imagem saiu dele.</p>")
    out.append('<h3>Referências</h3><ol class="refs">'
               "<li>Benjamini Y, Hochberg Y. Controlling the false discovery rate. J R Stat "
               "Soc B. 1995;57(1):289-300.</li>"
               "<li>Desikan RS, et al. An automated labeling system for subdividing the human "
               "cerebral cortex on MRI scans into gyral based regions of interest. "
               "NeuroImage. 2006;31(3):968-80.</li>"
               "<li>Finn ES, et al. Functional connectome fingerprinting. Nat Neurosci. "
               "2015;18(11):1664-71.</li>"
               "<li>Reuter M, et al. Within-subject template estimation for unbiased "
               "longitudinal image analysis. NeuroImage. 2012;61(4):1402-18.</li>"
               "<li>Sebenius I, et al. Robust estimation of cortical similarity networks from "
               "brain MRI. Nat Neurosci. 2023;26(8):1461-71.</li>"
               "<li>Seidlitz J, et al. Morphometric similarity networks detect microscale "
               "cortical organization and predict inter-individual cognitive variation. "
               "Neuron. 2018;97(1):231-47.</li></ol>")
    out.append(f"</main><script>{SCRIPT}</script></body></html>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# tables and PDF
# ---------------------------------------------------------------------------

def write_rows(path, rows, columns):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, delimiter="\t", lineterminator="\n",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def write_tables(ctx, folder):
    os.makedirs(folder, exist_ok=True)
    vf.write_tsv(ctx["check"], os.path.join(folder, "verificacao_freesurfer.tsv"))
    write_rows(os.path.join(folder, "mudanca_global_por_participante.tsv"),
               ctx["global_people"],
               ["subject", "session", "measure", "baseline", "followup", "pct_change"])
    write_rows(os.path.join(folder, "mudanca_global_resumo.tsv"),
               [{"measure": g["measure"], "session": g["session"], "n": g["n"],
                 "mean_pct": _num(g["mean"], 3), "ci95_low": _num(g["lo"], 3),
                 "ci95_high": _num(g["hi"], 3), "p": _num(g["p"], 4)}
                for g in ctx["global"]],
               ["measure", "session", "n", "mean_pct", "ci95_low", "ci95_high", "p"])
    write_rows(os.path.join(folder, "espessura_regional.tsv"),
               [{"region": r["region"], "session": ctx["main"], "n": r["n"],
                 "mean_pct": _num(r["mean"], 3), "ci95_low": _num(r["lo"], 3),
                 "ci95_high": _num(r["hi"], 3), "p": _num(r["p"], 4),
                 "q_fdr": _num(r.get("q"), 4)} for r in ctx["thickness"]],
               ["region", "session", "n", "mean_pct", "ci95_low", "ci95_high", "p", "q_fdr"])
    net = ctx["net"]
    write_rows(os.path.join(folder, "rede_forca_regional.tsv"), net["strength_rows"],
               ["subject", "session", "region", "strength"])
    write_rows(os.path.join(folder, "rede_mudanca_forca.tsv"),
               [{"region": r["region"], "session": net["main_session"], "n": r["n"],
                 "mean_delta": _num(r["mean"], 4), "ci95_low": _num(r["lo"], 4),
                 "ci95_high": _num(r["hi"], 4), "p": _num(r["p"], 4),
                 "q_fdr": _num(r.get("q"), 4)} for r in net["strength_change"]],
               ["region", "session", "n", "mean_delta", "ci95_low", "ci95_high", "p",
                "q_fdr"])
    if net["mean_baseline"]:
        with open(os.path.join(folder, "rede_media_sessao1.tsv"), "w",
                  encoding="utf-8") as f:
            f.write("region\t" + "\t".join(REGIONS) + "\n")
            for region, row in zip(REGIONS, net["mean_baseline"]):
                f.write(region + "\t" + "\t".join(_num(v, 4) for v in row) + "\n")
    keys = [k for k, _label in T1_PARAMS]
    write_rows(os.path.join(folder, "protocolo_t1.tsv"),
               [dict({"subject": sub, "session": ses},
                     **{k: fmt_param(info.get(k)) for k in keys})
                for (sub, ses), info in sorted(ctx["t1_protocols"].items())],
               ["subject", "session"] + keys)
    inv = ctx["inventory"]
    write_rows(os.path.join(folder, "inventario_sequencias.tsv"),
               [{"sequence": key, "subject": s, "session": ses}
                for key, _n, _u in MODALITIES for s, ses in sorted(inv[key])],
               ["sequence", "subject", "session"])


CHROME_PATHS = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]


def find_chrome():
    env = os.environ.get("PIPELINE_CHROME")
    if env is not None:
        return env or None
    for path in CHROME_PATHS:
        if os.path.isfile(path):
            return path
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def make_pdf(html_path, pdf_path, timeout=240):
    """Print the HTML to PDF with a headless Chrome. Returns (ok, message)."""
    chrome = find_chrome()
    if not chrome:
        return False, "Google Chrome nao encontrado (fica so o HTML)"
    profile = tempfile.mkdtemp(prefix="relatorio-chrome-")
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--use-mock-keychain", "--disable-extensions",
           f"--user-data-dir={profile}", "--no-pdf-header-footer",
           "--print-to-pdf-no-header", f"--print-to-pdf={pdf_path}",
           Path(html_path).resolve().as_uri()]
    try:
        subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"o Chrome nao gerou o PDF ({exc.__class__.__name__})"
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    if os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 1000:
        return True, "PDF gerado pelo Chrome"
    return False, "o Chrome nao gerou o PDF (fica so o HTML)"


README = """RELATORIO EXPLORATORIO - {project}
==================================

relatorio_{project}.pdf / .html
    O relatorio. Os graficos de grupo nao tem codigos de participantes.
    Pode ser mostrado ao orientador e a equipe.
    (Sem PDF? Abra o .html no Safari: Arquivo > Exportar como PDF.)

tabelas/
    Os numeros por participante (so codigos de estudo, sem nomes).
tabelas_freesurfer/ (quando existir)
    As tabelas do FreeSurfer (cross/ e long/: leia o LEIA-ME de la).
qc_intensidade/ (quando existir)
    sessions.tsv do qc_intensity.py: uma linha por sessao.
verificacao.txt (quando existir)
    A verificacao automatica de cada rodada do FreeSurfer.

Tudo, menos o relatorio, FICA NO LABORATORIO: levar so no pendrive
criptografado, nunca por Drive, e-mail, WhatsApp ou outro servico na nuvem.

Gerado em {when} por code/relatorio_analise.py (pipeline {git}).
Nenhuma imagem foi processada para este relatorio: ele so le os resultados
do FreeSurfer que ja existiam.
"""


def main():
    parser = argparse.ArgumentParser(
        description="Exploratory analysis report (Portuguese) from existing FreeSurfer "
                    "results; read-only on bids/.")
    parser.add_argument("--out", default="",
                        help="Output folder (default: projects/<NAME>/relatorios/<date>/).")
    parser.add_argument("--pdf", choices=["auto", "no"], default="auto",
                        help="auto: also print a PDF with Google Chrome if installed.")
    args = parser.parse_args()

    out_dir = Path(args.out or paths.PROJECT_ROOT / "relatorios"
                   / datetime.now().strftime("%Y%m%d-%H%M"))
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = build(paths.PROJECT_NAME, paths.PROJECT.get("title", paths.PROJECT_NAME),
                str(paths.FREESURFER_DIR), str(paths.BIDS_ROOT), paths.QC_FILE,
                str(paths.BATCH_DIR))
    html_path = out_dir / f"relatorio_{paths.PROJECT_NAME}.html"
    html_path.write_text(render(ctx), encoding="utf-8")
    write_tables(ctx, out_dir / "tabelas")
    (out_dir / "LEIA-ME.txt").write_text(README.format(
        project=paths.PROJECT_NAME, when=ctx["now"].strftime("%d/%m/%Y %H:%M"),
        git=ctx["git"]), encoding="utf-8")
    pdf_note = "PDF nao pedido"
    if args.pdf == "auto":
        ok, pdf_note = make_pdf(html_path, out_dir / f"relatorio_{paths.PROJECT_NAME}.pdf")
    data, net = ctx["data"], ctx["net"]
    print("RELATORIO DE ANALISE")
    print(f"  participantes com rodadas longitudinais usadas: "
          f"{len({s for s, _ in data['long']})}")
    print(f"  comparacoes com a sessao 1: "
          + (", ".join(f"{k} ({len(v)} pares)" for k, v in ctx["pairs"].items()) or "nenhuma"))
    print(f"  redes morfometricas: {net['n_networks']}")
    if data["excluded"]:
        print(f"  fora das analises (rodada suspeita/erro): {', '.join(data['excluded'])}")
    if data["unreadable"]:
        print(f"  rodadas sem arquivos de stats legiveis: {len(data['unreadable'])}")
    print(f"  {pdf_note}")
    print(f"  pasta: {out_dir}")


if __name__ == "__main__":
    main()

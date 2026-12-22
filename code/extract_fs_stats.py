"""
extract_fs_stats.py
===================

The final pipeline step: turn FreeSurfer recon output into tidy tables of brain
measures (the "volumes" the students extract). It wraps FreeSurfer's own
`asegstats2table` (subcortical volumes) and `aparcstats2table` (cortical
thickness / area / volume per region), so we are NOT reinventing anything.

Runs on the recon Mac, after run_recon_long.py has produced FreeSurfer subjects.
Use --dry-run anywhere to see the plan without FreeSurfer installed.

OUTPUT (into <output-dir>, default bids/derivatives/freesurfer/stats/), one set
of tables per kind of run, never mixed:
  cross/   one row per session processed on its own (recon-all -all): use it
           for one session per person (e.g. the baseline);
  long/    one row per session of the longitudinal stream (<ses>.long.<sub>):
           use it for change over time;
  (the -base templates are not sessions: they are not in any table.)
In each folder:
  aseg_volumes.tsv          subcortical + global volumes per session
  lh.aparc.thickness.tsv    left cortical thickness per region
  rh.aparc.thickness.tsv    right cortical thickness per region
  lh.aparc.area.tsv / rh... cortical surface area per region
  lh.aparc.volume.tsv / rh  cortical grey-matter volume per region

Each table is tab-separated, one row per FreeSurfer session and one column per
region - ready to open in Excel or load for statistics. Tables of an earlier
version, which mixed cross, base and long in one file, are moved (not deleted)
to <output-dir>/antigas_<date>/.

If asegstats2table refuses because the sessions do not all have the same
structures (one session without, e.g., non-WM-hypointensities), it is run
again with --all-segs: a structure absent from a session is 0 voxels there.

USAGE
-----
    python extract_fs_stats.py                       # uses $SUBJECTS_DIR
    python extract_fs_stats.py --subjects-dir ~/fs_subjects
    python extract_fs_stats.py --dry-run             # preview, no FreeSurfer needed
"""

import os
import re
import sys
import shutil
import argparse
import subprocess
from datetime import datetime
from pathlib import Path

import paths

MEASURES = ("thickness", "area", "volume")
GROUPS = ("cross", "long")
CROSS_ID = re.compile(r"^sub-[A-Za-z0-9]+_ses-[A-Za-z0-9]+$")
LONG_ID = re.compile(r"^sub-[A-Za-z0-9]+_ses-[A-Za-z0-9]+\.long\.sub-[A-Za-z0-9]+$")

README = """TABELAS DO FREESURFER
=====================

cross/  uma linha por sessao processada sozinha (recon-all -all).
        Use para UMA sessao por pessoa (por exemplo, a primeira).
long/   uma linha por sessao do processamento longitudinal
        (nome <sessao>.long.<sujeito>). Use para MUDANCA NO TEMPO.
        Quem tem uma sessao so nao aparece aqui.

Nao misture cross e long na mesma analise. O "base" (modelo de cada pessoa)
nao e uma sessao e nao entra nas tabelas.

aseg_volumes.tsv        volumes subcorticais e globais (mm3)
lh/rh.aparc.thickness   espessura do cortex por regiao (mm)
lh/rh.aparc.area        area da superficie por regiao (mm2)
lh/rh.aparc.volume      volume de substancia cinzenta por regiao (mm3)

Antes de analisar: veja bids/derivatives/qc/verificacao_freesurfer.tsv
(rodadas suspeitas ficam de fora) e o QC visual (qc_status.tsv).
"""


def find_subjects(subjects_dir):
    """
    Return the list of FreeSurfer subjects that finished recon-all, i.e. have a
    stats/aseg.stats file. Skips fsaverage, logs, and unfinished runs. Cross,
    base and long runs are all returned; group_subjects() splits them.
    """
    subjects = []
    root = Path(subjects_dir)
    if not root.is_dir():
        return subjects
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name in ("fsaverage", "logs", "stats") or entry.name.startswith("."):
            continue
        if (entry / "stats" / "aseg.stats").is_file():
            subjects.append(entry.name)
    return subjects


def group_of(fs_subject):
    """'cross', 'long' or 'base' (anything else, e.g. a base template)."""
    if LONG_ID.match(fs_subject):
        return "long"
    if CROSS_ID.match(fs_subject):
        return "cross"
    return "base"


def group_subjects(subjects):
    """{'cross': [...], 'long': [...]} (base templates left out)."""
    groups = {g: [] for g in GROUPS}
    for s in subjects:
        g = group_of(s)
        if g in groups:
            groups[g].append(s)
    return groups


def table_names(measures=MEASURES):
    return ["aseg_volumes.tsv"] + [f"{hemi}.aparc.{meas}.tsv"
                                   for hemi in ("lh", "rh") for meas in measures]


def missing_tables(subjects_dir, output_dir, measures=MEASURES):
    """Tables that should exist (per group with finished runs) but do not."""
    groups = group_subjects(find_subjects(subjects_dir))
    return [os.path.join(output_dir, g, name) for g in GROUPS if groups[g]
            for name in table_names(measures)
            if not os.path.isfile(os.path.join(output_dir, g, name))]


def with_stats(subjects, subjects_dir, name):
    """(subjects that have stats/<name>, those that do not). Without a
    subjects_dir nothing is checked."""
    if not subjects_dir:
        return list(subjects), []
    have = [s for s in subjects
            if os.path.isfile(os.path.join(subjects_dir, s, "stats", name))]
    return have, [s for s in subjects if s not in have]


def build_commands(subjects, output_dir, measures, subjects_dir=None, omitted=None):
    """Build the asegstats2table / aparcstats2table command list. With
    subjects_dir, a run without the stats file a table reads is left out of
    that table only (recorded in `omitted`: {table: [subjects]}), so one
    incomplete run cannot make the whole table fail."""
    cmds = []
    omitted = {} if omitted is None else omitted
    # Subcortical + global volumes (one call).
    have, lacking = with_stats(subjects, subjects_dir, "aseg.stats")
    if lacking:
        omitted["aseg_volumes.tsv"] = lacking
    if have:
        cmds.append((
            "aseg_volumes.tsv",
            ["asegstats2table", "--subjects", *have, "--meas", "volume",
             "--delimiter", "tab",
             "--tablefile", os.path.join(output_dir, "aseg_volumes.tsv")],
        ))
    # Cortical measures, per hemisphere and measure.
    for hemi in ("lh", "rh"):
        have, lacking = with_stats(subjects, subjects_dir, f"{hemi}.aparc.stats")
        for meas in measures:
            fname = f"{hemi}.aparc.{meas}.tsv"
            if lacking:
                omitted[fname] = lacking
            if have:
                cmds.append((
                    fname,
                    ["aparcstats2table", "--subjects", *have, "--hemi", hemi,
                     "--meas", meas, "--delimiter", "tab",
                     "--tablefile", os.path.join(output_dir, fname)],
                ))
    return cmds


def tail(text, n=12):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return "\n".join("      " + ln for ln in lines[-n:])


def run_table(fname, cmd, env):
    """Run one table command. asegstats2table is retried with --all-segs when
    the sessions do not share the same structures. Returns True if written."""
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode == 0:
        return True
    print(tail(result.stdout + result.stderr))
    if cmd[0] == "asegstats2table" and "--all-segs" not in cmd:
        print("   asegstats2table refused; trying again with --all-segs "
              "(a structure absent from a session counts as 0 voxels).")
        result = subprocess.run(cmd + ["--all-segs"], env=env, capture_output=True,
                                text=True)
        if result.returncode == 0:
            print("   ok with --all-segs.")
            return True
        print(tail(result.stdout + result.stderr))
    return False


def move_mixed_tables(output_dir, measures):
    """Tables of the old layout (cross, base and long mixed in one file, at the
    top of output_dir) go to output_dir/antigas_<date>/; nothing is deleted."""
    old = [name for name in table_names(measures)
           if os.path.isfile(os.path.join(output_dir, name))]
    if not old:
        return None
    dest = os.path.join(output_dir, f"antigas_{datetime.now():%Y%m%d-%H%M%S}")
    os.makedirs(dest, exist_ok=True)
    for name in old:
        shutil.move(os.path.join(output_dir, name), os.path.join(dest, name))
    return dest


def main():
    parser = argparse.ArgumentParser(
        description="Extract tidy FreeSurfer volume/thickness tables.")
    parser.add_argument("--subjects-dir",
                        default=os.environ.get("SUBJECTS_DIR",
                                               str(paths.FREESURFER_DIR)),
                        help="FreeSurfer SUBJECTS_DIR (default: $SUBJECTS_DIR or "
                             "bids/derivatives/freesurfer).")
    parser.add_argument("--output-dir",
                        default=str(paths.FREESURFER_DIR / "stats"),
                        help="Where to write the tables "
                             "(default: bids/derivatives/freesurfer/stats).")
    parser.add_argument("--measures", default=",".join(MEASURES),
                        help="Cortical measures to extract (comma list).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the plan; run nothing (no FreeSurfer needed).")
    args = parser.parse_args()

    measures = [m.strip() for m in args.measures.split(",") if m.strip()]
    groups = group_subjects(find_subjects(args.subjects_dir))

    print("=" * 70)
    print(" Extract FreeSurfer tables (volumes / thickness / area)")
    print(f" SUBJECTS_DIR : {args.subjects_dir}")
    print(f" output       : {args.output_dir}  (cross/ and long/)")
    print("=" * 70)

    if not any(groups.values()):
        print("No completed FreeSurfer subjects found (need stats/aseg.stats).")
        print("Run run_recon_long.py first, or check --subjects-dir.")
        sys.exit(0 if args.dry_run else 1)

    plan = []
    for group in GROUPS:
        subjects = groups[group]
        print(f" {group}: {len(subjects)} session(s)"
              + (": " + ", ".join(subjects) if subjects else ""))
        if subjects:
            out = os.path.join(args.output_dir, group)
            omitted = {}
            plan += [(group, fname, cmd) for fname, cmd in
                     build_commands(subjects, out, measures, args.subjects_dir, omitted)]
            for fname, lacking in omitted.items():
                print(f"   [warn] {group}/{fname}: left out (no stats file): "
                      + ", ".join(lacking))

    print("\nPlanned tables:")
    for group, fname, cmd in plan:
        print(f"  {group}/{fname}\n      {' '.join(cmd)}")

    if args.dry_run:
        print("\n(dry run - nothing executed)")
        return

    if not shutil.which("asegstats2table"):
        print("\nERROR: FreeSurfer tools not found. Source FreeSurfer 8 first:")
        print("  source $FREESURFER_HOME/SetUpFreeSurfer.sh")
        sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)
    moved = move_mixed_tables(args.output_dir, measures)
    if moved:
        print(f"\n old tables (cross, base and long mixed) moved to {moved}")
    with open(os.path.join(args.output_dir, "LEIA-ME.txt"), "w", encoding="utf-8") as f:
        f.write(README)
    env = dict(os.environ)
    env["SUBJECTS_DIR"] = args.subjects_dir

    failures = 0
    for group in GROUPS:
        if groups[group]:
            os.makedirs(os.path.join(args.output_dir, group), exist_ok=True)
    for group, fname, cmd in plan:
        print(f"\n-> {group}/{fname}")
        if not run_table(fname, cmd, env):
            failures += 1
            print(f"   [warn] {group}/{fname} failed (see message above).")

    print("\n" + "=" * 70)
    print(f" DONE. {len(plan) - failures}/{len(plan)} tables written to:")
    print(f"   {args.output_dir}")
    print("=" * 70)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

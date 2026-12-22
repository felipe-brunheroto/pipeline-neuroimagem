"""
fs_tree.py
==========

Synthetic FreeSurfer results in FreeSurfer's own file formats, for the tests of
verificar_freesurfer.py and relatorio_analise.py:

  <bids>/sub-X/ses-Y/anat/sub-X_ses-Y_T1w.nii.gz   (empty: the recon plan only
                                                   needs the names)
  <fs>/<id>/scripts/recon-all.done, recon-all.log, build-stamp.txt
  <fs>/<id>/stats/aseg.stats, lh.aparc.stats, rh.aparc.stats

for every cross run, the base of each person with two or more sessions, and
their long runs. Every value is made up by a seeded random generator: each
person has their own regional profile (so the morphometric networks are
individual), sessions add a little noise and, from session to session, the
cortex thins by `atrophy` (a fraction per session).
"""

import gzip
import json
import random
import struct
from pathlib import Path

DK = ["bankssts", "caudalanteriorcingulate", "caudalmiddlefrontal", "cuneus",
      "entorhinal", "fusiform", "inferiorparietal", "inferiortemporal",
      "isthmuscingulate", "lateraloccipital", "lateralorbitofrontal", "lingual",
      "medialorbitofrontal", "middletemporal", "parahippocampal", "paracentral",
      "parsopercularis", "parsorbitalis", "parstriangularis", "pericalcarine",
      "postcentral", "posteriorcingulate", "precentral", "precuneus",
      "rostralanteriorcingulate", "rostralmiddlefrontal", "superiorfrontal",
      "superiorparietal", "superiortemporal", "supramarginal", "frontalpole",
      "temporalpole", "transversetemporal", "insula"]
ASEG = [(4, "Left-Lateral-Ventricle", 9000.0), (10, "Left-Thalamus", 7500.0),
        (17, "Left-Hippocampus", 4100.0), (43, "Right-Lateral-Ventricle", 8600.0),
        (49, "Right-Thalamus", 7300.0), (53, "Right-Hippocampus", 4200.0),
        (77, "WM-hypointensities", 1200.0)]
STAMP = "freesurfer-darwin-macOS-arm64-8.2.0-synthetic"
T1_SIDECAR = {"Modality": "MR", "MagneticFieldStrength": 3,
              "ManufacturersModelName": "Skyra", "SoftwareVersions": "syngo MR E11",
              "MRAcquisitionType": "3D", "SliceThickness": 0.9, "EchoTime": 0.00232,
              "RepetitionTime": 2.3, "InversionTime": 0.9, "FlipAngle": 8}


def nifti_header(shape=(176, 256, 256)):
    """A gzip-compressed NIfTI-1 header with these dimensions (no voxels: the
    pipeline code under test only reads the header)."""
    header = bytearray(352)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, len(shape), *shape, *([1] * (7 - len(shape))))
    header[344:348] = b"n+1\0"
    return gzip.compress(bytes(header))


def write_t1(bids, sub, ses, overrides=None):
    """The BIDS T1w of one session: header-only NIfTI and JSON sidecar."""
    anat = Path(bids) / sub / ses / "anat"
    anat.mkdir(parents=True, exist_ok=True)
    sidecar = dict(T1_SIDECAR, **(overrides or {}))
    shape = tuple(sidecar.pop("shape", (176, 256, 256)))
    (anat / f"{sub}_{ses}_T1w.nii.gz").write_bytes(nifti_header(shape))
    (anat / f"{sub}_{ses}_T1w.json").write_text(json.dumps(sidecar, indent=2))


def profile(rng):
    """One person: overall head size and a regional profile per hemisphere."""
    scale = 1 + rng.gauss(0, 0.07)
    regions = {}
    for hemi in ("lh", "rh"):
        for k, name in enumerate(DK):
            base = random.Random(k)            # the same anatomy for everyone...
            area = base.uniform(400, 4000)
            thick = base.uniform(2.0, 3.4)
            regions[f"{hemi}.{name}"] = {      # ...with individual deviations
                "area": area * scale * (1 + rng.gauss(0, 0.08)),
                "thick": thick * (1 + rng.gauss(0, 0.06)),
                "meancurv": base.uniform(0.10, 0.16) * (1 + rng.gauss(0, 0.08)),
                "gauscurv": base.uniform(0.08, 0.25) * (1 + rng.gauss(0, 0.10)),
                "fold": 1 + rng.gauss(0, 0.10),
                "curvind": 1 + rng.gauss(0, 0.10),
            }
    return {"scale": scale, "regions": regions, "etiv": 1.5e6 * scale}


def session(person, k, rng, atrophy=0.008, holes=None):
    """The measures of session index k (0 = first) of one person."""
    thin = 1 - atrophy * k
    regions = {}
    for name, r in person["regions"].items():
        noise = lambda sd=0.006: 1 + rng.gauss(0, sd)
        area = r["area"] * noise()
        thick = r["thick"] * thin * noise()
        regions[name] = {
            "NumVert": int(area * 1.45), "SurfArea": area,
            "GrayVol": area * thick * 1.08 * noise(),
            "ThickAvg": thick, "ThickStd": 0.55 * noise(0.05),
            "MeanCurv": r["meancurv"] * noise(0.02),
            "GausCurv": r["gauscurv"] * noise(0.03),
            "FoldInd": area / 140 * r["fold"] * noise(0.02),
            "CurvInd": area / 1100 * r["curvind"] * noise(0.03)}
    s = person["scale"]
    return {"regions": regions,
            "measures": {"BrainSegVol": 1.16e6 * s * thin,
                         "BrainSegVolNotVent": 1.13e6 * s * thin * (1 + rng.gauss(0, 0.002)),
                         "CortexVol": 4.8e5 * s * thin * (1 + rng.gauss(0, 0.003)),
                         "CerebralWhiteMatterVol": 4.6e5 * s * (1 + rng.gauss(0, 0.003)),
                         "SurfaceHoles": holes if holes is not None
                         else max(2, int(rng.gauss(25, 6))),
                         "eTIV": person["etiv"] * (1 + rng.gauss(0, 0.004))},
            "aseg": [(segid, name, vol * s * (1 + 0.03 * k if "Ventricle" in name else thin)
                      * (1 + rng.gauss(0, 0.01))) for segid, name, vol in ASEG]}


def write_stats(folder, values):
    stats = Path(folder) / "stats"
    stats.mkdir(parents=True, exist_ok=True)
    m = values["measures"]
    lines = ["# Title Segmentation Statistics", "#",
             f"# Measure BrainSeg, BrainSegVol, Brain Segmentation Volume, "
             f"{m['BrainSegVol']:.6f}, mm^3",
             f"# Measure BrainSegNotVent, BrainSegVolNotVent, Brain Segmentation Volume "
             f"Without Ventricles, {m['BrainSegVolNotVent']:.6f}, mm^3",
             f"# Measure Cortex, CortexVol, Total cortical gray matter volume, "
             f"{m['CortexVol']:.6f}, mm^3",
             f"# Measure CerebralWhiteMatter, CerebralWhiteMatterVol, Total cerebral white "
             f"matter volume, {m['CerebralWhiteMatterVol']:.6f}, mm^3",
             f"# Measure SurfaceHoles, SurfaceHoles, Total number of defect holes in "
             f"surfaces prior to fixing, {m['SurfaceHoles']}, unitless",
             f"# Measure EstimatedTotalIntraCranialVol, eTIV, Estimated Total Intracranial "
             f"Volume, {m['eTIV']:.6f}, mm^3",
             "# ColHeaders  Index SegId NVoxels Volume_mm3 StructName normMean normStdDev "
             "normMin normMax normRange"]
    for i, (segid, name, vol) in enumerate(values["aseg"], 1):
        lines.append(f"{i:3d} {segid:4d} {int(vol):8d} {vol:10.1f}  {name:<28s}"
                     " 80.0 10.0 20.0 110.0 90.0")
    (stats / "aseg.stats").write_text("\n".join(lines) + "\n")
    for hemi in ("lh", "rh"):
        rows = {n.split(".", 1)[1]: r for n, r in values["regions"].items()
                if n.startswith(hemi + ".")}
        area = sum(r["SurfArea"] for r in rows.values())
        mean_thick = sum(r["ThickAvg"] * r["SurfArea"] for r in rows.values()) / area
        lines = ["# Table of FreeSurfer cortical parcellation anatomical statistics", "#",
                 f"# hemi {hemi}",
                 f"# Measure Cortex, NumVert, Number of Vertices, {int(area * 1.45)}, unitless",
                 f"# Measure Cortex, WhiteSurfArea, White Surface Total Area, {area:.1f}, mm^2",
                 f"# Measure Cortex, MeanThickness, Mean Thickness, {mean_thick:.5f}, mm",
                 "# ColHeaders StructName NumVert SurfArea GrayVol ThickAvg ThickStd MeanCurv "
                 "GausCurv FoldInd CurvInd"]
        for name in DK:
            r = rows[name]
            lines.append(f"{name:<40s} {r['NumVert']:6d} {r['SurfArea']:6.0f} "
                         f"{r['GrayVol']:6.0f} {r['ThickAvg']:5.3f} {r['ThickStd']:5.3f} "
                         f"{r['MeanCurv']:9.3f} {r['GausCurv']:9.3f} {r['FoldInd']:8.0f} "
                         f"{r['CurvInd']:7.1f}")
        (stats / f"{hemi}.aparc.stats").write_text("\n".join(lines) + "\n")


def write_run(fs_dir, fs_id, values=None, done=True, result="ok", error_file=False,
              step="Cortical Parc 3", error="ERROR: mris_anatomical_stats failed"):
    """One FreeSurfer subject folder. result: 'ok' (finished without error),
    'errors' (exited with ERRORS) or None (log without a final line)."""
    folder = Path(fs_dir) / fs_id
    scripts = folder / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    log = [f"recon-all -s {fs_id} -all", "#@# MotionCor Mon Dec  1 08:00:00 -03 2026",
           f"#@# {step} Mon Dec  1 10:00:00 -03 2026"]
    if result == "ok":
        log += ["#@#%# recon-all-run-time-hours 4.2",
                f"recon-all -s {fs_id} finished without error at Mon Dec  1 12:00:00 -03 2026"]
    elif result == "errors":
        log += [error, f"recon-all -s {fs_id} exited with ERRORS at Mon Dec  1 10:05:00 -03 2026"]
    (scripts / "recon-all.log").write_text("\n".join(log) + "\n")
    (scripts / "build-stamp.txt").write_text(STAMP + "\n")
    if done:
        (scripts / "recon-all.done").write_text("#CMDARGS -all\n")
        (folder / "mri").mkdir(exist_ok=True)
        (folder / "mri" / "aparc+aseg.mgz").write_bytes(b"")
    elif (scripts / "recon-all.done").exists():
        (scripts / "recon-all.done").unlink()
    if error_file:
        (scripts / "recon-all.error").write_text("error\n")
    if values is not None:
        write_stats(folder, values)
    return folder


def make_study(project_dir, sessions, seed=0, atrophy=0.008, holes=None, t1=None):
    """BIDS anat files and FreeSurfer runs (cross, base, long) of a study.
    sessions: {subject: [session labels]}; holes: {fs_id: SurfaceHoles};
    t1: {(subject, session): sidecar overrides (and 'shape')}.
    Returns the FreeSurfer folder."""
    project_dir = Path(project_dir)
    bids = project_dir / "bids"
    fs_dir = bids / "derivatives" / "freesurfer"
    rng = random.Random(seed)
    holes = holes or {}
    for sub, labels in sorted(sessions.items()):
        person = profile(rng)
        for k, ses in enumerate(labels):
            write_t1(bids, sub, ses, (t1 or {}).get((sub, ses)))
            cross = f"{sub}_{ses}"
            write_run(fs_dir, cross, session(person, k, rng, atrophy, holes.get(cross)))
            if len(labels) >= 2:
                write_run(fs_dir, f"{cross}.long.{sub}",
                          session(person, k, rng, atrophy, holes.get(cross)))
        if len(labels) >= 2:
            write_run(fs_dir, sub, session(person, 0, rng, atrophy=0.0))
    return fs_dir

"""
Self-tests for relatorio_analise.py (the exploratory analysis report), on
synthetic FreeSurfer results only (fs_tree.py).

    python -m pytest tests/test_relatorio.py -q
"""

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fs_tree  # noqa: E402
import synthetic as s  # noqa: E402

# ten people with 2 sessions (CBR904 and CBR908 with 3) and one with 1
STUDY = {f"sub-CBR{900 + i}": [f"ses-{k}" for k in range(1, (3 if i % 4 == 0 else 2) + 1)]
         for i in range(1, 11)}
STUDY["sub-CBR911"] = ["ses-1"]


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("relatorio")
    projects = s.make_projects(tmp)
    fs_tree.make_study(projects / "CBR", STUDY, seed=11, atrophy=0.01,
                       holes={"sub-CBR903_ses-1": 200},
                       t1={("sub-CBR904", "ses-1"): {"RepetitionTime": 1.7,
                                                     "shape": (160, 256, 256)}})
    # a run that returned an error code in the batch: its person is left out
    run = projects / "CBR" / "logs" / "batch" / "20261208-090000"
    run.mkdir(parents=True)
    (run / "08_recon.log").write_text("[FAILED(rc=1)] sub-CBR907_ses-1\n")
    # one session failed in the visual QC: left out too
    qc = projects / "CBR" / "bids" / "derivatives" / "qc"
    qc.mkdir(parents=True)
    (qc / "qc_status.tsv").write_text(
        "subject\tsession\tkind\tstatus\tnote\treviewer\treviewed\n"
        "sub-CBR902\tses-2\trecon\tfail\tpial errado\tAB\t2026-12-01\n"
        "sub-CBR901\tses-1\trecon\tpass\t\tAB\t2026-12-01\n")
    out = tmp / "saida"
    env = s.env_for(projects, PIPELINE_CHROME="")
    proc = s.run("relatorio_analise.py", "CBR", env, "--out", str(out))
    html = (out / "relatorio_CBR.html").read_text(encoding="utf-8") \
        if (out / "relatorio_CBR.html").exists() else ""
    return {"proc": proc, "out": out, "projects": projects, "tmp": tmp, "html": html,
            "env": env}


def table(made, name):
    with open(made["out"] / "tabelas" / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def test_report_and_tables_are_written(made):
    proc = made["proc"]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = made["out"]
    for name in ("relatorio_CBR.html", "LEIA-ME.txt"):
        assert (out / name).is_file(), name
    assert not (out / "relatorio_CBR.pdf").exists()
    assert "Google Chrome nao encontrado" in proc.stdout
    for name in ("verificacao_freesurfer.tsv", "mudanca_global_por_participante.tsv",
                 "mudanca_global_resumo.tsv", "espessura_regional.tsv",
                 "rede_forca_regional.tsv", "rede_mudanca_forca.tsv",
                 "rede_media_sessao1.tsv", "inventario_sequencias.tsv", "protocolo_t1.tsv"):
        assert (out / "tabelas" / name).is_file(), name
    html = made["html"]
    for heading in ("1. Resumo", "2. Amostra e modalidades",
                    "3. Verificação e controle de qualidade", "4. Morfometria longitudinal",
                    "5. Conectoma morfométrico", "6. Multimodal", "7. Limitações"):
        assert heading in html, heading
    assert html.count("<svg") >= 12
    assert "nan" not in html.lower().replace("nanc", "") and "None" not in html
    assert len(html) < 400_000          # opens anywhere, prints quickly


def test_suspect_runs_and_failed_qc_are_left_out(made):
    html = made["html"]
    assert "Ficaram fora das análises: sub-CBR907" in html
    assert "fora das analises (rodada suspeita/erro): sub-CBR907" in made["proc"].stdout
    people = table(made, "mudanca_global_por_participante.tsv")
    assert people and not any(r["subject"] == "sub-CBR907" for r in people)
    assert not any(r["subject"] == "sub-CBR902" for r in people)     # ses-2 failed QC
    strength = table(made, "rede_forca_regional.tsv")
    assert not any(r["subject"] == "sub-CBR907" for r in strength)
    assert not any((r["subject"], r["session"]) == ("sub-CBR902", "ses-2")
                   for r in strength)
    assert "1 reprovadas" in html


def test_longitudinal_change_is_measured(made):
    summary = {(r["measure"], r["session"]): r
               for r in table(made, "mudanca_global_resumo.tsv")}
    thickness = summary[("espessura", "ses-2")]
    assert int(thickness["n"]) == 8                 # 10 with ses-2, minus 907 and 902
    assert -1.3 < float(thickness["mean_pct"]) < -0.7    # atrophy 1% per session
    assert float(thickness["p"]) < 0.001
    assert abs(float(summary[("etiv", "ses-2")]["mean_pct"])) < 0.5
    assert int(summary[("espessura", "ses-3")]["n"]) == 2
    regions = table(made, "espessura_regional.tsv")
    assert len(regions) == 68
    assert sum(float(r["mean_pct"]) < 0 for r in regions) > 60
    assert all(r["q_fdr"] == "" or 0 <= float(r["q_fdr"]) <= 1 for r in regions)


def test_morphometric_networks(made):
    matrix = table(made, "rede_media_sessao1.tsv")
    assert len(matrix) == 68 and len(matrix[0]) == 69
    first = matrix[0]
    assert float(first[first["region"]]) == 1.0
    assert all(-1 <= float(v) <= 1 for k, v in first.items() if k != "region")
    html = made["html"]
    assert "Identificação pela própria rede" in html
    hits = [int(x) for x in __import__("re").findall(r'"value">(\d+) de 8<', html)]
    assert hits and hits[0] >= 7                    # individual networks are recognisable
    assert 'class="hm-hit"' in html and "data:image/png;base64," in html


def test_t1_protocol_change_between_sessions_is_flagged(made):
    html = made["html"]
    assert "1 participante(s) com a T1 adquirida com parâmetros diferentes" in html
    assert "TR (s): ses-1 1,7; ses-2 2,3; ses-3 2,3" in html
    assert "matriz (voxels): ses-1 160×256×256; ses-2 176×256×256" in html
    rows = {(r["subject"], r["session"]): r for r in table(made, "protocolo_t1.tsv")}
    assert rows[("sub-CBR904", "ses-1")]["RepetitionTime"] == "1,7"
    assert rows[("sub-CBR901", "ses-1")]["shape"] == "176×256×256"


def test_report_carries_no_local_paths(made):
    text = made["html"] + "".join(p.read_text(encoding="utf-8")
                                  for p in (made["out"] / "tabelas").glob("*.tsv"))
    assert str(made["tmp"]) not in text
    assert "/Users/" not in text and "/private/" not in text


def test_qc_flags_and_batch_in_the_report(made):
    html = made["html"]
    assert "sub-CBR903_ses-1" in html                       # holes far above the others
    assert "olhar primeiro no QC" in html
    assert "Rodadas com sinal de erro (fora das análises)" in html


def test_statistics_match_reference_values(made):
    code = """
import json, relatorio_analise as ra
d = ra.describe([1.0, 2.0, 3.0, 4.0])
print(json.dumps({
    "p": ra.t_two_sided_p(2.0, 10), "q": ra.t_quantile_975(10),
    "mean": d["mean"], "lo": d["lo"], "hi": d["hi"], "dp": d["p"],
    "fdr": ra.fdr([0.01, 0.04, 0.03, None, 0.2, 0.001]),
    "r": ra.pearson([1, 2, 3, 4], [2, 4, 5, 9]),
    "ticks": ra.nice_ticks(-2.1, 0.3)}))
"""
    proc = subprocess.run([sys.executable, "-c", code], env=dict(made["env"],
                          PIPELINE_PROJECT="CBR"), cwd=str(s.CODE), capture_output=True,
                          text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    v = json.loads(proc.stdout)
    # references: scipy.stats.t (sf, ppf, ttest_1samp), statsmodels fdr_bh,
    # numpy corrcoef
    assert abs(v["p"] - 0.073388034770740) < 1e-9
    assert abs(v["q"] - 2.2281388519649385) < 1e-7
    assert v["mean"] == 2.5
    assert abs(v["lo"] - 0.445739743239121) < 1e-7 and abs(v["hi"] - 4.554260256760879) < 1e-7
    assert abs(v["dp"] - 0.030466291662171) < 1e-9
    assert [None if q is None else round(q, 9) for q in v["fdr"]] == \
        [0.025, 0.05, 0.05, None, 0.2, 0.005]
    assert abs(v["r"] - 0.964763821237732) < 1e-9
    assert v["ticks"][0] <= -2.1 and v["ticks"][-1] >= 0.3

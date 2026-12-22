"""
conversao_ponta_a_ponta.py
==========================

Teste do pipeline DICOM -> NIfTI -> BIDS com DADOS SINTETICOS. Nunca usa dados
de pacientes: os DICOMs sao fabricados aqui, numa pasta temporaria, com
identificadores falsos e propositalmente estranhos (QUIXOTEFAKE, ZYXW...). O
teste depois procura esses identificadores em toda a saida: se algum aparecer,
a desidentificacao falhou.

Para que serve
--------------
Rodar uma vez em cada maquina nova, ANTES de tocar em dados reais, para
confirmar que Python, pydicom e dcm2niix estao instalados e que o pipeline
produz um BIDS correto nesta maquina.

Como rodar (a partir da raiz do repositorio)
----------------------------------------
    python tests/conversao_ponta_a_ponta.py
    python tests/conversao_ponta_a_ponta.py --validador    # tambem roda o validador BIDS oficial (precisa do Deno)
    python tests/conversao_ponta_a_ponta.py --manter       # nao apaga a pasta temporaria (para inspecionar a saida)

Requisitos: requirements.txt e requirements-dev.txt.
O nome nao comeca com test_ de proposito: o pytest nao coleta este arquivo,
que roda o pipeline inteiro e, com --validador, um programa externo.

O que e verificado
------------------
 1. check_environment.py termina sem erro.
 2. dicom_to_bids.py converte 2 participantes x 2 visitas.
 3. validation_report.csv nao tem nenhuma linha MISMATCH.
 4. A serie desconhecida aparece no unknown_series_report.csv (e nao e descartada).
 5. deidentify_sidecars.py, make_bids.py e make_derivatives.py terminam sem erro.
 6. bids/sub-*/ses-*/anat tem T1w, T2w e FLAIR para cada visita, com JSON
    (series com os nomes do protocolo Skyra 3T do CBR e do NEUROCOVID).
 7. Nenhum campo identificador sobra em nenhum JSON dentro de bids/.
 8. Nenhum identificador falso (nome, ID, instituicao, nome da pasta) aparece em
    nenhum nome de arquivo nem no conteudo de nenhum arquivo de texto de bids/.
 9. As datas de exame nao aparecem em bids/ (ficam so em sourcedata/session_map.tsv).
10. Os DICOMs originais nao foram alterados (hash antes e depois).
11. Rodar de novo (--only-new) nao reconverte nada e nao muda bids/sub-*.
12. O CBR, com a configuracao real do repositorio e na mesma pasta de projetos,
    converte como antes; nenhum arquivo de um estudo vai para o outro; o
    pipeline.py manda cada CD ao seu estudo pelo codigo.
13. export_openneuro.py (checagens pre-envio) passa.
14. Opcional (--validador): o validador BIDS oficial nao relata erros.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import numpy as np
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, MRImageStorage, generate_uid
except ImportError as err:
    sys.exit(f"ERRO: falta uma biblioteca ({err}). Rode: pip install -r requirements.txt -r requirements-dev.txt")

REPO = Path(__file__).resolve().parent.parent
CODE = REPO / "code"
MODELO = REPO / "docs" / "conversao" / "modelo_neurocovid"
CBR_CONF = REPO / "projects" / "CBR"

# Valores falsos gravados em todos os DICOMs sinteticos. Nenhum pode aparecer na saida.
FALSOS = {
    "PatientName": "QUIXOTEFAKE^ZEBULON",
    "PatientID": "PIDX9182736",
    "PatientBirthDate": "19391231",
    "AccessionNumber": "ACCN7766554",
    "InstitutionName": "HOSPITAL FICTICIO ZYXW",
    "InstitutionAddress": "RUA INVENTADA 999",
    "StationName": "STATIONQWERTY",
    "DeviceSerialNumber": "SERIAL5550123",
    "ReferringPhysicianName": "DRFAKE^NOBODYX",
    "StudyDescription": "CRANIO^PESQUISA HOSPITAL FICTICIO ZYXW",
}
PROCURAR = sorted(set(FALSOS.values()) | {
    "QUIXOTEFAKE", "ZEBULON", "ZYXW", "FICTICIO", "STATIONQWERTY", "SERIAL5550123"})
CAMPOS_IDENTIFICADORES = [
    "PatientName", "PatientID", "PatientBirthDate", "AccessionNumber",
    "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName",
    "StationName", "DeviceSerialNumber", "ProcedureStepDescription",
    "StudyDescription", "ReferringPhysicianName",
]

# Series de cada exame, com os nomes do protocolo Siemens Skyra 3T que o CBR e o
# NEUROCOVID compartilham: (SeriesDescription, 3D?, numero de cortes)
SERIES = [("AAHead_Scout", False, 3),
          ("t1_mprage_sag_p2_iso", True, 8),
          ("t2_space_da-fl3_sag", True, 8),
          ("t2_space_sag_p2_iso", True, 8),
          ("asl_3d_1800", False, 2),
          ("gre_field_mapping", False, 2),
          ("zzq_sequencia_misteriosa", False, 3)]

# Dois participantes, duas visitas cada. A pasta de cada exame leva o codigo e
# um "nome de paciente" falso, como num CD real; so o codigo pode sair.
EXAMES = [("BRA001", "20210315"), ("BRA001", "20211020"),
          ("BRA002", "20210401"), ("BRA002", "20220110")]
# Exames do CBR na mesma pasta de projetos, nomeados como no CBR (sufixo = visita).
EXAMES_CBR = [("CBR-901", "20200210"), ("CBR-901.2", "20200815")]


def escrever_serie(pasta, descricao, e_3d, n_cortes, numero, estudo, linhas=16):
    os.makedirs(pasta, exist_ok=True)
    uid_serie = generate_uid()
    for k in range(n_cortes):
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = MRImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds = Dataset()
        ds.file_meta = meta
        ds.SOPClassUID = MRImageStorage
        ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
        ds.Modality = "MR"
        ds.Manufacturer = "SIEMENS"
        ds.ManufacturerModelName = "Skyra"
        ds.MagneticFieldStrength = 3
        for campo, valor in FALSOS.items():
            setattr(ds, campo, valor)
        ds.StudyInstanceUID = estudo["uid"]
        ds.StudyDate = ds.SeriesDate = ds.AcquisitionDate = ds.ContentDate = estudo["data"]
        ds.StudyTime = ds.SeriesTime = ds.AcquisitionTime = "101500"
        ds.SeriesInstanceUID = uid_serie
        ds.SeriesNumber = numero
        ds.SeriesDescription = descricao
        ds.ProtocolName = descricao
        ds.InstanceNumber = k + 1
        ds.ImageType = ["ORIGINAL", "PRIMARY", "M", "ND"]
        ds.MRAcquisitionType = "3D" if e_3d else "2D"
        ds.RepetitionTime = 2300.0
        ds.EchoTime = 2.98
        ds.FlipAngle = 9
        ds.SliceThickness = 1.0
        ds.PixelSpacing = [1.0, 1.0]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [0.0, 0.0, float(k)]
        ds.SliceLocation = float(k)
        ds.Rows = ds.Columns = linhas
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 12
        ds.HighBit = 11
        ds.PixelRepresentation = 0
        pix = (np.arange(linhas * linhas, dtype=np.uint16).reshape(linhas, linhas)
               + 7 * k + numero) % 4000
        ds.PixelData = pix.astype(np.uint16).tobytes()
        ds.save_as(os.path.join(pasta, f"IM{k + 1:04d}"), enforce_file_format=True)


def fazer_exame(pasta_exame, data):
    estudo = {"uid": generate_uid(), "data": data}
    for numero, (desc, e_3d, n) in enumerate(SERIES, start=1):
        escrever_serie(os.path.join(pasta_exame, "DICOM", f"S{numero}"), desc, e_3d, n,
                       numero, estudo)
    with open(os.path.join(pasta_exame, "AUTORUN.INF"), "w") as f:   # lixo tipico de CD
        f.write("[autorun]\n")


def hash_arvore(raiz):
    h = hashlib.sha256()
    for caminho in sorted(Path(raiz).rglob("*")):
        if caminho.is_file():
            h.update(str(caminho.relative_to(raiz)).encode())
            h.update(caminho.read_bytes())
    return h.hexdigest()


def rodar(script, env, *args, projeto="NEUROCOVID"):
    cmd = [sys.executable, str(CODE / script), "--project", projeto, *args]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=1800)
    return r.returncode, r.stdout + r.stderr


class Resultado:
    def __init__(self):
        self.linhas = []

    def checar(self, nome, ok, detalhe=""):
        self.linhas.append((nome, bool(ok), detalhe))
        print(f"  [{'OK  ' if ok else 'FALHOU'}] {nome}" + (f"  ({detalhe})" if detalhe else ""))

    @property
    def tudo_ok(self):
        return all(ok for _n, ok, _d in self.linhas)


def main():
    ap = argparse.ArgumentParser(description="Teste ponta a ponta com DICOMs sinteticos.")
    ap.add_argument("--validador", action="store_true",
                    help="roda tambem o validador BIDS oficial (deno run -A jsr:@bids/validator)")
    ap.add_argument("--manter", action="store_true", help="nao apaga a pasta temporaria")
    ap.add_argument("--relatorio", help="grava o resultado neste arquivo .md")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="teste_dicom_bids_"))
    projetos = tmp / "projects"
    proj = projetos / "NEUROCOVID"
    (proj / "Patient Files").mkdir(parents=True)
    shutil.copy(MODELO / "project.json", proj / "project.json")
    shutil.copy(MODELO / "series_map.csv", proj / "series_map.csv")

    print(f"Pasta temporaria: {tmp}")
    print("Fabricando DICOMs sinteticos...")
    for codigo, data in EXAMES:
        fazer_exame(proj / "Patient Files" / f"CD_{codigo}_QUIXOTEFAKE_ZEBULON_{data}", data)
    hash_antes = hash_arvore(proj / "Patient Files")
    # O CBR, com a configuracao real do repositorio, ao lado do NEUROCOVID.
    cbr = projetos / "CBR"
    (cbr / "Patient Files").mkdir(parents=True)
    for f in ("project.json", "series_map.csv"):
        shutil.copy(CBR_CONF / f, cbr / f)
    for pasta, data in EXAMES_CBR:
        fazer_exame(cbr / "Patient Files" / pasta, data)

    env = dict(os.environ, PIPELINE_PROJECTS_DIR=str(projetos), PYTHONDONTWRITEBYTECODE="1")
    env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env.get("PATH", "")
    res = Resultado()
    saidas = {}

    print("\nEtapas do pipeline:")
    for script, args in [("check_environment.py", ()),
                         ("dicom_to_bids.py", ()),
                         ("deidentify_sidecars.py", ()),
                         ("make_bids.py", ()),
                         ("make_derivatives.py", ())]:
        rc, out = rodar(script, env, *args)
        saidas[script] = out
        res.checar(f"{script} termina sem erro", rc == 0, f"codigo de saida {rc}")
        if rc != 0:
            print(out[-3000:])

    bids = proj / "bids"
    conv = bids / "sourcedata" / "conversion"

    # 3. validation_report sem MISMATCH
    import csv
    vr = conv / "validation_report.csv"
    linhas_vr = list(csv.DictReader(open(vr, encoding="utf-8"))) if vr.is_file() else []
    n_mis = sum(1 for r in linhas_vr if r["status"] == "MISMATCH")
    res.checar("validation_report.csv existe e nao tem MISMATCH",
               vr.is_file() and linhas_vr and n_mis == 0,
               f"{len(linhas_vr)} linhas, {n_mis} MISMATCH")

    # 4. serie desconhecida relatada
    ur = conv / "reports" / "unknown_series_report.csv"
    txt_ur = ur.read_text(encoding="utf-8") if ur.is_file() else ""
    res.checar("serie desconhecida listada no unknown_series_report.csv",
               "zzq_sequencia_misteriosa" in txt_ur.lower())

    # 6. anatomicas em bids/sub-*
    faltando = []
    for sub in ("sub-BRA001", "sub-BRA002"):
        for ses in ("ses-1", "ses-2"):
            anat = bids / sub / ses / "anat"
            for suf in ("T1w", "T2w", "FLAIR"):
                niis = list(anat.glob(f"*_{suf}.nii.gz"))
                jsons = list(anat.glob(f"*_{suf}.json"))
                if not niis or not jsons:
                    faltando.append(f"{sub}/{ses}/{suf}")
    res.checar("T1w, T2w e FLAIR com JSON em todas as 4 visitas", not faltando,
               ", ".join(faltando) if faltando else "4 visitas x 3 imagens")

    # 7. campos identificadores em JSON
    sobras = []
    for js in bids.rglob("*.json"):
        try:
            d = json.load(open(js, encoding="utf-8"))
        except Exception:
            continue
        if isinstance(d, dict):
            sobras += [f"{js.relative_to(bids)}:{c}" for c in CAMPOS_IDENTIFICADORES if c in d]
    res.checar("nenhum campo identificador nos JSON de bids/ (incluindo sourcedata/conversion)",
               not sobras, f"{len(sobras)} encontrados" + (": " + "; ".join(sobras[:5]) if sobras else ""))

    # 8. vazamento de identificadores falsos (nomes de arquivo e conteudo)
    vaz = []
    for f in bids.rglob("*"):
        rel = str(f.relative_to(bids))
        if any(s.upper() in rel.upper() for s in PROCURAR):
            vaz.append(f"nome: {rel}")
        if f.is_file() and not f.name.endswith((".nii.gz", ".nii")):
            try:
                t = f.read_text(encoding="utf-8", errors="ignore").upper()
            except Exception:
                continue
            for s in PROCURAR:
                if s.upper() in t:
                    vaz.append(f"conteudo: {rel} contem {s}")
    res.checar("nenhum identificador falso em bids/ (nomes de arquivo e textos)", not vaz,
               "; ".join(vaz[:5]) if vaz else f"{len(PROCURAR)} termos procurados")

    # 9. datas de exame fora de bids/ (em nenhum arquivo de texto de bids/)
    datas = [d for _c, d in EXAMES]
    com_data = []
    for f in bids.rglob("*"):
        if f.is_file() and not f.name.endswith((".nii.gz", ".nii")):
            t = f.read_text(encoding="utf-8", errors="ignore")
            com_data += [f"{f.relative_to(bids)}:{d}" for d in datas if d in t]
    sm = proj / "sourcedata" / "session_map.tsv"
    res.checar("datas de exame ausentes de bids/ e guardadas em sourcedata/session_map.tsv",
               not com_data and sm.is_file(),
               "; ".join(com_data[:5]) if com_data else "ok")

    # 10. originais intactos
    res.checar("DICOMs originais intactos (hash identico)",
               hash_arvore(proj / "Patient Files") == hash_antes)

    # 11. re-execucao idempotente
    h_sub = hash_arvore(bids / "sub-BRA001")
    rc, out = rodar("dicom_to_bids.py", env, "--only-new")
    rc2, _ = rodar("make_bids.py", env)
    res.checar("segunda rodada (--only-new) nao reconverte nada",
               rc == 0 and "Nothing new to convert" in out)
    res.checar("make_bids.py de novo deixa bids/sub-* identico",
               rc2 == 0 and hash_arvore(bids / "sub-BRA001") == h_sub)

    # 12a. o CBR, na mesma pasta de projetos, continua convertendo como antes
    ok_cbr = True
    for script in ("dicom_to_bids.py", "deidentify_sidecars.py", "make_bids.py"):
        rc, out = rodar(script, env, projeto="CBR")
        ok_cbr = ok_cbr and rc == 0
    anat_cbr = [projetos / "CBR" / "bids" / "sub-CBR901" / ses / "anat" for ses in ("ses-1", "ses-2")]
    tem = all(list(a.glob("*_T1w.nii.gz")) and list(a.glob("*_FLAIR.nii.gz")) for a in anat_cbr)
    res.checar("CBR na mesma maquina: CBR-901 e CBR-901.2 viram sub-CBR901 ses-1 e ses-2",
               ok_cbr and tem)
    cruzado = [p for p in (projetos / "CBR" / "bids").rglob("*") if "BRA" in p.name] + \
              [p for p in bids.rglob("*") if "CBR" in p.name]
    res.checar("nenhum arquivo de um estudo dentro do BIDS do outro", not cruzado,
               "; ".join(str(p) for p in cruzado[:3]))

    # 12b. roteamento por codigo (pipeline.py), quando o repositorio o tem
    if (CODE / "pipeline.py").is_file():
        teste = ("import pipeline as p; c = p.projects(); "
                 "print(p.project_of('CBR-901.2', c)[0], p.project_of('CD_BRA001_X_20210315', c)[0])")
        r = subprocess.run([sys.executable, "-c", teste], cwd=CODE, env=env,
                           capture_output=True, text=True, timeout=60)
        res.checar("pipeline.py manda cada CD ao seu estudo pelo codigo",
                   r.stdout.split() == ["CBR", "NEUROCOVID"], (r.stdout + r.stderr).strip()[-200:])

    # 12. checagens pre-envio
    rc, out = rodar("export_openneuro.py", env)
    saidas["export_openneuro.py"] = out
    res.checar("export_openneuro.py (checagens pre-envio) sem problema", rc == 0, f"codigo {rc}")

    # 13. validador oficial
    if a.validador:
        deno = os.environ.get("DENO") or shutil.which("deno")
        if not deno:
            res.checar("validador BIDS oficial", False,
                       "deno nao encontrado; instale com: brew install deno (Mac) ou veja deno.com")
        else:
            r = subprocess.run([deno, "run", "-A", "jsr:@bids/validator", str(bids), "--json"],
                               capture_output=True, text=True, timeout=1200)
            try:
                j = json.loads(r.stdout[r.stdout.index("{"):])
                issues = j.get("issues", {}).get("issues", [])
                erros = [i for i in issues if i.get("severity") == "error"]
                avisos = [i for i in issues if i.get("severity") == "warning"]
                codigos_e = sorted({i.get("code") for i in erros})
                codigos_a = sorted({i.get("code") for i in avisos})
                res.checar("validador BIDS oficial: zero erros", not erros,
                           f"{len(erros)} erros {codigos_e}; {len(avisos)} avisos {codigos_a}")
                saidas["bids-validator"] = json.dumps(
                    {"erros": codigos_e, "avisos": codigos_a,
                     "n_avisos": len(avisos),
                     "schema": j.get("summary", {}).get("schemaVersion")}, indent=1)
            except Exception:
                res.checar("validador BIDS oficial", False,
                           "nao consegui ler a saida: " + (r.stdout + r.stderr)[-500:])

    print("\nRESULTADO:", "TUDO OK" if res.tudo_ok else "HA FALHAS (veja acima)")
    if a.relatorio:
        with open(a.relatorio, "w", encoding="utf-8") as f:
            f.write(f"# Resultado do teste ponta a ponta\n\nData: {time.strftime('%Y-%m-%d %H:%M')}\n"
                    f"Python: {sys.version.split()[0]}\n\n| Verificacao | Resultado | Detalhe |\n|---|---|---|\n")
            for n, ok, d in res.linhas:
                f.write(f"| {n} | {'OK' if ok else 'FALHOU'} | {d.replace('|', '/')} |\n")
            if "bids-validator" in saidas:
                f.write("\n## Validador BIDS oficial\n\n```\n" + saidas["bids-validator"] + "\n```\n")
            f.write("\n## Arvore bids/ produzida (sem os NIfTI de conversao)\n\n```\n")
            for p in sorted(bids.rglob("*")):
                rel = p.relative_to(bids)
                if p.is_file() and not str(rel).startswith("sourcedata/conversion"):
                    f.write(f"{rel}\n")
            f.write("```\n")
    if a.manter:
        print(f"Saida mantida em {tmp}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if res.tudo_ok else 1)


if __name__ == "__main__":
    main()

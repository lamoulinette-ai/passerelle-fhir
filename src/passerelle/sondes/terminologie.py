"""Ce que les dossiers de démonstration contiennent, et ce que la passerelle en fait.

Mesure, pour chaque référentiel, la part des codes distincts des dossiers proposés qui
obtiennent une désignation française, et nomme la version du référentiel. Rend aussi, patient
par patient, les pathologies réellement appariées : ce relevé fait foi pour les descriptions
de `api/patients.py`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from passerelle.api.patients import PATIENTS, PatientDemonstration
from passerelle.api.serveurs import PAR_IDENTIFIANT
from passerelle.fhir.client import ClientFhir, FhirIndisponible
from passerelle.fhir.contexte import contexte as assembler
from passerelle.requete.gabarits import apparier
from passerelle.requete.perimetre import SYSTEME_SNOMED, pathologie
from passerelle.sondes import sortie
from passerelle.terminologie.client import (
    ConceptInconnu,
    Terminologie,
    TerminologieIndisponible,
)

#: Résolutions menées de front, faute d'option `--workers`.
WORKERS = 8


def _dossier(patient: PatientDemonstration) -> dict[str, object] | None:
    """Lit un dossier sur le premier serveur qui le déclare, ou `None` s'il ne répond pas."""
    client = ClientFhir(PAR_IDENTIFIANT[patient.serveurs[0]].base)
    try:
        contexte = assembler(
            client.patient(patient.identifiant), client.conditions(patient.identifiant)
        )
    except FhirIndisponible as erreur:
        print(f"{patient.identifiant} : {erreur}", file=sys.stderr)
        return None
    finally:
        client.fermer()
    return {
        "libelle": patient.libelle,
        "illustre": patient.illustre,
        "conditions": len(contexte.problemes),
        "pathologies": sorted(apparier(contexte)),
        "codes": [(p.code.systeme, p.code.code) for p in contexte.problemes],
    }


def _dossiers(workers: int = WORKERS) -> list[dict[str, object]]:
    """Lit tous les dossiers proposés par la démonstration, dans l'ordre déclaré."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [dossier for dossier in pool.map(_dossier, PATIENTS) if dossier is not None]


def _codes_distincts(dossiers: list[dict[str, object]]) -> list[tuple[str, str]]:
    """Les codes rencontrés une seule fois chacun, dans l'ordre où ils sont apparus."""
    vus: list[tuple[str, str]] = []
    for dossier in dossiers:
        for paire in dossier["codes"]:  # type: ignore[union-attr]
            if paire not in vus:
                vus.append(paire)
    return vus


def _eprouver(terminologie: Terminologie, systeme: str, code: str) -> dict[str, str]:
    """Rend l'issue d'un code : `resolu`, `sans_francais`, `inconnu` ou `injoignable`."""
    ligne = {"systeme": systeme, "code": code, "libelle": "", "version": ""}
    try:
        concept = terminologie.resoudre(systeme, code)
    except ConceptInconnu:
        return {**ligne, "issue": "inconnu"}
    except TerminologieIndisponible:
        return {**ligne, "issue": "injoignable"}
    return {
        **ligne,
        "libelle": concept.libelle,
        "version": concept.version,
        "issue": "resolu" if concept.resolu else "sans_francais",
    }


def _bilan(lignes: list[dict[str, str]]) -> dict[str, object]:
    """Compte les issues d'un référentiel. Un code inconnu compte dans le taux."""
    issues = Counter(ligne["issue"] for ligne in lignes)
    eprouves = len(lignes) - issues["injoignable"]
    return {
        "codes_distincts": len(lignes),
        "eprouves": eprouves,
        "resolus": issues["resolu"],
        "sans_francais": issues["sans_francais"],
        "inconnus": issues["inconnu"],
        "injoignables": issues["injoignable"],
        "taux": round(issues["resolu"] / eprouves, 3) if eprouves else None,
    }


def mesurer(codes: list[tuple[str, str]], workers: int = WORKERS) -> dict[str, object]:
    """Résout chaque code et rend le relevé, référentiel par référentiel."""
    terminologie = Terminologie()
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            lignes = list(pool.map(lambda paire: _eprouver(terminologie, *paire), codes))
    finally:
        terminologie.fermer()

    par_systeme: dict[str, list[dict[str, str]]] = {}
    for ligne in lignes:
        par_systeme.setdefault(ligne["systeme"], []).append(ligne)
    return {
        "referentiels": {systeme: _bilan(groupe) for systeme, groupe in par_systeme.items()},
        "codes": lignes,
        "apparies_au_perimetre": sum(pathologie(*paire) is not None for paire in codes),
        "versions": sorted({ligne["version"] for ligne in lignes if ligne["version"]}),
    }


def patients_en_markdown(dossiers: list[dict[str, object]]) -> str:
    """Rend, patient par patient, ce que la passerelle tire réellement du dossier."""
    lignes = [
        "**Ce que chaque patient de démonstration déclenche**",
        "",
        "| patient | conditions lues | pathologies appariées | requêtes |",
        "| --- | ---: | --- | ---: |",
    ]
    for dossier in dossiers:
        pathologies = dossier["pathologies"]
        lignes.append(
            f"| {dossier['libelle']} | {dossier['conditions']} "
            f"| {', '.join(pathologies) or 'aucune'} | {len(pathologies)} |"  # type: ignore[arg-type]
        )
    lignes += [
        "",
        "La colonne « pathologies appariées » fait foi pour les descriptions de "
        "`api/patients.py`. Un écart entre les deux est un libellé à corriger, pas une "
        "mesure à réinterpréter.",
        "",
    ]
    return "\n".join(lignes)


def en_markdown(releve: dict[str, object]) -> str:
    """Rend le relevé en tableaux collables."""
    lignes = [
        "| référentiel | codes distincts | en français | connus sans traduction "
        "| inconnus | injoignables | taux |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for systeme, bilan in releve["referentiels"].items():  # type: ignore[attr-defined]
        taux = "s. o." if bilan["taux"] is None else f"{bilan['taux']:.1%}"
        lignes.append(
            f"| {systeme} | {bilan['codes_distincts']} | {bilan['resolus']} "
            f"| {bilan['sans_francais']} | {bilan['inconnus']} | {bilan['injoignables']} "
            f"| **{taux}** |"
        )
    lignes += ["", f"Codes appariés au périmètre : {releve['apparies_au_perimetre']}"]
    versions = releve["versions"]
    if versions:
        lignes += ["", "Version du référentiel : " + ", ".join(versions)]  # type: ignore[arg-type]
    lignes += [
        "",
        "**Issue de chaque code**",
        "",
        "| référentiel | code | issue | libellé |",
        "| --- | --- | --- | --- |",
    ]
    lignes += [
        f"| {ligne['systeme']} | `{ligne['code']}` | {ligne['issue']} | {ligne['libelle']} |"
        for ligne in releve["codes"]  # type: ignore[attr-defined]
    ]
    return "\n".join(lignes)


def designations(systeme: str, code: str) -> str:
    """Rend **toutes** les désignations d'un concept, avec leur langue et leur usage.

    `resoudre` retient la première désignation de langue française. Si le serveur en rend
    plusieurs — nom pleinement spécifié, synonyme préféré, synonymes — ce choix décide du
    libellé affiché, et rien ne dit qu'il tombe sur le bon. Cette vue le montre.
    """
    terminologie = Terminologie()
    try:
        charge = terminologie.charge(systeme, code)
    finally:
        terminologie.fermer()

    lignes = [f"**`{code}` — toutes les désignations rendues par `$lookup`**", ""]
    for nom in ("display", "name", "version"):
        for parametre in charge.get("parameter", []):
            if parametre.get("name") == nom:
                valeur = parametre.get("valueString") or parametre.get("valueCode") or ""
                lignes.append(f"- `{nom}` : {valeur}")
    lignes += ["", "| langue | usage | valeur |", "| --- | --- | --- |"]
    for parametre in charge.get("parameter", []):
        if parametre.get("name") != "designation":
            continue
        parts = {p.get("name"): p for p in parametre.get("part", [])}
        usage = parts.get("use", {}).get("valueCoding", {}) or {}
        lignes.append(
            f"| {parts.get('language', {}).get('valueCode', '')} "
            f"| {usage.get('display') or usage.get('code') or ''} "
            f"| {parts.get('value', {}).get('valueString', '')} |"
        )
    lignes += [
        "",
        "`resoudre` retient **la première ligne de langue française**. Si une autre porte le "
        "synonyme préféré, c'est elle qu'il faudrait lire — et le taux de correspondance "
        "compte alors des concepts résolus dont le libellé affiché est le mauvais.",
    ]
    return "\n".join(lignes)


def main() -> int:
    """Point d'entrée `sonde-terminologie`."""
    analyseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analyseur.add_argument(
        "--concept", default="", help="vider les désignations d'un seul code, sans autre mesure"
    )
    analyseur.add_argument(
        "--workers", type=int, default=WORKERS, help="lectures et résolutions menées de front"
    )
    sortie.declarer(analyseur)
    arguments = analyseur.parse_args()

    sortie.delier_de_la_console()
    if arguments.concept:
        sortie.publier(designations(SYSTEME_SNOMED, arguments.concept), arguments.sortie)
        return 0

    dossiers = _dossiers(arguments.workers)
    codes = _codes_distincts(dossiers)
    lus = f"{len(dossiers)} dossiers lus sur {len(PATIENTS)}"
    print(f"{lus}, {len(codes)} codes distincts…", file=sys.stderr)
    releve = mesurer(codes, arguments.workers)
    releve["patients"] = dossiers
    rendu = (
        json.dumps(releve, ensure_ascii=False, indent=2)
        if arguments.json
        else patients_en_markdown(dossiers) + "\n" + en_markdown(releve)
    )
    sortie.publier(rendu, arguments.sortie)
    return 0


if __name__ == "__main__":
    sys.exit(main())

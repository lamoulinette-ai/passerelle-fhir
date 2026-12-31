"""Ce que la sonde de terminologie compte, et sur quels dossiers."""

from __future__ import annotations

import pytest
from doubles import ICD10CM, FausseTerminologie, FauxFhir, condition

from passerelle.api.patients import PATIENTS
from passerelle.api.serveurs import PAR_IDENTIFIANT
from passerelle.sondes import terminologie

SNOMED = "http://snomed.info/sct"


@pytest.fixture
def lectures(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Branche les doubles, et rend les bases de serveur interrogées."""
    bases: list[str] = []

    def client(base: str) -> FauxFhir:
        bases.append(base)
        return FauxFhir([condition("44054006"), condition("44054006")])

    monkeypatch.setattr(terminologie, "ClientFhir", client)
    monkeypatch.setattr(
        terminologie, "Terminologie", lambda: FausseTerminologie(inconnus={ICD10CM})
    )
    return bases


def test_chaque_dossier_propose_est_lu_sur_son_serveur(lectures: list[str]) -> None:
    dossiers = terminologie._dossiers()
    assert len(dossiers) == len(PATIENTS)
    attendues = [PAR_IDENTIFIANT[patient.serveurs[0]].base for patient in PATIENTS]
    assert sorted(lectures) == sorted(attendues)


def test_un_code_present_dans_deux_dossiers_compte_une_fois(lectures: list[str]) -> None:
    codes = terminologie._codes_distincts(terminologie._dossiers())
    assert codes == [(SNOMED, "44054006")]


def test_le_taux_se_lit_par_referentiel(lectures: list[str]) -> None:
    codes = [(SNOMED, "44054006"), (SNOMED, "15777000"), (ICD10CM, "I11.0")]
    referentiels = terminologie.mesurer(codes)["referentiels"]
    assert referentiels[SNOMED]["taux"] == 0.5
    assert referentiels[SNOMED]["sans_francais"] == 1
    assert referentiels[ICD10CM]["taux"] == 0.0
    assert referentiels[ICD10CM]["inconnus"] == 1


def test_une_panne_sort_du_taux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(terminologie, "Terminologie", lambda: FausseTerminologie(tombe=True))
    bilan = terminologie.mesurer([(SNOMED, "44054006")])["referentiels"][SNOMED]
    assert bilan["taux"] is None
    assert bilan["injoignables"] == 1


def test_le_releve_se_rend_en_tableau(lectures: list[str]) -> None:
    rendu = terminologie.en_markdown(terminologie.mesurer([(SNOMED, "44054006")]))
    assert f"| {SNOMED} | 1 | 1 | 0 | 0 | 0 | **100.0%** |" in rendu

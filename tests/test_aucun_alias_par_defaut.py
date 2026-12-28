"""Aucun modèle n'est choisi à la place de l'agent, et aucun défaut n'est un ALIAS.

Un alias (`…-latest`, un nom sans version) change de modèle quand le fournisseur le décide.
Un travail, un worker peuvent en nommer un ; le code et ses exemples, non.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from oto_runner import agent_abonnement, agent_conversations, direct, worker
from oto_runner.llm_types import LlmUnavailable

RACINE = Path(__file__).resolve().parent.parent
#: Une version : un nombre après un tiret, en fin de nom (`-5`, `-4-5`, `-2512`, `-4.5`).
_VERSION = re.compile(r"-v?\d+([.-]\d+)*$")
#: Un modèle ouvert publié une seule fois : son nom porte une taille, et désigne ses poids.
_POIDS_UNIQUES = {"gpt-oss-120b"}
_REGLAGE = "OTO_RUNNER_MODEL"
#: La sonde du forfait : un tour sans outil ni donnée, sur le plus petit modèle de
#: l'abonnement. Aucun travail ne tourne dessus.
_SONDE = ("agent_abonnement.py", "haiku")


def est_un_alias(nom: str) -> bool:
    return nom not in _POIDS_UNIQUES and (
        "latest" in nom.lower() or not _VERSION.search(nom.split("/")[-1]))


def _chaines(noeud) -> list:
    return [n.value for n in ast.walk(noeud)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def defauts_du_code(source: str) -> list:
    """Les noms de modèle qu'un module se donne : une constante ou un paramètre `…MODEL…` /
    `modele`, et le repli d'une lecture d'`OTO_RUNNER_MODEL` (`or "x"`, `get(…, "x")`)."""
    out: list = []
    nomme = re.compile(r"(^|_)(model|modele)$", re.I)
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Constant):
            cibles = n.targets if isinstance(n, ast.Assign) else [n.target]
            if any(isinstance(c, ast.Name) and nomme.search(c.id) for c in cibles):
                out += _chaines(n.value)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = n.args
            poses = [*a.posonlyargs, *a.args]
            paires = [*zip(poses[len(poses) - len(a.defaults):], a.defaults),
                      *zip(a.kwonlyargs, a.kw_defaults)]
            out += [v for arg, d in paires if d is not None and nomme.search(arg.arg)
                    for v in _chaines(d)]
        elif isinstance(n, ast.BoolOp) and _REGLAGE in _chaines(n):
            out += [v for v in _chaines(n) if v != _REGLAGE]
        elif isinstance(n, ast.Call) and _REGLAGE in _chaines(n):
            out += [v for v in _chaines(n) if v != _REGLAGE]
    return [v for v in out if v and not v.endswith(":")]   # `sub:` est un préfixe


def modeles_d_un_exemple(texte: str) -> list:
    """`OTO_RUNNER_MODEL=x` et la clé `model: x` d'une déclaration, commentée ou non."""
    return (re.findall(rf"{_REGLAGE}=[\"']?([\w./:-]+)", texte)
            + re.findall(r"^[\s#-]*[\"']?model[\"']?\s*:\s*[\"']?([\w./:-]+)", texte, re.M))


def _exemples() -> list:
    return [f for motif in ("*.md", "*.exemple", "docs/**/*", "scripts/**/*")
            for f in RACINE.glob(motif) if f.is_file()]


@pytest.mark.parametrize("nom", ["mistral-large-latest", "mistral-large", "sub:sonnet",
                                 "Mistral-Large-LATEST", "vendeur/modele"])
def test_un_alias_est_reconnu(nom):
    assert est_un_alias(nom)


@pytest.mark.parametrize("nom", ["mistral-large-4-0", "mistral-medium-2604", "claude-sonnet-5",
                                 "claude-haiku-4-5", "vendeur/modele-4.5", "gpt-oss-120b"])
def test_une_version_passe(nom):
    assert not est_un_alias(nom)


@pytest.mark.parametrize("source", [
    'DEFAULT_MODEL = "m-latest"',
    'DEFAULT_MODEL: str = "m-latest"',
    'def f(*, modele="m-latest"): pass',
    'def f(model="m-latest"): pass',
    'x = os.environ.get("OTO_RUNNER_MODEL") or "m-latest"',
    'x = os.environ.get("OTO_RUNNER_MODEL", "m-latest")',
])
def test_la_garde_voit_chaque_forme_de_defaut(source):
    assert "m-latest" in defauts_du_code(source)


def test_la_garde_voit_les_exemples():
    assert modeles_d_un_exemple("OTO_RUNNER_MODEL=m-latest\n# model: n-latest\n") == [
        "m-latest", "n-latest"]


def test_aucun_defaut_du_code_n_est_un_alias():
    vus = {(f.name, m) for f in [*(RACINE / "oto_runner").rglob("*.py"), *RACINE.glob("*.py"),
                                 *(RACINE / "scripts").rglob("*.py")]
           for m in defauts_du_code(f.read_text(encoding="utf-8"))}
    assert vus, "la garde ne lit plus rien"
    assert {v for v in vus if est_un_alias(v[1])} == {_SONDE}


def test_aucun_exemple_ne_nomme_un_alias():
    vus = {(f.name, m) for f in _exemples()
           for m in modeles_d_un_exemple(f.read_text(encoding="utf-8"))}
    assert vus, "la garde ne lit plus rien"
    assert not {v for v in vus if est_un_alias(v[1])}


# ── Sans modèle nommé : refusé, avant toute dépense ──────────────────────────

@pytest.fixture(params=[agent_conversations, agent_abonnement], ids=["conversations", "abonnement"])
def voie(request, monkeypatch):
    monkeypatch.delenv(_REGLAGE, raising=False)
    return request.param


def test_un_travail_sans_modele_est_refuse_avant_session_et_run(voie, monkeypatch):
    def interdit(*a, **k):
        raise AssertionError("aucune session ne s'ouvre")
    monkeypatch.setattr(worker, "McpSession", interdit)
    monkeypatch.setattr(voie, "run_once", interdit)
    with pytest.raises(worker.SansModele, match="aucun modèle n'est nommé"):
        worker._traiter(None, {"id": 1, "kind": "start", "attempts": 1,
                               "delegated_token": "j", "payload": {"input": "va"}}, voie)


def test_le_modele_du_travail_ou_celui_du_worker_suffit(voie, monkeypatch):
    worker._exiger_modele({"model": "mistral-large-4-0"}, voie)
    monkeypatch.setenv(_REGLAGE, "mistral-large-4-0")
    worker._exiger_modele({}, voie)


def test_l_appel_lui_meme_refuse(monkeypatch):
    monkeypatch.delenv(_REGLAGE, raising=False)
    monkeypatch.setattr(agent_conversations, "post_with_deadline",
                        lambda *a, **k: pytest.fail("rien ne part"))
    with pytest.raises(LlmUnavailable, match="aucun modèle n'est nommé"):
        agent_conversations.run_once(instructions="s", inputs="i", tools=(), api_key="k")


@pytest.mark.parametrize("modele", [None, "mistral-large-4-0"])
def test_le_mode_direct_refuse_la_flotte_au_lancement(monkeypatch, tmp_path, modele):
    """Travail par travail, une flotte sans volume bouclerait sur des refus : ils ne vident
    pas le tableau."""
    monkeypatch.delenv(_REGLAGE, raising=False)
    monkeypatch.setenv("OTO_TOKEN", "jeton")
    monkeypatch.setattr(direct, "get_provider", lambda: agent_conversations)
    monkeypatch.setattr(agent_conversations, "resolve_key", lambda: "k")
    monkeypatch.setattr(direct, "Backend", lambda: None)
    joues = []
    monkeypatch.setattr(direct, "jouer", lambda *a, **k: joues.append(1))
    texte = (RACINE / "docs" / "fleet-example.yaml").read_text(encoding="utf-8")
    flotte = tmp_path / "f.yaml"
    flotte.write_text(texte + (f"\nmodel: {modele}\n" if modele else ""), encoding="utf-8")
    if modele:
        direct.main([str(flotte)])
        assert joues
    else:
        with pytest.raises(SystemExit, match="aucun modèle n'est nommé"):
            direct.main([str(flotte)])
        assert not joues

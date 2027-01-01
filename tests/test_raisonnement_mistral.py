"""Un modèle qui raisonne toujours, servi en Chat Completions chez Mistral.

L'effort du travail part en `reasoning_effort`. La réponse porte alors son contenu en LISTE :
des blocs `thinking`, puis `text`. Le texte rendu est celui des blocs `text` ; le message
entier se rejoue tel quel au tour suivant. Réponses inventées, à la forme documentée.
"""
from __future__ import annotations

import copy

import pytest

from oto_runner import agent_llm_openai as P
from oto_runner import agent_runtime, worker
from tests.test_agent_runtime import FauxTransport

MODELE = "mistral-large-4-0"
_PENSEE = "Je dois lire la ligne avant de répondre."


def _pense(texte: str) -> dict:
    return {"type": "thinking", "thinking": [{"type": "text", "text": texte}]}


_APPEL = {"role": "assistant", "content": [_pense(_PENSEE)],
          "tool_calls": [{"id": "abc123def", "type": "function",
                          "function": {"name": "data_rows", "arguments": '{"n": 1}'}}]}
_FIN = {"role": "assistant", "content": [
    _pense("La ligne suffit."), {"type": "text", "text": "Une ligne lue."}]}


@pytest.fixture
def mistral(monkeypatch):
    """Rend les corps postés ; sert un appel d'outil, puis la conclusion."""
    monkeypatch.setenv("OTO_RUNNER_OPENAI_BASE", "https://api.mistral.ai/v1")
    for cle in ("OTO_RUNNER_EFFORT", "OTO_RUNNER_MODEL", "OTO_RUNNER_MAX_TOKENS",
                "OTO_RUNNER_TEMPERATURE", "OTO_RUNNER_PARALLEL_TOOLS"):
        monkeypatch.delenv(cle, raising=False)
    corps, suite = [], [(_APPEL, "tool_calls"), (_FIN, "stop")]

    def post(url, json=None, **k):
        corps.append(copy.deepcopy(json))
        message, fin = suite[len(corps) - 1]

        class R:
            status_code, text = 200, "{}"

            def json(self):
                return {"model": MODELE, "usage": {"prompt_tokens": 5, "completion_tokens": 9},
                        "choices": [{"message": copy.deepcopy(message), "finish_reason": fin}]}
        return R()

    monkeypatch.setattr(P.requests, "post", post)
    return corps


@pytest.mark.parametrize("effort", ["low", "medium", "high"])
def test_du_travail_a_la_conclusion(mistral, effort):
    spec = worker._spec_du_job({"id": 1, "payload": {
        "model": MODELE, "model_family": "mistral", "effort": effort,
        "max_output_tokens": 16000, "temperature": 0, "tools": ["data_rows"], "max_steps": 5}})
    fil = []
    res = agent_runtime.run(spec, FauxTransport(), P, prompt="va", api_key="k",
                            on_turn=lambda role, neutre, brut: fil.append((role, neutre, brut)))

    assert len(mistral) == 2
    for corps in mistral:
        assert corps["model"] == MODELE and corps["max_tokens"] == 16000
        assert corps["reasoning_effort"] == effort and "reasoning" not in corps
        assert corps["top_p"] == 1, "exigé avec un effort à température 0"
    assert res.reply == "Une ligne lue." and res.stopped == "end_turn"
    assert [s.tool for s in res.steps] == ["data_rows"]

    assert [m for m in mistral[1]["messages"] if m["role"] == "assistant"] == [_APPEL], (
        "le tour qui raisonne se rejoue tel quel, ses blocs compris")
    neutres = [n for role, n, _ in fil if role == "assistant"]
    assert _PENSEE not in str(neutres) and "La ligne suffit" not in str(neutres)
    assert [b for role, _, b in fil if role == "assistant"] == [_APPEL, _FIN]

"""Behaviour tests for the OpenAI model-resolution 404 ported in commit adf9c2824.

Both ``embeddings`` and ``responses`` used to silently fall back to backend index
0 when the requested model was not present in ``request.app.state.OPENAI_MODELS``.
They now refresh the model list and raise a 404 when the model is still unknown.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import openai as openai_router


def _request(models=None):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(OPENAI_MODELS=models if models is not None else {}))
    )


def _admin_user():
    return SimpleNamespace(id='admin-1', role='admin')


async def _empty_refresh(request, user):
    request.app.state.OPENAI_MODELS.clear()
    return {'data': []}


async def _no_such_model(model_id, db=None):
    return None


async def test_embeddings_returns_404_for_an_unregistered_model(monkeypatch):
    monkeypatch.setattr(openai_router, 'get_all_models', _empty_refresh)

    with pytest.raises(HTTPException) as exc_info:
        await openai_router.embeddings(_request(), {'model': 'ghost-model'}, _admin_user())

    assert exc_info.value.status_code == 404
    assert 'ghost-model' in exc_info.value.detail


async def test_responses_returns_404_for_an_unregistered_model(monkeypatch):
    monkeypatch.setattr(openai_router, 'get_all_models', _empty_refresh)
    monkeypatch.setattr(openai_router.Models, 'get_model_by_id', _no_such_model)

    form = openai_router.ResponsesForm(model='ghost-model')

    with pytest.raises(HTTPException) as exc_info:
        await openai_router.responses(_request(), form, _admin_user())

    assert exc_info.value.status_code == 404
    assert 'ghost-model' in exc_info.value.detail

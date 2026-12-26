"""Behaviour tests for the 2026-12-26 upstream sync.

Covers the retained-path fixes ported from upstream between c300080bc and
329d62a727: email normalization, escaped search patterns and bounded search
terms, prompt-cache markers, reasoning-tag fencing, model access checks and
file metadata reads that skip the extracted content column.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from open_webui.internal import db as db_module
from open_webui.models.auths import SigninForm, SignupForm
from open_webui.models.files import File, Files
from open_webui.models.users import UserUpdateForm
from open_webui.routers import models as models_router
from open_webui.routers import openai as openai_router
from open_webui.utils.access_control import check_model_access
from open_webui.utils.chat_variables import split_properties
from open_webui.utils.middleware import _start_tag_pattern
from open_webui.utils.misc import (
    get_system_prompt_from_message,
    limit_search_terms,
    merge_system_messages,
    update_message_content,
    validate_email_format,
)
from open_webui.utils.payload import normalize_payload_keys, strip_cache_control


def test_email_forms_strip_surrounding_whitespace_and_validate():
    assert SigninForm(email='  user@example.com  ', password='secret').email == 'user@example.com'
    signup = SignupForm(name='User', email=' user@example.com ', password='secret')
    assert signup.email == 'user@example.com'
    assert UserUpdateForm(email=' admin@localhost ').email == 'admin@localhost'

    assert validate_email_format('user@example.com')
    assert validate_email_format('user@localhost')
    assert not validate_email_format('user@example.com extra')
    assert not validate_email_format('user@example .com')


def test_prompt_variable_split_keeps_trailing_empty_option():
    assert split_properties('default=', '=') == ['default', '']
    assert split_properties('a=1,', ',') == ['a=1', '']


async def test_search_terms_and_sql_escape_wildcards():
    from open_webui.models.chats import chat_search_terms, chat_search_message_content_match_sql

    terms = chat_search_terms(' '.join(f'w{i}' for i in range(30)))
    assert len(terms) == 12
    assert limit_search_terms(['a', 'a', 'b']) == ['a', 'b']

    for dialect in ('sqlite', 'postgresql'):
        sql = chat_search_message_content_match_sql(dialect, 'key')
        assert "ESCAPE '\\'" in sql


def test_merge_system_messages_preserves_prompt_cache_blocks():
    messages = [
        {'role': 'system', 'content': [{'type': 'text', 'text': 'first', 'cache_control': {'type': 'ephemeral'}}]},
        {'role': 'system', 'content': 'second'},
        {'role': 'user', 'content': 'hello'},
    ]

    merged = merge_system_messages(messages)

    assert merged[0]['role'] == 'system'
    assert isinstance(merged[0]['content'], list)
    assert merged[0]['content'][0]['cache_control'] == {'type': 'ephemeral'}
    assert get_system_prompt_from_message(merged[0]) == 'first\nsecond'
    assert merged[1] == {'role': 'user', 'content': 'hello'}

    plain = merge_system_messages([{'role': 'system', 'content': 'a'}, {'role': 'system', 'content': 'b'}])
    assert plain == [{'role': 'system', 'content': 'a\nb'}]


def test_update_message_content_does_not_mutate_shared_content_blocks():
    shared = {'type': 'text', 'text': 'start'}
    first = {'role': 'system', 'content': [shared]}
    second = {'role': 'system', 'content': [shared]}

    update_message_content(first, 'next')

    assert first['content'][0]['text'] == 'start\nnext'
    assert second['content'][0]['text'] == 'start'


def test_prompt_cache_and_payload_normalization_helpers():
    payload = {
        'model': 'm',
        'Model': 'duplicate',
        'messages': [
            {
                'role': 'system',
                'content': [{'type': 'text', 'text': 'system', 'cache_control': {'type': 'ephemeral'}}],
                'cache_control': {'type': 'ephemeral'},
            },
            {'role': 'user', 'content': 'hi'},
        ],
        'tools': [{'type': 'function', 'function': {'name': 'f'}, 'cache_control': {'type': 'ephemeral'}}],
    }

    normalized = normalize_payload_keys(payload)
    assert 'Model' not in normalized
    assert normalized['model'] == 'm'

    converted = openai_router.convert_to_responses_payload(dict(normalized))
    system_item = converted['input'][0]
    assert system_item['cache_control'] == {'type': 'ephemeral'}
    assert system_item['content'][0]['cache_control'] == {'type': 'ephemeral'}
    assert converted['tools'][0]['cache_control'] == {'type': 'ephemeral'}

    strip_cache_control(payload)
    assert 'cache_control' not in payload['messages'][0]
    assert 'cache_control' not in payload['messages'][0]['content'][0]
    assert 'cache_control' not in payload['tools'][0]


def test_convert_responses_result_keeps_provider_error():
    converted = openai_router.convert_responses_result({'error': {'message': 'bad'}, 'output': []})
    assert converted['error'] == {'message': 'bad'}


def test_reasoning_tag_pattern_rejects_newline_attributes():
    pattern = __import__('re').compile(_start_tag_pattern('<think>'))
    assert pattern.search('<think foo="bar">')
    assert pattern.search('<think foo\nbar>') is None


async def test_check_model_access_rejects_inactive_model():
    model_info = SimpleNamespace(
        id='m1',
        user_id='u1',
        base_model_id=None,
        is_active=False,
    )
    user = SimpleNamespace(id='u1', role='user')

    with pytest.raises(HTTPException) as exc_info:
        await check_model_access(user, model_info, bypass_filter=True)

    assert exc_info.value.status_code == 403


async def test_verify_knowledge_file_access_skips_existing_references(monkeypatch):
    async def deny(*args, **kwargs):
        return False

    monkeypatch.setattr(models_router, 'has_access_to_file', deny)
    user = SimpleNamespace(id='u1', role='user')
    item = {'type': 'file', 'id': 'file-1'}

    await models_router._verify_knowledge_file_access([item], user, None, previous=[item])

    with pytest.raises(HTTPException) as exc_info:
        await models_router._verify_knowledge_file_access([item], user, None)

    assert exc_info.value.status_code == 403


async def test_get_file_by_id_can_skip_extracted_content(monkeypatch):
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        poolclass=StaticPool,
        connect_args={'check_same_thread': False},
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(File.__table__.create)
        monkeypatch.setattr(db_module, 'DATABASE_ENABLE_SESSION_SHARING', True)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            session.add(
                File(
                    id='file-1',
                    user_id='u1',
                    filename='a.txt',
                    path='a.txt',
                    data={'content': 'secret body'},
                    meta={'content_type': 'text/plain'},
                    created_at=1,
                    updated_at=1,
                )
            )
            await session.commit()

            with_content = await Files.get_file_by_id('file-1', db=session)
            without_content = await Files.get_file_by_id('file-1', content=False, db=session)

            assert with_content.data == {'content': 'secret body'}
            assert without_content is not None
            assert without_content.data is None
            assert without_content.filename == 'a.txt'
    finally:
        await engine.dispose()

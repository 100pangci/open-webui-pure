"""Behaviour tests for the message-timestamp change ported in commit adf9c2824.

`ChatMessageTable._apply_message_data` now only bumps ``updated_at`` when at least
one field actually changed, so a re-save carrying identical values no longer
marks the message as freshly updated.

The DB test runs against a throwaway in-memory SQLite engine and passes the
session explicitly, so nothing touches the project's default database.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from open_webui.internal import db as db_module
from open_webui.internal.db import Base
from open_webui.models.chat_messages import ChatMessage, ChatMessages, ChatMessageTable
from open_webui.models.chats import Chat


@pytest.fixture
async def session(monkeypatch):
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        poolclass=StaticPool,
        connect_args={'check_same_thread': False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(
            Base.metadata.create_all,
            tables=[Chat.__table__, ChatMessage.__table__],
        )
    monkeypatch.setattr(db_module, 'DATABASE_ENABLE_SESSION_SHARING', True)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        yield db
    await engine.dispose()


def _detached_message(**overrides) -> ChatMessage:
    values = {
        'id': 'chat-1-m1',
        'chat_id': 'chat-1',
        'user_id': 'user-1',
        'role': 'assistant',
        'content': 'Answer',
        'updated_at': 100,
        'created_at': 1,
    }
    values.update(overrides)
    return ChatMessage(**values)


def test_identical_payload_keeps_existing_updated_at():
    message = _detached_message()

    ChatMessageTable._apply_message_data(message, {'role': 'assistant', 'content': 'Answer'}, 500)

    assert message.updated_at == 100
    assert message.content == 'Answer'


def test_changed_payload_bumps_updated_at():
    message = _detached_message()

    ChatMessageTable._apply_message_data(message, {'content': 'Answer v2'}, 500)

    assert message.updated_at == 500
    assert message.content == 'Answer v2'


async def test_upsert_does_not_touch_updated_at_for_an_identical_save(session):
    session.add(Chat(id='chat', user_id='user', title='t', chat={}, created_at=1, updated_at=1, last_read_at=1))
    await session.commit()

    await ChatMessages.upsert_message('m1', 'chat', 'user', {'role': 'user', 'content': 'hello'}, db=session)

    # Pin updated_at to a sentinel: an identical re-save must leave it alone even
    # though wall-clock time has advanced past it.
    row = await session.get(ChatMessage, 'chat-m1')
    row.updated_at = 7
    await session.commit()

    unchanged = await ChatMessages.upsert_message(
        'm1', 'chat', 'user', {'role': 'user', 'content': 'hello'}, db=session
    )
    assert unchanged.updated_at == 7

    edited = await ChatMessages.upsert_message('m1', 'chat', 'user', {'role': 'user', 'content': 'changed'}, db=session)
    assert edited.content == 'changed'
    assert edited.updated_at != 7

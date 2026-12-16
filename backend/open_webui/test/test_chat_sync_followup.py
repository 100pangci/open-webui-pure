from unittest.mock import AsyncMock

from open_webui import tasks
from open_webui.utils import context_compaction as compaction, middleware


async def test_completed_reply_releases_chat_but_not_other_models(monkeypatch):
    monkeypatch.setattr(tasks, 'item_tasks', {'chat': ['first', 'second']})
    monkeypatch.setattr(tasks, 'tasks', {'first': object(), 'second': object()})
    await tasks.finish_reply(None, {'chat_id': 'chat', 'task_id': 'first'})
    assert await tasks.has_active_tasks(None, 'chat')
    await tasks.finish_reply(None, {'chat_id': 'chat', 'task_id': 'second'})
    assert not await tasks.has_active_tasks(None, 'chat')
    assert set(tasks.tasks) == {'first', 'second'}
    await tasks.cleanup_task(None, 'first', 'chat')
    assert set(tasks.tasks) == {'second'}


async def test_redis_reply_releases_only_its_own_membership():
    redis = AsyncMock()
    await tasks.finish_reply(redis, {'chat_id': 'chat', 'task_id': 'first'})
    redis.srem.assert_awaited_once_with(f'{tasks.REDIS_ITEM_TASKS_KEY}:chat', 'first')
    redis.delete.assert_not_called()


def test_manual_compaction_keeps_historical_usage_but_excludes_it_from_threshold():
    reply = {
        'id': 'a',
        'contextSummary': 'short',
        'usage': {'input_tokens': 8000},
        'info': {'usage': {'input_tokens': 8000}},
    }
    retained, summary = compaction._apply_latest_summary_checkpoint([reply, {'role': 'user', 'content': 'next'}])
    assert not compaction._exceeds_token_threshold(retained, '', summary, 100)
    assert reply['usage'] == reply['info']['usage'] == {'input_tokens': 8000}


async def test_failed_call_after_automatic_compaction_does_not_recompact(monkeypatch):
    config = {
        'enable': True,
        'token_threshold': 100,
        'token_cap': 100,
        'retention_percentage': 40,
        'prompt_template': '',
    }
    monkeypatch.setattr(compaction, '_load_config', AsyncMock(return_value=config))
    generate = AsyncMock(return_value='short')
    monkeypatch.setattr(compaction, '_generate_summary', generate)
    save = AsyncMock()
    monkeypatch.setattr(compaction.Chats, 'upsert_message_to_chat_by_id_and_message_id', save)
    history = [
        {'id': 'u1', 'role': 'user', 'content': 'old'},
        {'id': 'a1', 'role': 'assistant', 'content': 'old', 'parentId': 'u1'},
        {'id': 'u2', 'role': 'user', 'content': 'recent', 'parentId': 'a1'},
        {'id': 'a2', 'role': 'assistant', 'content': 'recent', 'parentId': 'u2', 'usage': {'input_tokens': 8000}},
        {'id': 'u3', 'role': 'user', 'content': 'retry', 'parentId': 'a2'},
    ]
    metadata = {'chat_id': 'chat'}
    _, _, changed = await compaction.compact_messages_for_request(None, None, history, metadata, 'model', {})
    assert changed
    assert save.await_args.args[1] == 'u2'
    history[2].update(save.await_args.args[2])
    monkeypatch.setattr(
        compaction.Chats, 'get_messages_map_by_chat_id', AsyncMock(return_value={m['id']: m for m in history})
    )
    replay = await middleware.load_messages_from_db('chat', 'u3')
    retained, summary, changed = await compaction.compact_messages_for_request(
        None, None, replay, metadata, 'model', {}
    )
    assert not changed and summary == 'short'
    generate.assert_awaited_once()
    assert all('context_compacted_usage_ids' not in m for m in middleware.process_messages_with_output(retained))
    retained.append({'id': 'a3', 'usage': {'input_tokens': 200}})
    assert compaction._exceeds_token_threshold(retained, '', summary, 100)


async def test_archived_state_matches_sqlite_rows(monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from open_webui.internal import db
    from open_webui.models.chats import Chat, Chats

    monkeypatch.setattr(db, 'DATABASE_ENABLE_SESSION_SHARING', True)
    engine = create_async_engine('sqlite+aiosqlite://')
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Chat.__table__.create)
        async with AsyncSession(engine) as session:
            for key, archived in [('old', True), ('new', False)]:
                session.add(Chat(id=key, user_id='u', title=key, archived=archived, created_at=1, updated_at=2))
            await session.commit()
            rows = await Chats.get_chat_title_id_list_by_user_id('u', include_archived=True, db=session)
            assert {row.id: row.archived for row in rows} == {'old': True, 'new': False}
            archived_rows = await Chats.get_archived_chat_list_by_user_id('u', db=session)
            assert [(row.id, row.archived) for row in archived_rows] == [('old', True)]
    finally:
        await engine.dispose()

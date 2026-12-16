"""Behaviour tests for the workspace-model tag filter ported in commit adf9c2824.

`Models.search_models` now filters tags with a JSON-array EXISTS query that
matches both the modern ``{"name": ...}`` tag objects and older rows that stored
a tag as a plain string, replacing the previous brittle ``LIKE`` over the whole
serialised meta blob.

The DB tests run against a throwaway in-memory SQLite engine with an explicit
session, so nothing touches the project's default database and no user/chat rows
are ever created.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from open_webui.internal import db as db_module
from open_webui.internal.db import Base
from open_webui.models.access_grants import AccessGrant
from open_webui.models.models import Model, Models
from open_webui.models.users import User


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
            tables=[Model.__table__, User.__table__, AccessGrant.__table__],
        )
    monkeypatch.setattr(db_module, 'DATABASE_ENABLE_SESSION_SHARING', True)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        yield db
    await engine.dispose()


def _model(model_id: str, tags) -> Model:
    return Model(
        id=model_id,
        user_id='owner',
        base_model_id='gpt-4o',
        name=model_id,
        params={},
        meta={'tags': tags},
        is_active=True,
        created_at=1,
        updated_at=1,
    )


async def test_tag_filter_matches_dict_and_legacy_string_tags(session):
    session.add_all(
        [_model('coding', [{'name': 'Coding'}]), _model('legacy', ['Legacy']), _model('other', [{'name': 'Other'}])]
    )
    await session.commit()

    coding = await Models.search_models('owner', filter={'tag': 'Coding'}, db=session)
    assert coding.total == 1
    assert [item.id for item in coding.items] == ['coding']

    legacy = await Models.search_models('owner', filter={'tag': 'Legacy'}, db=session)
    assert legacy.total == 1
    assert [item.id for item in legacy.items] == ['legacy']


async def test_tag_filter_is_ascii_case_insensitive(session):
    session.add(_model('coding', [{'name': 'Coding'}]))
    await session.commit()

    matches = await Models.search_models('owner', filter={'tag': 'coding'}, db=session)

    assert [item.id for item in matches.items] == ['coding']


async def test_tag_filter_ignores_models_without_a_matching_tag(session):
    session.add_all(
        [
            _model('coding', [{'name': 'Coding'}]),
            # A non-array tags value and a model with no tags at all must be
            # skipped without breaking the JSON query.
            _model('scalar', 'not-an-array'),
            Model(
                id='bare',
                user_id='owner',
                base_model_id='gpt-4o',
                name='bare',
                params={},
                meta={},
                is_active=True,
                created_at=1,
                updated_at=1,
            ),
        ]
    )
    await session.commit()

    missing = await Models.search_models('owner', filter={'tag': 'Missing'}, db=session)

    assert missing.total == 0
    assert missing.items == []

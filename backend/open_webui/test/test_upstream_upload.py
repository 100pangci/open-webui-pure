"""Behaviour tests for the upload-size guard, chunked hashing and the
LocalStorageProvider streaming rewrite introduced while porting upstream dev
fixes (commit adf9c2824).

All tests stay on the default dependency set: they exercise the router and the
local storage provider directly with in-memory file objects and monkeypatched
DB/config access, so no optional package is required.
"""

import hashlib
import io
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from open_webui.routers import files as files_router
from open_webui.storage import provider as storage_provider
from open_webui.storage.provider import LocalStorageProvider


def _fake_config(values: dict):
    async def fake_get(key, *args, **kwargs):
        return values.get(key)

    return fake_get


def _make_upload(content: bytes, *, size, filename='report.txt'):
    # Starlette's UploadFile takes the declared byte size explicitly; passing
    # None mimics a client/proxy that did not announce a content-length.
    return UploadFile(file=io.BytesIO(content), size=size, filename=filename)


def _user():
    return SimpleNamespace(id='user-1', email='user@example.test', name='Test User', role='user')


class _CapturingInsert:
    """Stand-in for Files.insert_new_file that records the submitted FileForm."""

    def __init__(self):
        self.form = None

    async def __call__(self, user_id, form_data, db=None):
        self.form = form_data
        return SimpleNamespace(id=form_data.id, model_dump=lambda: {'id': form_data.id})


def _run_handler(
    upload,
    *,
    metadata=None,
    process=False,
    user=None,
):
    return files_router.upload_file_handler(
        None,
        upload,
        metadata,
        process,
        False,
        user or _user(),
        None,
        None,
    )


@pytest.mark.parametrize(
    ('raw_value', 'expected'),
    [
        (2, 2 * 1024 * 1024),
        ('3', 3 * 1024 * 1024),
        (0, None),
        ('0', None),
        (None, None),
        ('not-a-number', None),
    ],
)
async def test_get_max_file_size_bytes_reads_config(monkeypatch, raw_value, expected):
    monkeypatch.setattr(files_router.Config, 'get', _fake_config({'file.max_size': raw_value}))

    assert await files_router.get_max_file_size_bytes() == expected


async def test_upload_rejects_declared_size_over_limit(monkeypatch):
    upload = _make_upload(b'x', size=2 * 1024 * 1024)
    monkeypatch.setattr(files_router.Config, 'get', _fake_config({'file.max_size': 1}))

    async def fail_upload(*args, **kwargs):
        pytest.fail('storage must not be touched once the size limit is exceeded')

    monkeypatch.setattr(files_router.Storage, 'upload_file', fail_upload)

    with pytest.raises(HTTPException) as exc_info:
        await _run_handler(upload)

    assert exc_info.value.status_code == 413
    assert '1 MB' in exc_info.value.detail


async def test_upload_measures_size_when_client_omits_it(monkeypatch):
    # Just over 1 MiB so the fallback seek-to-end size read trips the 1 MiB cap.
    content = b'y' * (1024 * 1024 + 5)
    upload = _make_upload(content, size=None)
    monkeypatch.setattr(files_router.Config, 'get', _fake_config({'file.max_size': 1}))

    async def fail_upload(*args, **kwargs):
        pytest.fail('storage must not be touched once the size limit is exceeded')

    monkeypatch.setattr(files_router.Storage, 'upload_file', fail_upload)

    with pytest.raises(HTTPException) as exc_info:
        await _run_handler(upload)

    assert exc_info.value.status_code == 413


async def test_upload_hashes_the_full_file_across_chunks(monkeypatch):
    # >64 KiB so the chunked hasher has to re-seek past the first block.
    content = bytes(range(256)) * 600
    upload = _make_upload(content, size=len(content))
    monkeypatch.setattr(files_router.Config, 'get', _fake_config({'file.max_size': None}))

    captured = {}

    def fake_upload(file_obj, filename, tags):
        # The real provider consumes the stream; the hasher must seek back to 0.
        captured['uploaded'] = file_obj.read()
        return len(captured['uploaded']), f'/tmp/{filename}'

    monkeypatch.setattr(files_router.Storage, 'upload_file', fake_upload)
    insert = _CapturingInsert()
    monkeypatch.setattr(files_router.Files, 'insert_new_file', insert)

    await _run_handler(upload)

    assert captured['uploaded'] == content
    assert insert.form.meta['file_hash'] == hashlib.sha256(content).hexdigest()
    assert insert.form.meta['size'] == len(content)


async def test_upload_prefers_client_supplied_hash(monkeypatch):
    content = b'payload-bytes'
    upload = _make_upload(content, size=len(content))
    monkeypatch.setattr(files_router.Config, 'get', _fake_config({'file.max_size': None}))

    def fake_upload(file_obj, filename, tags):
        file_obj.read()
        return len(content), f'/tmp/{filename}'

    monkeypatch.setattr(files_router.Storage, 'upload_file', fake_upload)
    insert = _CapturingInsert()
    monkeypatch.setattr(files_router.Files, 'insert_new_file', insert)

    await _run_handler(upload, metadata={'file_hash': 'client-computed-hash'})

    assert insert.form.meta['file_hash'] == 'client-computed-hash'


def test_local_storage_provider_streams_full_content(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_provider, 'UPLOAD_DIR', str(tmp_path))
    content = b'z' * (200 * 1024)

    size, path = LocalStorageProvider.upload_file(io.BytesIO(content), 'stored.bin', {})

    assert size == len(content)
    assert path == str(tmp_path / 'stored.bin')
    with open(path, 'rb') as handle:
        assert handle.read() == content


def test_local_storage_provider_rejects_empty_file(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_provider, 'UPLOAD_DIR', str(tmp_path))

    with pytest.raises(ValueError):
        LocalStorageProvider.upload_file(io.BytesIO(b''), 'empty.bin', {})

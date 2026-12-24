"""Managed ad media; never fetch URLs supplied by an administrator."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import FileResponse

from app.admin_access import require_permission

router = APIRouter(tags=['rewarded-ad-media'])
MEDIA_PREFIX = '/api/v1/ads/media/'
FILE_NAME = re.compile(r'[0-9a-f]{32}\.(?:png|jpg|mp4)')
TYPES = {'image/png': ('png', 'image', 5 * 1024**2),
         'image/jpeg': ('jpg', 'image', 5 * 1024**2),
         'video/mp4': ('mp4', 'video', 20 * 1024**2)}
MIME_BY_EXT = {item[0]: mime for mime, item in TYPES.items()}


def _root() -> Path | None:
    value = os.getenv('ADS_MEDIA_ROOT', '').strip()
    return Path(value) if value and Path(value).is_absolute() else None


def _managed_file(name: str) -> Path | None:
    root = _root()
    if root is None or not FILE_NAME.fullmatch(name):
        return None
    file = root / name
    return file if file.is_file() and not file.is_symlink() else None


def validate_media_url(url: str, media_type: str) -> None:
    if media_type not in {'image', 'video'}:
        raise ValueError('Unsupported media type')
    if url.startswith(MEDIA_PREFIX):
        file = _managed_file(url.removeprefix(MEDIA_PREFIX))
        if file is None or (file.suffix == '.mp4') != (media_type == 'video'):
            raise ValueError('Managed media not found or wrong type')
        return
    if any(c.isspace() or ord(c) < 32 or c == '\\' for c in url):
        raise ValueError('Invalid media URL')
    parsed = urlsplit(url)
    hosts = {host.strip().lower() for host in os.getenv('ADS_EXTERNAL_MEDIA_HOSTS', '').split(',') if host.strip()}
    if parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443):
        raise ValueError('External media requires an approved HTTPS host')


def matches_container(ext: str, header: bytes) -> bool:
    if ext == 'png':
        return header.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR')
    if ext == 'jpg':
        return header.startswith(b'\xff\xd8\xff')
    if ext == 'mp4' and len(header) >= 16:
        return header[4:8] == b'ftyp' and 16 <= int.from_bytes(header[:4], 'big') <= 1024 and header[8:12] in {b'isom', b'iso2', b'mp41', b'mp42', b'avc1', b'dash', b'M4V '}
    return False


@router.post('/api/v1/admin/ads/media', status_code=201)
async def upload_ad_media(request: Request, _admin=Depends(require_permission('ads.manage'))):
    root = _root()
    if root is None:
        raise HTTPException(503, 'Хранилище рекламных материалов не настроено.')
    config = TYPES.get(request.headers.get('content-type', '').split(';', 1)[0].lower())
    if config is None:
        raise HTTPException(415, 'Поддерживаются PNG, JPEG и MP4.')
    ext, kind, max_size = config
    root.mkdir(exist_ok=True, parents=True)
    name = f'{uuid4().hex}.{ext}'
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.upload-', delete=False) as stream:
            pending = Path(stream.name)
            size = 0
            header = bytearray()
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_size:
                    raise HTTPException(413, 'Рекламный файл слишком большой.')
                if len(header) < 32:
                    header.extend(chunk[:32 - len(header)])
                stream.write(chunk)
        if not matches_container(ext, header):
            raise HTTPException(415, 'Файл не соответствует заявленному формату.')
        pending.replace(root / name)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
    return {'url': MEDIA_PREFIX + name, 'media_type': kind}


def serve_managed_media(name: str, *, cache: bool = True):
    path = _managed_file(name)
    if path is None:
        raise HTTPException(404, 'Материал не найден.')
    return FileResponse(path, media_type=MIME_BY_EXT[path.suffix[1:]], headers={
        'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox",
        'Cache-Control': 'public, max-age=3600' if cache else 'private, no-store',
    })


def _mark_loaded_for_request(request: Request, url: str) -> None:
    try:
        from app.config import settings
        from app.db import SessionLocal
        from app.rewarded_ads_models import AdSession
        from app.telegram_auth import verify_session_token

        player_id = verify_session_token(
            session_token=request.cookies.get('chimera_session', ''),
            session_secret=settings.game_session_secret,
        )
    except Exception:
        return
    from datetime import datetime, timezone
    from sqlalchemy import select

    now = datetime.now(timezone.utc)
    try:
        with SessionLocal.begin() as db:
            rows = db.scalars(select(AdSession).where(
                AdSession.player_id == player_id, AdSession.status == 'reserved',
                AdSession.expires_at > now,
            ).with_for_update()).all()
            for row in rows:
                if row.snapshot.get('media_url') == url and not row.snapshot.get('media_loaded_at'):
                    row.snapshot = {**row.snapshot, 'media_loaded_at': now.isoformat()}
    except Exception:
        # Media delivery is public; bookkeeping must not make the creative unavailable.
        return


@router.get(MEDIA_PREFIX + '{name}')
def get_ad_media(name: str, request: Request):
    response = serve_managed_media(name, cache=False)
    _mark_loaded_for_request(request, MEDIA_PREFIX + name)
    return response

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.rewarded_ads_media import MEDIA_PREFIX, matches_container, validate_media_url


class RewardedAdsMediaTests(unittest.TestCase):
    def test_only_approved_https_sources(self):
        with patch.dict(os.environ, {'ADS_EXTERNAL_MEDIA_HOSTS': 'media.example'}):
            validate_media_url('https://media.example/ad.png', 'image')
            for url in ('http://media.example/ad.png', 'https://media.example:8080/ad.png',
                        'https://user@media.example/ad.png', 'https://other.example/a',
                        'https://media.example\\other.example/a'):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    validate_media_url(url, 'image')

    def test_managed_media_must_exist_and_match_type(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'ADS_MEDIA_ROOT': directory}):
            key = 'a' * 32 + '.mp4'
            (Path(directory) / key).write_bytes(b'fixture')
            validate_media_url(MEDIA_PREFIX + key, 'video')
            for name, kind in ((key, 'image'), ('b' * 32 + '.mp4', 'video'), ('../example.mp4', 'video')):
                with self.subTest(name=name, kind=kind), self.assertRaises(ValueError):
                    validate_media_url(MEDIA_PREFIX + name, kind)

    def test_declared_type_requires_matching_signature(self):
        png = b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR'
        self.assertTrue(matches_container('png', png))
        self.assertFalse(matches_container('jpg', png))
        self.assertFalse(matches_container('mp4', b'<html>not media</html>'))
        self.assertTrue(matches_container('mp4', b'\x00\x00\x00\x18ftypisom' + b'\0' * 4))


    def test_managed_upload_and_delivery_over_http(self):
        from base64 import b64decode
        from fastapi import FastAPI, HTTPException
        from fastapi.testclient import TestClient
        from app.admin_access import get_admin_user
        from app.rewarded_ads_media import router
        from types import SimpleNamespace

        png = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN/cAAAAASUVORK5CYII=')
        app = FastAPI()
        app.include_router(router)
        upload = '/api/v1/admin/ads/media'
        def deny():
            raise HTTPException(401)

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'ADS_MEDIA_ROOT': folder}), TestClient(app) as client:
            app.dependency_overrides[get_admin_user] = deny
            self.assertEqual(client.post(upload, content=png, headers={'Content-Type': 'image/png'}).status_code, 401)
            self.assertEqual(list(Path(folder).iterdir()), [])
            app.dependency_overrides[get_admin_user] = lambda: SimpleNamespace(is_super_admin=True)
            saved = client.post(upload, content=png, headers={'Content-Type': 'image/png'})
            self.assertEqual(saved.status_code, 201, saved.text)
            url = saved.json()['url']
            validate_media_url(url, 'image')
            result = client.get(url)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.content, png)
            self.assertEqual(result.headers['Content-Type'], 'image/png')
            self.assertEqual(result.headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(result.headers['Cache-Control'], 'private, no-store')
            partial = client.get(url, headers={'Range': 'bytes=0-7'})
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(partial.content, png[:8])
            self.assertEqual(len(list(Path(folder).iterdir())), 1)


if __name__ == '__main__':
    unittest.main()

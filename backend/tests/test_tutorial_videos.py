"""Обучающие YouTube-ролики: единый конфиг RU/EN/ZH и публичный endpoint."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.tutorial_videos import (
    SUPPORTED_VIDEO_LANGUAGES,
    tutorial_video_id,
    tutorial_video_url,
    tutorial_videos_payload,
)

VIDEO_IDS = {
    "ru": "ruAbCdEfGh1",
    "en": "enIjKlMnOp2",
    "zh": "zhQrStUvWx3",
}


def _env(ids: dict[str, str]) -> dict[str, str]:
    return {
        f"TUTORIAL_VIDEO_ID_{language.upper()}": ids.get(language, "")
        for language in SUPPORTED_VIDEO_LANGUAGES
    }


class TutorialVideoConfigTests(unittest.TestCase):
    def test_published_default_ids_are_configured(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            payload = tutorial_videos_payload()
        expected = {
            "ru": "tbURNnVxlvg",
            "en": "eLk2SQqudeI",
            "zh": "CJLBoUl_Wqk",
        }
        for language, video_id in expected.items():
            self.assertEqual(payload[language]["videoId"], video_id)

    def test_explicitly_empty_env_hides_a_language(self) -> None:
        env = _env({})
        with patch.dict(os.environ, env, clear=False):
            self.assertIsNone(tutorial_videos_payload()["ru"]["videoId"])

    def test_unconfigured_languages_are_null(self) -> None:
        with patch.dict(os.environ, _env({}), clear=False):
            payload = tutorial_videos_payload()
            self.assertEqual(
                tutorial_video_id("ru"), ""
            )
            self.assertIsNone(tutorial_video_url("en"))
        for language in SUPPORTED_VIDEO_LANGUAGES:
            self.assertEqual(
                payload[language],
                {"videoId": None, "url": None, "embedUrl": None},
            )

    def test_each_language_has_its_own_embed_and_watch_url(self) -> None:
        with patch.dict(os.environ, _env(VIDEO_IDS), clear=False):
            payload = tutorial_videos_payload()
            watch_urls = {
                language: tutorial_video_url(language)
                for language in SUPPORTED_VIDEO_LANGUAGES
            }
        for language, video_id in VIDEO_IDS.items():
            self.assertEqual(payload[language]["videoId"], video_id)
            self.assertEqual(
                payload[language]["embedUrl"],
                f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0",
            )
            self.assertEqual(
                watch_urls[language],
                f"https://www.youtube.com/watch?v={video_id}",
            )

    def test_common_youtube_links_are_accepted_as_ids(self) -> None:
        env = _env({
            "ru": f"https://youtu.be/{VIDEO_IDS['ru']}?si=test",
            "en": f"https://www.youtube.com/watch?v={VIDEO_IDS['en']}&t=3s",
            "zh": f"https://m.youtube.com/shorts/{VIDEO_IDS['zh']}",
        })
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(tutorial_video_id("ru"), VIDEO_IDS["ru"])
            self.assertEqual(tutorial_video_id("en-US"), VIDEO_IDS["en"])
            self.assertEqual(tutorial_video_id("zh-hans"), VIDEO_IDS["zh"])

    def test_invalid_id_or_foreign_url_is_ignored(self) -> None:
        env = _env({
            "ru": "short",
            "en": "https://example.com/watch?v=" + VIDEO_IDS["en"],
            "zh": "zhQrStUvWxY3",  # 12 chars instead of 11
        })
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(tutorial_video_id("ru"), "")
            self.assertEqual(tutorial_video_id("en"), "")
            self.assertEqual(tutorial_video_id("zh"), "")
            self.assertIsNone(tutorial_video_url("ru"))


class TutorialVideoEndpointTests(unittest.TestCase):
    def test_endpoint_is_public_and_returns_all_three_languages(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        with patch.dict(os.environ, _env(VIDEO_IDS), clear=False):
            response = TestClient(app).get("/api/v1/content/tutorial-videos")
            expected = tutorial_videos_payload()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        self.assertEqual(set(response.json()), set(SUPPORTED_VIDEO_LANGUAGES))


if __name__ == "__main__":
    unittest.main()

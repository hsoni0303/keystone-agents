import base64
import json
import unittest
from unittest.mock import AsyncMock, Mock

from langchain_core.messages import AIMessage

from keystone.practice.visual import KeystoneVision, observe, practice, validate

from .visual_demo import ANSWERS


class VisualTests(unittest.IsolatedAsyncioTestCase):
    async def test_permission_and_unsupported(self):
        vision = AsyncMock()
        self.assertEqual((await practice("text", vision)).status, "denied")
        self.assertEqual((await practice("https://example.org", vision, authorized=True)).status, "handoff")
        vision.propose.assert_not_called()

    async def test_document_boundary(self):
        for url in ("https://practice.invalid.evil/card", "https://practice.invalid/other"):
            page = Mock(url=url, frames=[None])
            with self.assertRaises(ValueError):
                await observe(page)
            page.locator.assert_not_called()

    def test_invalid(self):
        for kind, raw in [
            ("choice", '{"do":"choose","value":true}'),
            ("text", '{"do":"fill","value":"a!"}'),
            ("slider", '{"do":"slide","value":11}'),
            ("rotation", '{"do":"rotate","value":-1}'),
            ("choice", '{"do":"fill","value":1}'),
            ("choice", '{"do":"choose","value":1,"selector":"body"}'),
        ]:
            with self.assertRaises(ValueError):
                validate(kind, raw)

    async def test_provider_and_cards(self):
        for kind, (operation, value) in ANSWERS.items():
            with self.subTest(kind=kind):
                models = Mock()
                reply = AIMessage(content=json.dumps({"do": operation, "value": value}))
                invoke = models.get.return_value.ainvoke = AsyncMock(return_value=reply)
                result = await practice(kind, KeystoneVision(models, "vision"), authorized=True)
                self.assertEqual((result.status, result.attempts), ("verified", 1))
                models.get.assert_called_once_with("vision", "low")
                message = invoke.await_args.args[0][0]
                url = message["content"][0]["image_url"]["url"]
                self.assertTrue(base64.b64decode(url.split(",")[1]).startswith(b"\x89PNG"))

    async def test_retry_limit(self):
        vision = AsyncMock()
        vision.propose.return_value = '{"do":"slide","value":0}'
        result = await practice("slider", vision, authorized=True)
        self.assertEqual((result.status, result.attempts), ("handoff", 3))

    async def test_uncertain(self):
        vision = AsyncMock()
        vision.propose.return_value = "null"
        result = await practice("text", vision, authorized=True)
        self.assertEqual((result.status, result.attempts), ("handoff", 0))

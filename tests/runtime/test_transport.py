from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from decor2hl7.runtime.transport_config import adapter_names
from decor2hl7.runtime import transport


class _Response:
    def __init__(self, status: int = 202) -> None:
        self.status = status

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_: object) -> None:
        return None


class TransportTests(unittest.TestCase):
    def test_adapter_names_expose_the_closed_built_in_set(self) -> None:
        self.assertEqual(adapter_names(), ("http-post", "spool"))

    def test_spool_atomically_publishes_xml_and_sidecar_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            document = workspace / "out" / "case-v1.xml"
            document.parent.mkdir()
            document.write_bytes(b"<ClinicalDocument/>")
            document.with_suffix(".json").write_text(
                '{"key":"case","prepared_at":"2026-01-01T00:00:00+00:00"}\n', encoding="utf-8"
            )
            site = {"transport": {"adapter": "spool", "directory": "spool"}}

            self.assertFalse(transport.is_published(document, site, workspace=workspace))
            self.assertFalse((workspace / "spool").exists())
            ok, message = transport.send(document, site, workspace=workspace)
            self.assertTrue(ok, message)
            self.assertTrue(transport.is_published(document, site, workspace=workspace))
            published = list((workspace / "spool").glob("*/case-v1"))
            self.assertEqual(len(published), 1)
            self.assertEqual(
                (published[0] / document.name).read_bytes(), b"<ClinicalDocument/>"
            )
            self.assertTrue((published[0] / "case-v1.json").is_file())

            self.assertTrue(transport.send(document, site, workspace=workspace)[0])
            document.write_bytes(b"<different/>")
            ok, message = transport.send(document, site, workspace=workspace)
            self.assertFalse(ok)
            self.assertIn("different content", message)

    def test_http_post_adapter_sends_one_xml_document(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            document = Path(tmp) / "document.xml"
            document.write_bytes(b"<ClinicalDocument/>")
            site = {"transport": {
                "adapter": "http-post",
                "url": "https://receiver.example/cda",
                "timeout": 17,
                "headers": {"Authorization": "Bearer test"},
            }}

            with patch(
                "decor2hl7.runtime.transport.urllib.request.urlopen",
                return_value=_Response(),
            ) as urlopen:
                result = transport.send(document, site)

            self.assertEqual(result, (True, "HTTP 202"))
            request = urlopen.call_args.args[0]
            self.assertEqual(request.full_url, "https://receiver.example/cda")
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.data, b"<ClinicalDocument/>")
            self.assertEqual(request.get_header("Authorization"), "Bearer test")
            self.assertEqual(urlopen.call_args.kwargs["timeout"], 17)

    def test_spool_retry_uses_preparation_month_instead_of_current_month(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "case-v1.xml"
            path.write_bytes(b"<ClinicalDocument/>")
            path.with_suffix(".json").write_text('{"prepared_at":"2024-12-31T23:59:59+00:00"}')
            site = {"transport": {"adapter": "spool", "directory": "spool"}}
            self.assertTrue(transport.send(path, site, workspace=root)[0])
            self.assertTrue(transport.send(path, site, workspace=root)[0])
            self.assertTrue((root / "spool/2024-12/case-v1/case-v1.xml").is_file())
            self.assertEqual(len(list((root / "spool").glob("*/*"))), 1)

    def test_explicit_http_post_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            document = Path(tmp) / "document.xml"
            document.write_bytes(b"<ClinicalDocument/>")
            site = {"transport": {
                "adapter": "http-post", "url": "http://receiver.example/cda", "timeout": 60, "headers": {},
            }}
            with patch(
                "decor2hl7.runtime.transport.urllib.request.urlopen",
                return_value=_Response(),
            ):
                self.assertEqual(transport.send(document, site), (True, "HTTP 202"))

    def test_http_post_reports_non_success_and_network_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            document = Path(tmp) / "document.xml"
            document.write_bytes(b"<ClinicalDocument/>")
            site = {"transport": {"adapter": "http-post", "url": "https://receiver.example/cda"}}

            with patch(
                "decor2hl7.runtime.transport.urllib.request.urlopen",
                return_value=_Response(503),
            ):
                self.assertEqual(
                    transport.send(document, site), (False, "HTTP 503")
                )
            with patch(
                "decor2hl7.runtime.transport.urllib.request.urlopen",
                side_effect=OSError("connection refused"),
            ):
                self.assertEqual(
                    transport.send(document, site),
                    (False, "connection refused"),
                )

    def test_http_post_defaults_are_normalized_before_dispatch(self) -> None:
        adapter, config, error = transport._configured_adapter({
            "transport": {
                "adapter": "http-post",
                "url": "https://receiver.example/cda",
                "headers": {"X-Retry": 2, "X-Enabled": True},
            }
        })
        self.assertIsNotNone(adapter)
        self.assertEqual(error, "")
        self.assertEqual(config, {
            "adapter": "http-post",
            "url": "https://receiver.example/cda",
            "timeout": 60,
            "headers": {"X-Retry": "2", "X-Enabled": "True"},
        })

    def test_unknown_adapter_is_rejected_before_io(self) -> None:
        missing = Path("does-not-exist.xml")
        with patch("decor2hl7.runtime.transport.urllib.request.urlopen") as urlopen:
            ok, message = transport.send(
                missing, {"transport": {"adapter": "receiver-v1"}}
            )
        self.assertFalse(ok)
        self.assertIn("unknown transport.adapter 'receiver-v1'", message)
        urlopen.assert_not_called()

    def test_adapter_rejects_options_outside_its_contract(self) -> None:
        missing = Path("does-not-exist.xml")
        with patch("decor2hl7.runtime.transport.urllib.request.urlopen") as urlopen:
            ok, message = transport.send(missing, {"transport": {
                "adapter": "http-post",
                "url": "https://receiver.example/cda",
                "batch_size": 10,
            }})
        self.assertFalse(ok)
        self.assertEqual(
            message, "unsupported transport option(s) for http-post: batch_size"
        )
        urlopen.assert_not_called()

    def test_http_post_configuration_is_validated_before_io(self) -> None:
        cases: list[tuple[dict[str, Any], str]] = [
            ({}, "transport.url is not configured"),
            ({"url": "file:///tmp/out"}, "absolute HTTP or HTTPS URL"),
            ({"url": "https://[invalid"}, "absolute HTTP or HTTPS URL"),
            ({"url": "https://receiver.example", "timeout": 0}, "positive integer"),
            ({"url": "https://receiver.example", "timeout": True}, "positive integer"),
            ({"url": "https://receiver.example", "headers": []}, "must be an object"),
            ({"url": "https://receiver.example", "headers": {"": "value"}}, "header names"),
            ({"url": "https://receiver.example", "headers": {"X-Test\nInjected": "value"}}, "header names"),
            ({"url": "https://receiver.example", "headers": {"X-Test": "value\r\nInjected"}}, "single-line value"),
            ({"url": "https://receiver.example", "headers": {"X-Test": []}}, "scalar value"),
        ]
        for config, expected in cases:
            with self.subTest(config=config):
                with patch("decor2hl7.runtime.transport.urllib.request.urlopen") as urlopen:
                    ok, message = transport.send(
                        Path("does-not-exist.xml"), {"transport": {"adapter": "http-post", **config}}
                    )
                self.assertFalse(ok)
                self.assertIn(expected, message)
                urlopen.assert_not_called()

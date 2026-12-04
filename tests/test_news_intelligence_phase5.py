import os
import unittest
from datetime import date, datetime, timezone
from unittest.mock import Mock, patch

import aventa_pulse as core
from engines.news_intelligence_engine import (
    API_KEY_ENV,
    NEWS_DATA_UNAVAILABLE,
    NewsIntelligenceEngine,
    _fetch_calendar,
    parse_calendar_events,
)


def event_row(
    *,
    date_value="2026-04-15T13:30:00",
    importance=3,
    date_span=0,
    country="United States",
    currency="",
    name="CPI",
):
    return {
        "CalendarID": "event-1",
        "Date": date_value,
        "Country": country,
        "Event": name,
        "Importance": importance,
        "DateSpan": date_span,
        "Currency": currency,
    }


class NewsIntelligencePhaseFiveTests(unittest.TestCase):
    def test_parser_keeps_only_high_impact_exact_time_events_as_utc(self):
        events = parse_calendar_events([
            event_row(),
            event_row(importance=2, name="Medium impact"),
            event_row(date_span=1, name="Estimated time"),
        ])

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_name, "CPI")
        self.assertEqual(events[0].event_time_utc.tzinfo, timezone.utc)

    def test_parser_marks_invalid_calendar_payload_unavailable(self):
        with self.assertRaises(ValueError):
            parse_calendar_events({"error": "invalid response"})
        with self.assertRaises(ValueError):
            parse_calendar_events([{"Importance": 3}])

    def test_refresh_reads_key_from_environment_and_caches_events(self):
        calls = []

        def fetcher(api_key, start_date, end_date):
            calls.append((api_key, start_date, end_date))
            return [event_row()]

        engine = NewsIntelligenceEngine(fetcher)
        try:
            with patch.dict(os.environ, {API_KEY_ENV: "test-key"}):
                self.assertTrue(engine._refresh_once())
            self.assertEqual(calls[0][0], "test-key")
            self.assertEqual(engine._status, "AKTIF")
            self.assertEqual(len(engine._events), 1)
        finally:
            engine.stop()

    def test_api_key_is_sent_in_authorization_header_not_url(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b"[]"

        with patch(
                "engines.news_intelligence_engine.urlopen",
                return_value=response) as urlopen_mock:
            payload = _fetch_calendar(
                "secret-test-key", date(2026, 4, 14), date(2026, 4, 22)
            )

        request = urlopen_mock.call_args.args[0]
        self.assertEqual(payload, [])
        self.assertEqual(request.get_header("Authorization"), "secret-test-key")
        self.assertNotIn("secret-test-key", request.full_url)

    def test_refresh_without_key_reports_unavailable_without_network_access(self):
        engine = NewsIntelligenceEngine(
            lambda *_: self.fail("fetch must not run without an API key")
        )
        try:
            with patch.dict(os.environ, {API_KEY_ENV: ""}):
                self.assertFalse(engine._refresh_once())
            decision = engine.evaluate(
                enabled=True,
                data_required=True,
                symbol="XAUUSD",
                now_utc=datetime(2026, 4, 15, 13, 30, tzinfo=timezone.utc),
                broker_utc_offset_hours=0,
                pre_block_minutes=15,
                post_block_minutes=15,
            )
        finally:
            engine.stop()

        self.assertEqual(decision.status, NEWS_DATA_UNAVAILABLE)
        self.assertIn(NEWS_DATA_UNAVAILABLE, decision.blocking_reason)
        optional_decision = engine.evaluate(
            enabled=True,
            data_required=False,
            symbol="XAUUSD",
            now_utc=datetime(2026, 4, 15, 13, 30, tzinfo=timezone.utc),
            broker_utc_offset_hours=0,
            pre_block_minutes=15,
            post_block_minutes=15,
        )
        self.assertEqual(optional_decision.blocking_reason, "")

    def test_matching_high_impact_event_blocks_in_broker_time_window(self):
        engine = NewsIntelligenceEngine(lambda *_: [event_row()])
        try:
            with patch.dict(os.environ, {API_KEY_ENV: "test-key"}):
                self.assertTrue(engine._refresh_once())
            decision = engine.evaluate(
                enabled=True,
                data_required=False,
                symbol="EURUSD",
                now_utc=datetime(2026, 4, 15, 13, 15, tzinfo=timezone.utc),
                broker_utc_offset_hours=2,
                pre_block_minutes=15,
                post_block_minutes=15,
            )
            during_post_window = engine.evaluate(
                enabled=True,
                data_required=False,
                symbol="EURUSD",
                now_utc=datetime(2026, 4, 15, 13, 45, tzinfo=timezone.utc),
                broker_utc_offset_hours=2,
                pre_block_minutes=15,
                post_block_minutes=15,
            )
            after_window = engine.evaluate(
                enabled=True,
                data_required=False,
                symbol="EURUSD",
                now_utc=datetime(2026, 4, 15, 13, 46, tzinfo=timezone.utc),
                broker_utc_offset_hours=2,
                pre_block_minutes=15,
                post_block_minutes=15,
            )
        finally:
            engine.stop()

        self.assertEqual(decision.status, "TERHALANG")
        self.assertIn("15:30 waktu broker", decision.blocking_reason)
        self.assertEqual(during_post_window.status, "TERHALANG")
        self.assertEqual(after_window.status, "AKTIF")

    def test_unrelated_currency_event_does_not_block_pair(self):
        engine = NewsIntelligenceEngine(
            lambda *_: [event_row(country="Canada")]
        )
        try:
            with patch.dict(os.environ, {API_KEY_ENV: "test-key"}):
                self.assertTrue(engine._refresh_once())
            decision = engine.evaluate(
                enabled=True,
                data_required=False,
                symbol="EURUSD",
                now_utc=datetime(2026, 4, 15, 13, 30, tzinfo=timezone.utc),
                broker_utc_offset_hours=0,
                pre_block_minutes=15,
                post_block_minutes=15,
            )
        finally:
            engine.stop()

        self.assertEqual(decision.status, "AKTIF")

    def test_news_config_defaults_off_and_validation_rejects_required_without_filter(self):
        config = core.Config()
        core._validate_engine_settings(config)
        self.assertFalse(config.news_filter_enabled)
        self.assertFalse(config.news_data_required)
        self.assertEqual(config.news_refresh_interval_sec, 300)

        config.news_data_required = True
        with self.assertRaises(ValueError):
            core._validate_engine_settings(config)


if __name__ == "__main__":
    unittest.main()

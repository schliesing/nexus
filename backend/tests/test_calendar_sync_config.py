import unittest

from nexus_core.calendar_sync import (
    CalendarSyncService,
    GoogleCalendarMCPProvider,
    NoopCalendarSyncProvider,
    build_calendar_sync_service_from_env,
)


class CalendarSyncConfigTests(unittest.TestCase):
    def test_builds_google_calendar_mcp_provider_from_env(self):
        service = build_calendar_sync_service_from_env(
            {
                "CALENDAR_SYNC_PROVIDER": "google-calendar-mcp",
                "GOOGLE_CALENDAR_ID": "primary",
            }
        )

        self.assertIsInstance(service, CalendarSyncService)
        self.assertIsInstance(service.providers[0], GoogleCalendarMCPProvider)
        self.assertEqual(service.providers[0].calendar_id, "primary")

    def test_noop_provider_is_explicit(self):
        service = build_calendar_sync_service_from_env({"CALENDAR_SYNC_PROVIDER": "noop"})

        self.assertIsInstance(service.providers[0], NoopCalendarSyncProvider)


if __name__ == "__main__":
    unittest.main()

import sys
import tempfile
import unittest
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import xml.etree.ElementTree as ET
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import refresh_profile


class ContributionStreakTests(unittest.TestCase):
    def test_current_streak_and_best_streak_are_counted_across_gaps(self):
        today = datetime.now(timezone.utc).date()
        active_days = {today, today - timedelta(days=1)}
        active_days.update(today - timedelta(days=offset) for offset in range(4, 8))
        calendar = [
            {
                "date": (today - timedelta(days=offset)).isoformat(),
                "contributionCount": int(today - timedelta(days=offset) in active_days),
            }
            for offset in range(9)
        ]

        self.assertEqual(refresh_profile.current_and_best_streak(calendar), (2, 4))

    def test_yesterday_streak_remains_current_when_today_is_empty(self):
        today = datetime.now(timezone.utc).date()
        calendar = [
            {
                "date": (today - timedelta(days=offset)).isoformat(),
                "contributionCount": int(offset in (1, 2)),
            }
            for offset in range(4)
        ]

        self.assertEqual(refresh_profile.current_and_best_streak(calendar), (2, 2))


class CommitCountTests(unittest.TestCase):
    def test_all_time_commit_count_uses_bounded_year_half_queries(self):
        with patch.object(
            refresh_profile,
            "graphql",
            return_value={"user": {"c2025h1": {"totalCommitContributions": 12}, "c2025h7": {"totalCommitContributions": 8}}},
        ) as request:
            count = refresh_profile.total_commits(
                "test-token",
                datetime(2025, 12, 31, tzinfo=timezone.utc),
            )

        self.assertEqual(count, 20)
        request.assert_called_once()
        query = request.call_args.args[0]
        self.assertEqual(query.count("contributionsCollection("), 36)
        self.assertIn('from: "2008-01-01T00:00:00Z"', query)


class ContributionGraphTests(unittest.TestCase):
    def test_graph_contains_exactly_the_requested_365_days(self):
        today = datetime.now(timezone.utc).date()
        days = [
            {
                "date": (today - timedelta(days=offset)).isoformat(),
                "contributionCount": offset % 3,
            }
            for offset in range(364, -1, -1)
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            original_generated = refresh_profile.GENERATED
            refresh_profile.GENERATED = Path(temp_dir)
            try:
                refresh_profile.write_activity(days, sum(day["contributionCount"] for day in days))
                root = ET.parse(Path(temp_dir) / "activity-graph.svg").getroot()
            finally:
                refresh_profile.GENERATED = original_generated

        daily_cells = [element for element in root.iter() if element.tag.endswith("rect") and any(child.tag.endswith("title") for child in element)]
        self.assertEqual(len(daily_cells), 365)


class ProfileRefreshTests(unittest.TestCase):
    def test_refresh_writes_live_panels_and_latest_repository_links(self):
        today = datetime.now(timezone.utc).date().isoformat()
        repo = {
            "name": "verified-project",
            "html_url": "https://github.com/Monika280803/verified-project",
            "description": "Verified project",
            "languages_url": "https://api.github.com/repos/Monika280803/verified-project/languages",
            "pushed_at": "2026-12-01T00:00:00Z",
        }
        calendar = [{"date": today, "contributionCount": 1}]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            generated = root / "assets" / "generated"
            generated.mkdir(parents=True)
            city = root / "profile-3d-contrib" / "profile-night-view.svg"
            city.parent.mkdir()
            city.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
            readme = root / "README.md"
            readme.write_text(
                "<!-- STATS:START -->x<!-- STATS:END -->\n"
                "<!-- ACTIVITY:START -->x<!-- ACTIVITY:END -->\n"
                "<!-- CITY:START -->x<!-- CITY:END -->\n"
                "<!-- PROJECTS:START -->x<!-- PROJECTS:END -->",
                encoding="utf-8",
            )
            with (
                patch.object(refresh_profile, "ROOT", root),
                patch.object(refresh_profile, "GENERATED", generated),
                patch.object(refresh_profile, "README", readme),
                patch.object(refresh_profile, "fetch_repositories", return_value=[repo]),
                patch.object(refresh_profile, "total_commits", return_value=17),
                patch.object(refresh_profile, "get_calendar", return_value=(calendar, 1)),
                patch.object(refresh_profile, "search_count", side_effect=[2, 3]),
                patch.object(refresh_profile, "rest", return_value=({"Python": 10}, {})),
                patch.dict(os.environ, {"GH_TOKEN": "test-token"}),
            ):
                refresh_profile.main()

            updated_readme = readme.read_text(encoding="utf-8")
            self.assertIn("assets/generated/stats.svg", updated_readme)
            self.assertIn("assets/generated/activity-graph.svg", updated_readme)
            self.assertIn("assets/generated/contribution-city.svg", updated_readme)
            self.assertIn("https://github.com/Monika280803/verified-project", updated_readme)
            stats = (generated / "stats.svg").read_text(encoding="utf-8")
            self.assertIn(">17</text>", stats)
            ET.parse(generated / "stats.svg")
            ET.parse(generated / "activity-graph.svg")


if __name__ == "__main__":
    unittest.main()

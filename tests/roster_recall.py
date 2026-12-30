"""Roster Recall keeps the newest completed game when NHL data is delayed."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('builder', ROOT / 'build_sweater.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def players(start):
    def row(i):
        return {'playerId': start + i, 'toi': '14:00'}
    return {'forwards': [row(i) for i in range(12)], 'defense': [row(i) for i in range(12, 18)],
            'goalies': [row(18), row(19)]}


class RosterRecall(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name) / 'lineups.json'
        self.enterContext(patch.multiple(builder, LINEUP_CACHE=self.cache, TEAMS=['BOS', 'NJD']))
        self.old = {'game': 1, 'date': '2026-12-14', 'method': 'shifts'}
        self.cache.write_text(json.dumps({'teams': {'BOS': self.old, 'NJD': self.old}}))
        self.game = {'id': 2, 'gameState': 'FINAL', 'gameDate': '2026-12-27'}
        self.box = {'homeTeam': {'abbrev': 'BOS'}, 'awayTeam': {'abbrev': 'NJD'},
                    'playerByGameStats': {'homeTeam': players(1), 'awayTeam': players(21)}}
        self.shifts = []
        self.games = [dict(self.game, id=3, gameDate='2026-12-29', gameState='LIVE'), self.game,
                      dict(self.game, id=1, gameDate='2026-12-14', gameState='OFF')]
        self.calls = []

        def fetch(url, timeout):
            self.calls.append(url)
            if 'club-schedule-season' in url:
                return {'games': self.games}
            if 'boxscore' in url:
                return self.box
            if not self.shifts:
                raise HTTPError(url, 503, 'shift chart unavailable', {}, None)
            return {'data': self.shifts}
        self.enterContext(patch.object(builder, 'get_json', fetch))

    def test_box_score_first_then_upgrade_the_same_game_to_shifts(self):
        first = builder.fetch_roster_lineups()
        self.assertEqual(self.calls.count(builder.BOXSCORE_API.format(game=2)), 1)
        self.assertEqual(first['BOS']['game'], 2)
        self.assertEqual(first['NJD']['method'], 'dressed')
        self.shifts = [{'playerId': offset + i, 'period': 1, 'startTime': '00:00', 'endTime': '06:00'}
                       for offset in (0, 20) for i in (1, 3, 6, 13, 15)]
        next_build = builder.fetch_roster_lineups()
        self.assertEqual(next_build['BOS']['method'], 'shifts')
        self.assertEqual(next_build['BOS']['f'][0], [1, 3, 6])
        self.assertEqual(next_build['NJD']['d'][0], [33, 35])
        self.assertEqual(json.loads(self.cache.read_text())['teams'], next_build)
        self.calls.clear()
        self.assertEqual(builder.fetch_roster_lineups(), next_build)
        self.assertEqual(len(self.calls), 2, 'Only check schedules once both shift lineups are cached')

    def test_partial_box_score_or_older_schedule_cannot_replace_valid_lineups(self):
        del self.box['playerByGameStats']['homeTeam']
        self.assertEqual(builder.fetch_roster_lineups()['BOS'], self.old)
        self.games = [dict(self.game, gameDate='2026-12-11')]
        self.calls.clear()
        self.assertEqual(builder.fetch_roster_lineups()['BOS'], self.old)
        self.assertEqual(len(self.calls), 2)


if __name__ == '__main__':
    unittest.main()

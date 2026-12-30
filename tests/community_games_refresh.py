"""Regressions for stale Grid connections and official trade-season evidence."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('grid_refresh', ROOT / 'tools/community_games/refresh_grid.py')
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class GridRefresh(unittest.TestCase):
    def landing(self):
        return {'playerId':8483442,'firstName':{'default':'Jagger'},'lastName':{'default':'Firkus'},
                'position':'R','birthCountry':'CAN','birthDate':'2004-04-29','inHHOF':0,'careerTotals':{},
                'seasonTotals':[{'leagueAbbrev':'NHL','gameTypeId':2,'season':20262027,'gamesPlayed':1},
                                {'leagueAbbrev':'AHL','gameTypeId':2,'season':20262027,'gamesPlayed':10},
                                {'leagueAbbrev':'NHL','gameTypeId':3,'season':20262027,'gamesPlayed':3}]}

    def test_debut_bio_uses_official_identity_and_regular_season_nhl_games_only(self):
        bio=refresh.landing_bio(8483442,self.landing())
        self.assertEqual((bio['skaterFullName'],bio['gamesPlayed'],bio['birthCountryCode']),('Jagger Firkus',1,'CAN'))
        self.assertEqual(bio['isInHallOfFameYn'],'N')
        landing=self.landing();landing['careerTotals']={'regularSeason':{'gamesPlayed':12}}
        landing['seasonTotals'].append(deepcopy(landing['seasonTotals'][0]))
        self.assertEqual(refresh.landing_bio(8483442,landing)['gamesPlayed'],12,'Prefer explicit career totals when available')

    def test_missing_or_ambiguous_landing_bios_cannot_invent_player_facts(self):
        for change in [lambda r:r.update(playerId=1),lambda r:r.pop('inHHOF'),lambda r:r.update(seasonTotals=[]),
                       lambda r:r['seasonTotals'].append(deepcopy(r['seasonTotals'][0])),lambda r:r['seasonTotals'][0].update(gamesPlayed=0),
                       lambda r:r.update(birthCountry='unknown'),lambda r:r.update(birthDate='bad')]:
            landing=self.landing();change(landing)
            with self.assertRaises(ValueError):refresh.landing_bio(8483442,landing)

    def test_refresh_fetches_and_audits_missing_bio_for_a_verified_debut(self):
        bank={'team_cutoff':2025,'players':[[1,'Existing Player','C','CAN',1,False,2025,2025,{'SEA':1},2000]]};calls=[]
        def fetch(name,url):
            calls.append(url)
            if '/landing' in url:document=self.landing()
            elif '/skater/summary?' in url:document={'total':1,'data':[{'playerId':8483442,'seasonId':20262027,'gamesPlayed':1,'teamAbbrevs':'SEA','timeOnIcePerGame':698}]}
            else:document={'total':0,'data':[]}
            return document,{'url':url,'sha256':'0'*64}
        snapshot=refresh.refresh(bank,date(2026,11,14),fetch)
        self.assertEqual(len(calls),5);self.assertTrue(calls[-1].endswith('/player/8483442/landing'))
        self.assertEqual(snapshot['players'][0][8],{'SEA':1});self.assertEqual(snapshot['players'][0][4],1)
        self.assertTrue(any('/player/8483442/landing' in source['url'] for source in snapshot['sources']))

    def summary(self, teams='CGY', gp=6):
        return {'skater': {'total': 1, 'data': [{'playerId': 8483495,
            'seasonId': 20262027, 'gamesPlayed': gp, 'teamAbbrevs': teams}]}}

    def test_traded_season_counts_actual_games_for_each_club(self):
        games = [{'gameId': i, 'teamAbbrev': team} for i, team in enumerate(['NJD', 'NJD', 'CGY', 'CGY', 'CGY'])]
        rows = refresh.appearance_rows(self.summary('NJD,CGY', 5),
            lambda pid, season: {'playerId': pid, 'gameLog': games}, 2025, 2026)
        self.assertEqual(rows, [[8483495, 'CGY', 2026, 3], [8483495, 'NJD', 2026, 2]])

    def test_trade_logs_must_be_complete_unique_and_match_the_summary(self):
        for games in [[], [{'gameId': 1, 'teamAbbrev': 'NJD'}] * 5,
                      [{'gameId': i, 'teamAbbrev': 'NYR'} for i in range(5)]]:
            with self.assertRaises(ValueError):
                refresh.appearance_rows(self.summary('NJD,CGY', 5),
                    lambda pid, season: {'gameLog': games}, 2025, 2026)

    def test_roster_assignment_zero_games_wrong_seasons_and_partial_responses_do_not_qualify(self):
        summary = self.summary()
        variants = [self.summary(gp=0), deepcopy(summary), deepcopy(summary), deepcopy(summary)]
        variants[1]['skater']['data'][0]['seasonId'] = 20252026
        variants[2]['skater']['total'] = 2
        variants[3]['skater']['data'] *= 2
        variants[3]['skater']['total'] = 2
        for invalid in variants:
            with self.assertRaises(ValueError):
                refresh.appearance_rows(invalid, lambda *args: self.fail('No trade log expected'), 2025, 2026)
        self.assertEqual(refresh.appearance_rows({'skater': {'total': 0, 'data': []}}, None, 2025, 2026), [])
        self.assertEqual(refresh.appearance_rows(self.summary(gp=1), None, 2025, 2026), [[8483495, 'CGY', 2026, 1]])

    def test_emergency_goalie_and_skater_summaries_never_double_count_appearances(self):
        summaries = self.summary(gp=6)
        summaries['goalie'] = self.summary(gp=1)['skater']
        self.assertEqual(refresh.appearance_rows(summaries, None, 2025, 2026), [[8483495, 'CGY', 2026, 6]])

    def test_committed_refresh_extends_nemec_and_all_other_verified_connections_without_mutating_history(self):
        bank = json.loads((ROOT / 'static/community-games/data.json').read_text())
        snapshot = json.loads((ROOT / 'grid_current_cache.json').read_text())
        original = deepcopy(bank)
        attached = refresh.attach_updates(bank, snapshot)
        self.assertEqual(bank, original)
        nemec = next(p for p in attached['players'] if p[0] == 8483495)
        self.assertGreaterEqual(nemec[8]['NJD'], 155)
        self.assertGreaterEqual(nemec[8]['CGY'], 6)
        unplayed = next(team for p in bank['players'] for team in p[8] if team not in nemec[8])
        self.assertNotIn('CGY', next(p for p in bank['players'] if p[0] == 8483495)[8])
        for field in ('grid', 'benchboss', 'teammatetrail', 'links'):
            self.assertEqual(attached[field], original[field])
        corrupted = deepcopy(snapshot)
        next(p for p in corrupted['players'] if p[0] == 8483495)[8][unplayed] = 1
        with self.assertRaises(ValueError):
            refresh.attach_updates(bank, corrupted)

    def test_refresh_requests_only_regular_seasons_after_the_immutable_cutoff(self):
        bank = {'players': [], 'team_cutoff': 2025}
        urls = []
        def fetch(name, url):
            urls.append(url)
            return {'total': 0, 'data': []}, {'url': url, 'sha256': '0' * 64}
        snapshot = refresh.refresh(bank, date(2026, 10, 15), fetch)
        self.assertEqual(snapshot['players'], [])
        self.assertEqual(len(urls), 4)
        for url in urls:
            summary = '/summary?' in url
            params = parse_qs(urlsplit(url).query)
            first = '20262027' if summary else '19171918'
            self.assertEqual(params['cayenneExp'], [f'gameTypeId=2 and seasonId<=20262027 and seasonId>={first}'])
            self.assertEqual(params['isAggregate'], ['false' if summary else 'true'])
            self.assertEqual(params['limit'], ['100'])
            keys = ['seasonId', 'playerId'] if summary else ['playerId']
            self.assertEqual(json.loads(params['sort'][0]), [{'property': k, 'direction': 'ASC'} for k in keys])

    def test_nhl_outage_can_only_fall_back_to_an_existing_verified_grid(self):
        error = HTTPError('https://api.nhle.com/', 400, 'Bad Request', {}, None)
        with tempfile.TemporaryDirectory() as directory, patch.object(refresh, 'refresh', side_effect=error):
            path = Path(directory) / 'grid.json'
            args = ['refresh_grid.py', '--out', str(path)]
            with patch('sys.argv', args + ['--allow-cached']):
                with self.assertRaises(HTTPError):
                    refresh.main()
                previous = (ROOT / 'grid_current_cache.json').read_bytes()
                path.write_bytes(previous)
                with patch('builtins.print') as log:
                    refresh.main()
                self.assertIn('::warning::', log.call_args.args[0])
                self.assertEqual(path.read_bytes(), previous)
                path.write_text(json.dumps({**json.loads(previous), 'bank_sha256': 'wrong'}))
                with self.assertRaisesRegex(ValueError, 'immutable bank'):
                    refresh.main()
            path.write_bytes(previous)
            with patch('sys.argv', args), self.assertRaises(HTTPError):
                refresh.main()

    def test_short_nhl_reports_use_all_pages_and_reject_duplicate_rows(self):
        bank = {'team_cutoff': 2025, 'players': [[1, 'Existing Player', 'C', 'CAN', 1, False, 2025, 2025, {'SEA': 1}, 2000]]}
        summaries = [{'playerId': pid, 'seasonId': 20262027, 'gamesPlayed': 1, 'teamAbbrevs': 'SEA'} for pid in (1, 8483442)]
        bios = [{**refresh.landing_bio(8483442, self.landing()), 'playerId': pid, 'gamesPlayed': 2} for pid in (1, 8483442)]
        reports = {'/skater/summary': summaries, '/skater/bios': bios}
        duplicate = False

        def fetch(name, url):
            path = urlsplit(url).path.removeprefix('/stats/rest/en')
            rows = reports.get(path, [])
            params = parse_qs(urlsplit(url).query)
            start = int(params['start'][0])
            index = 0 if duplicate else start
            return {'total': len(rows), 'data': rows[index:index+1]}, {'url': url, 'sha256': '0' * 64}

        snapshot = refresh.refresh(bank, date(2026, 11, 20), fetch)
        self.assertEqual(snapshot['appearances'], [[1, 'SEA', 2026, 1], [8483442, 'SEA', 2026, 1]])
        self.assertEqual(len(snapshot['sources']), 6)
        self.assertTrue(any('start=1' in source['url'] for source in snapshot['sources']))
        duplicate = True
        with self.assertRaisesRegex(ValueError, 'Duplicate NHL skater/'):
            refresh.refresh(bank, date(2026, 11, 20), fetch)

    def test_empty_or_incomplete_refresh_cannot_erase_a_verified_team_connection(self):
        previous = {'appearances': [[8483495, 'CGY', 2026, 6]]}
        current = {'base_team_cutoff': 2025, 'appearances': []}
        with self.assertRaisesRegex(ValueError, 'preserving the last good snapshot'):
            refresh.preserve_verified_connections(previous, current)
        current['appearances'] = [[8483495, 'CGY', 2026, 7]]
        refresh.preserve_verified_connections(previous, current)
        current['base_team_cutoff'] = 2026
        current['appearances'] = []
        refresh.preserve_verified_connections(previous, current)


if __name__ == '__main__':
    unittest.main()

import asyncio
import unittest
from unittest.mock import patch

from app.config import API_KEYS
from app.core import pubg_client as module
from app.core.pubg_client import PubgApiClient, prefetch_players, BASE_URL
from app.utils import cache, limiter
from test_rate_limits import VirtualClock


def player(name, ban="Innocent"):
    return {"id": f"account.{name}", "attributes": {"name": name, "banType": ban, "clanId": "clan.test"},
            "relationships": {"matches": {"data": [{"id": "match.test"}]}}}


class FakeResponse:
    def __init__(self, status=200, data=None, headers=None):
        self.status, self.data, self.headers = status, data, headers or {}

    async def __aenter__(self):
        await asyncio.sleep(0)
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self.data


class FakeSession:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [])

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.responses:
            return self.responses.pop(0)
        if url.endswith("/players"):
            names = kwargs["params"]["filter[playerNames]"].split(",")
            return FakeResponse(data={"data": [player(name) for name in names if name != "Missing"]})
        if url.endswith("/seasons"):
            return FakeResponse(data={"data": [{"id": "season.test", "attributes": {"isCurrentSeason": True}}]})
        if url.endswith("/ranked"):
            return FakeResponse(data={"data": {"attributes": {"rankedGameModeStats": {
                "squad": {"currentTier": {"tier": "Gold", "subTier": "2"}, "currentRankPoint": 2200}}}}})
        if url.endswith("/survival_mastery"):
            return FakeResponse(data={"data": {"attributes": {"tier": 2, "level": 80}}})
        if "/clans/" in url:
            return FakeResponse(data={"data": {"attributes": {"clanTag": "TEST"}}})
        if "/matches/" in url:
            return FakeResponse(data={"data": {"attributes": {"createdAt": "2026-10-01T00:00:00Z",
                "duration": 1800, "gameMode": "squad"}}})
        raise AssertionError("Unexpected request: " + url)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        limiter._key_limiters.clear()
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.clock = VirtualClock()
        self.session = FakeSession()
        self.client = self.make_client("test-key")

    def make_client(self, key, session=None):
        limiter._key_limiters.setdefault(key, self.clock.limiter())
        return PubgApiClient(key, session or self.session)

    async def test_clients_created_for_same_key_share_limiter(self):
        other = self.make_client("test-key", FakeSession())
        self.assertIs(other.rate_limiter, self.client.rate_limiter)
        await asyncio.gather(self.client.get_player_base_info("Alpha"), other.get_player_base_info("Beta"))
        self.assertEqual(self.client.rate_limiter.requests, 2)
        self.assertGreaterEqual(self.clock.now, 6.1)

    async def test_concurrent_season_requests_are_coalesced_across_keys(self):
        other = self.make_client("other-test-key")
        results = await asyncio.gather(*(client.get_current_season_id()
            for client in [self.client, other] * 10))
        self.assertEqual(set(results), {"season.test"})
        self.assertEqual(len(self.session.calls), 1)

    async def test_latest_match_reuses_player_and_does_not_consume_key_budget(self):
        ok, data = await self.client.get_player_base_info("Alpha")
        self.assertTrue(ok)
        latest = await self.client.get_player_latest_match_info(data["id"], data)
        self.assertEqual(latest, "四人TPP 2026-10-01 08:30")
        self.assertEqual(len(self.session.calls), 2)
        self.assertEqual(self.client.rate_limiter.requests, 1)
        self.assertNotIn("Authorization", self.session.calls[-1][1]["headers"])
        self.assertNotIn("ssl", self.session.calls[-1][1])
        await self.client.get_player_latest_match_info(data["id"])
        self.assertEqual(len(self.session.calls), 2)

    async def test_dynamic_details_cached_and_shared_match_fetched_once(self):
        await asyncio.gather(*(self.client.get_player_survival_level("account.Alpha") for _ in range(8)))
        await asyncio.gather(*(self.client.get_player_ranked_info("account.Alpha") for _ in range(8)))
        await asyncio.gather(*(self.client.get_player_latest_match_info("account." + name, player(name))
                               for name in ("Alpha", "Beta", "Gamma")))
        self.assertEqual(len(self.session.calls), 4)  # survival, season, ranked, match

    async def test_match_details_reuse_cached_summary_and_keep_zero_kills(self):
        cache.match_cache.set('match.test',{'data':{'attributes':{'createdAt':'2026-10-21T00:00:00Z',
            'duration':1800,'gameMode':'squad','mapName':'Erangel_Main'}},'included':[
            {'type':'participant','attributes':{'stats':{'playerId':'account.Alpha','kills':0,'damageDealt':123.45,'winPlace':2}}}]})
        result=await self.client.get_player_latest_match_details('account.Alpha',player('Alpha'))
        self.assertEqual((result['kills'],result['damage'],result['place']),(0,123.5,2))
        self.assertEqual(result['summary'],'四人TPP 2026-10-21 08:30')
        self.assertEqual(self.session.calls,[])

    async def test_zero_survival_tier_and_level_are_valid_data(self):
        self.session.responses=[FakeResponse(data={'data':{'attributes':{'tier':0,'level':0}}})]
        self.assertEqual(await self.client.get_player_survival_level('account.Zero'),'0段 0级')

    async def test_prefetch_100_players_uses_10_requests_then_no_requests(self):
        names = [f"Player{i}" for i in range(100)]
        players, failures = await prefetch_players([self.client], names)
        self.assertEqual((len(players), failures), (100, {}))
        self.assertEqual(len(self.session.calls), 10)
        await prefetch_players([self.client], names)
        self.assertEqual(len(self.session.calls), 10)
        self.assertTrue(all(len(call[1]["params"]["filter[playerNames]"].split(",")) <= 10
                            for call in self.session.calls))

    async def test_overlapping_prefetches_do_not_repeat_player_fetches(self):
        await asyncio.gather(prefetch_players([self.client], ["Alpha", "Beta"]),
                             prefetch_players([self.client], ["Beta", "Gamma"]),
                             self.client.get_player_base_info("Alpha"))
        requested = [name for _, kwargs in self.session.calls
                     for name in kwargs["params"]["filter[playerNames]"].split(",")]
        self.assertEqual(sorted(requested), ["Alpha", "Beta", "Gamma"])

    async def test_prefetch_missing_player_is_returned_without_retry(self):
        players, failures = await prefetch_players([self.client], ["Alpha", "Missing"])
        self.assertEqual(set(players), {"Alpha"})
        self.assertEqual(failures, {"Missing": "账号不存在"})
        self.assertEqual(len(self.session.calls), 1)

    async def test_ban_majority_shortcuts_only_when_result_is_decided(self):
        with patch.object(module, "BAN_CHECK_TIMES", 3):
            result = await self.client.get_batch_ban_status(["Alpha", "Beta"])
        self.assertEqual(result, {"Alpha": "✅ 正常", "Beta": "✅ 正常"})
        self.assertEqual(len(self.session.calls), 2)
        # 新一轮检测必须发新请求，不能把缓存当作独立投票。
        with patch.object(module, "BAN_CHECK_TIMES", 3):
            await self.client.get_batch_ban_status(["Alpha", "Beta"])
        self.assertEqual(len(self.session.calls), 4)

    async def test_conflicting_ban_votes_require_third_request(self):
        self.session.responses = [FakeResponse(data={"data": [player("Alpha", ban)]})
            for ban in ("Innocent", "TemporaryBan", "TemporaryBan")]
        with patch.object(module, "BAN_CHECK_TIMES", 3):
            result = await self.client.get_batch_ban_status(["Alpha"])
        self.assertEqual(result["Alpha"], "⚠️ 临时封禁")
        self.assertEqual(len(self.session.calls), 3)

    async def test_429_cools_same_key_across_sessions_before_retry(self):
        self.session.responses = [FakeResponse(429, headers={"Retry-After": "40"}),
                                 FakeResponse(data={"data": []})]

        async def backoff(_):
            pass

        with patch.object(module.asyncio, "sleep", backoff):
            ok, _ = await self.client._safe_request(f"{BASE_URL}/players")
        self.assertTrue(ok)
        self.assertEqual(self.client.rate_limiter.rate_limited, 1)
        self.assertGreaterEqual(self.clock.now, 40.1)

    async def test_upstream_errors_do_not_become_account_not_found_or_enter_cache(self):
        self.session.responses = [FakeResponse(503), FakeResponse(503)]

        async def backoff(_):
            pass

        with patch.object(module.asyncio, "sleep", backoff):
            ok, error = await self.client.get_player_base_info("Alpha")
        self.assertFalse(ok)
        self.assertEqual(error, "PUBG API HTTP 503")
        self.assertIsNone(cache.player_base_cache.get("Alpha"))

    async def test_auth_failure_disables_key_for_later_callers(self):
        self.session.responses = [FakeResponse(401)]
        self.assertFalse((await self.client._safe_request(f"{BASE_URL}/players"))[0])
        other = self.make_client("test-key", FakeSession())
        self.assertFalse((await other._safe_request(f"{BASE_URL}/seasons"))[0])
        self.assertEqual(len(other.session.calls), 0)

    async def test_duplicate_and_empty_key_pools(self):
        original = list(API_KEYS)
        try:
            API_KEYS[:] = ["test-key", "test-key"]
            self.assertEqual(len(await module.create_client_pool(self.session)), 1)
            API_KEYS.clear()
            with self.assertRaises(ValueError):
                await module.create_client_pool(self.session)
        finally:
            API_KEYS[:] = original

    async def test_pool_rotates_start_and_excludes_known_invalid_keys(self):
        original = list(API_KEYS)
        try:
            API_KEYS[:] = ["test-key", "other-test-key"]
            first = await module.create_client_pool(self.session)
            second = await module.create_client_pool(self.session)
            self.assertNotEqual(first[0].api_key, second[0].api_key)
            self.client.rate_limiter.observe(401, {})
            remaining = await module.create_client_pool(self.session)
            self.assertEqual([client.api_key for client in remaining], ["other-test-key"])
        finally:
            API_KEYS[:] = original


if __name__ == "__main__":
    unittest.main()

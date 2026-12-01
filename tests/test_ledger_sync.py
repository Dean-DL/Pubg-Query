import asyncio
import secrets
import tempfile
import unittest
from pathlib import Path
from contextlib import asynccontextmanager
from unittest.mock import patch, AsyncMock

import httpx
from app import config
from app.api import ledger
from app.main import app
from app.ledger.store import LedgerStore
from app.ledger import sync
from app.core import pubg_client

from app.utils import cache, limiter
from test_pubg_client import FakeSession, player
from test_rate_limits import VirtualClock


class LedgerSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        folder=Path(self.temp.name)
        self.now=1792555200
        self.store=LedgerStore(folder/'ledger.sqlite3',folder/'ledger.key',lambda:self.now)
        self.password=secrets.token_urlsafe(24)
        self.store.initialize('root_'+secrets.token_hex(5),self.password)
        self.a,_=self.store.register('user_a_'+secrets.token_hex(5),self.password)
        self.b,_=self.store.register('user_b_'+secrets.token_hex(5),self.password)
        self.service=sync.LedgerSyncService(self.store)
        self.session=FakeSession()
        self.clock=VirtualClock()
        self.key='fake-'+secrets.token_hex(8)
        self.old_keys=list(config.API_KEYS)
        config.API_KEYS[:]=[self.key]
        limiter._key_limiters[self.key]=self.clock.limiter()
        for value in vars(cache).values():
            if isinstance(value,cache.SimpleCache):
                value.clear()

        @asynccontextmanager
        async def fake_http():
            yield self.session
        self.patches=[patch.object(sync,'TASK_RUNNING_LOCK',asyncio.Lock()),patch.object(sync,'http_session',fake_http),patch.object(ledger,'_store',self.store),
                      patch.object(ledger,'_sync_service',self.service),patch.object(pubg_client,'BAN_CHECK_TIMES',3)]
        for context in self.patches:
            context.start()
        self.api=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://test')
        _,token=self.store.login(self.a['username'],self.password)
        self.api.cookies.set(ledger.COOKIE,token)

    async def asyncTearDown(self):
        await self.service.stop()
        await self.api.aclose()
        for context in reversed(self.patches):
            context.stop()
        config.API_KEYS[:]=self.old_keys
        limiter._key_limiters.pop(self.key,None)
        self.temp.cleanup()

    def add(self,user=None,game_id='Alpha',login=None,**extra):
        return self.store.create_record(user or self.a,{'game_id':game_id,'login_account':login or secrets.token_hex(12),**extra})

    @staticmethod
    def job():
        return {'state':'queued','total':0,'completed':0,'failed':0,'skipped':0}

    async def test_official_sync_reuses_clients_and_never_changes_manual_ban(self):
        row=self.add(source_status='3天号',ban_start='2026-10-21 12:00',ban_days=3)
        original=self.store.get_record(self.a,row['id'])
        job=self.job()
        await self.service.execute(self.store.sync_targets(self.a),job)
        result=self.store.get_record(self.a,row['id'])
        self.assertEqual(result['official']['status'],'normal')
        self.assertEqual(result['official']['rank_tier'],'黄金 2')
        self.assertEqual(result['official']['survival_level'],'2段 80级')
        self.assertIn('四人TPP',result['official']['latest_match'])
        self.assertEqual((result['current_status'],result['ban_until'],result['version']),
                         (original['current_status'],original['ban_until'],original['version']))
        self.assertEqual(job['completed'],1)
        self.assertTrue(all(url.startswith('https://api.pubg.com/') for url,_ in self.session.calls))
        for url,kwargs in self.session.calls:
            if '/matches/' in url:
                self.assertNotIn('Authorization',kwargs['headers'])
            else:
                self.assertEqual(kwargs['headers']['Authorization'],'Bearer '+self.key)
        self.assertEqual(limiter._key_limiters[self.key].requests,len(self.session.calls)-1)

    async def test_scheduled_sync_deduplicates_game_ids_across_private_owners(self):
        rows=[self.add(),self.add(),self.add(self.b)]
        await self.service.execute(self.store.sync_targets(),self.job())
        players=[kwargs['params']['filter[playerNames]'] for url,kwargs in self.session.calls if url.endswith('/players')]
        self.assertEqual(players,['Alpha','Alpha'])
        self.assertTrue(all(self.store.get_record(owner,row['id'])['official']['status']=='normal' for owner,row in zip([self.a,self.a,self.b],rows)))
        self.assertEqual(self.store.list_records(self.b)['total'],1)

    async def test_sync_endpoint_ownership_and_progress_are_private(self):
        own=self.add()
        other=self.add(self.b,game_id='Beta')
        self.assertEqual((await self.api.post('/api/ledger/sync',json={'record_id':other['id']})).status_code,404)
        response=await self.api.post('/api/ledger/sync',json={'record_id':own['id']})
        self.assertEqual(response.status_code,202)
        task=self.service.tasks[self.a['id']]
        await task
        state=(await self.api.get('/api/ledger/sync-status')).json()['data']
        self.assertEqual(state['job']['completed'],1)
        self.assertNotIn('Beta',str(state))
        self.assertIsNone(self.store.get_record(self.b,other['id'])['official'])
        self.api.cookies.clear()
        self.assertEqual((await self.api.post('/api/ledger/sync',json={})).status_code,401)

    async def test_repeated_syncs_reuse_recent_results_without_more_api_calls(self):
        self.add()
        await self.service.execute(self.store.sync_targets(),self.job())
        count=len(self.session.calls)
        job=self.job()
        await self.service.execute(self.store.sync_targets(),job)
        self.assertEqual(len(self.session.calls),count)
        self.assertEqual((job['completed'],job['skipped']),(1,1))

    async def test_partial_level_failure_does_not_hide_verified_ban_status(self):
        row=self.add()
        with patch.object(pubg_client.PubgApiClient,'get_player_survival_level',AsyncMock(return_value='未获取')):
            await self.service.execute(self.store.sync_targets(),self.job())
        official=self.store.get_record(self.a,row['id'])['official']
        self.assertTrue(official['ban_ok'])
        self.assertTrue(official['error'])
        self.assertEqual(self.store.list_records(self.a)['official_counts']['normal'],1)

    async def test_failures_keep_last_success_and_count_as_abnormal(self):
        row=self.add()
        await self.service.execute(self.store.sync_targets(),self.job())
        previous=self.store.get_record(self.a,row['id'])['official']
        self.now+=121
        with patch.object(pubg_client.PubgApiClient,'get_batch_ban_status',AsyncMock(return_value={'Alpha':'❓ 检测失败'})):
            await self.service.execute(self.store.sync_targets(),self.job())
        result=self.store.get_record(self.a,row['id'])['official']
        self.assertEqual((result['status'],result['updated']),(previous['status'],previous['updated']))
        self.assertTrue(result['error'])
        counts=self.store.list_records(self.a)['official_counts']
        self.assertEqual(counts.get('normal',0),0)
        self.assertEqual(counts['unknown'],1)
        self.assertEqual(self.store.list_records(self.a,official_status='unknown')['total'],1)
        self.assertEqual(len(self.store.export_rows(self.a,official_status='normal')),0)

    async def test_deleted_missing_ids_and_invalid_ids_are_not_queried(self):
        self.add(game_id='')
        gone=self.add(game_id='Deleted')
        self.store.trash_record(self.a,gone['id'],gone['version'])
        invalid=self.add(game_id='invalid,query')
        job=self.job()
        await self.service.execute(self.store.sync_targets(),job)
        self.assertEqual(self.session.calls,[])
        self.assertEqual(job['failed'],1)
        self.assertTrue(self.store.get_record(self.a,invalid['id'])['official']['error'])

    async def test_editing_id_discards_old_snapshot_and_inflight_results(self):
        row=self.add()
        self.store.save_official(row['id'],'Alpha',{'status':'normal'})
        targets=self.store.sync_targets()
        self.store.update_record(self.a,row['id'],{'game_id':'Beta','version':row['version']})
        self.assertIsNone(self.store.get_record(self.a,row['id'])['official'])
        self.assertFalse(self.store.save_official(row['id'],'Alpha',{'status':'permanent'}))
        job=self.job()
        await self.service.execute(targets,job)
        self.assertEqual(self.session.calls,[])
        self.assertEqual(job['skipped'],1)

    async def test_sync_waits_for_shared_batch_lock_and_can_cancel_own_queue(self):
        self.add()
        async with sync.TASK_RUNNING_LOCK:
            await self.service.trigger(self.a)
            self.assertEqual(self.service.status(self.a)['job']['state'],'queued')
            with self.assertRaises(Exception) as conflict:
                await self.service.trigger(self.a)
            self.assertEqual(conflict.exception.status_code,409)
            # Let the task enter its try/finally before testing cancellation.
            await asyncio.sleep(0)
            await self.service.cancel(self.a)
            self.assertEqual(self.service.status(self.a)['job']['state'],'cancelled')
            self.assertTrue(sync.TASK_RUNNING_LOCK.locked())
            self.assertEqual(self.session.calls,[])

    async def test_auto_round_waits_two_hours_and_snapshots_all_users(self):
        self.add()
        self.add(self.b,game_id='Beta')
        waiting=asyncio.Event()
        async def wait_interval(seconds):
            self.assertEqual(seconds,7200)
            waiting.set()
            await asyncio.Event().wait()
        with patch.object(self.service,'execute',AsyncMock()) as execute,patch.object(sync.asyncio,'sleep',wait_interval),patch.dict(config.GLOBAL_CONFIG,{'ledger':{'enable_auto_sync':True}}):
            self.service.start()
            await waiting.wait()
            self.assertEqual(len(execute.call_args.args[0]),2)
            self.assertEqual(execute.call_args.args[2],7200)
            self.assertIsNotNone(self.service.next_run)
            await self.service.stop()

    async def test_schema_upgrade_preserves_existing_account_data_and_roster(self):
        value=secrets.token_urlsafe(20)
        row=self.add(notes=value)
        with self.store.connection() as conn:
            conn.execute('DROP TABLE ledger_official')
            conn.execute('DROP INDEX ledger_owner_management_status')
            conn.execute('ALTER TABLE ledger_accounts DROP COLUMN management_status')
            old_payload = conn.execute('SELECT payload FROM ledger_accounts WHERE id=?', (row['id'],)).fetchone()[0]
            fields = self.store.decrypt(old_payload)
            fields.pop('asset_notes')
            conn.execute('UPDATE ledger_accounts SET payload=? WHERE id=?', (self.store.encrypt(fields), row['id']))
            conn.execute('PRAGMA user_version=1')
        self.store.initialize()
        self.assertEqual(self.store.get_record(self.a,row['id'])['notes'],value)
        self.assertEqual(self.store.get_record(self.a,row['id'])['asset_notes'],'')
        self.assertEqual(self.store.get_record(self.a,row['id'])['management_status'],'')
        with self.store.connection() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],3)

    async def test_simultaneous_submissions_create_only_one_owner_job(self):
        self.add()
        async with sync.TASK_RUNNING_LOCK:
            responses=await asyncio.gather(self.service.trigger(self.a),self.service.trigger(self.a),return_exceptions=True)
            self.assertEqual(sum(isinstance(response,dict) for response in responses),1)
            self.assertEqual([response.status_code for response in responses if isinstance(response,Exception)],[409])
            await self.service.cancel(self.a)



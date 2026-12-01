"""Private-ledger sync reuses PUBG clients, quotas, HTTP pool and batch task lock."""
import asyncio
import time
from contextlib import suppress

from fastapi import HTTPException
from app.config import API_KEYS, GLOBAL_CONFIG
from app.paths import DESKTOP
from app.core.http import http_session
from app.core.locks import TASK_RUNNING_LOCK
from app.core.pubg_client import create_client_pool, BATCH_SIZE
from app.utils.cache import player_base_cache
from app.utils.logger import logger

GOOD_BANS={'✅ 正常':'normal','⚠️ 临时封禁':'temp','❌ 永久封禁':'permanent'}
BAD_VALUES={'未获取','解析失败','查询失败','获取时间失败','无数据'}


class LedgerSyncService:
    def __init__(self, store):
        self.store=store
        self.tasks={}
        self.jobs={}
        self.dirty={}
        self.auto_task=None
        self.auto_running=False
        self.started=False
        self.next_run=None
        self.control=asyncio.Lock()

    @property
    def interval(self):
        return max(2.0,float(GLOBAL_CONFIG.get('ledger',{}).get('sync_interval_hours',2)))*3600

    def status(self,user):
        return {'job':dict(self.jobs.get(user['id'],{})), 'auto_running':self.auto_running,
                'next_run':self.next_run, 'interval_hours':self.interval/3600,
                'api_ready':not DESKTOP or bool(API_KEYS),
                'auto_enabled':bool(GLOBAL_CONFIG.get('ledger',{}).get('enable_auto_sync',True))}

    async def trigger(self,user,record_id=None,category=""):
        async with self.control:
            return await self._trigger(user,record_id,category)

    async def _trigger(self,user,record_id=None,category=""):
        if DESKTOP and not API_KEYS:
            raise HTTPException(503,'请在桌面启动窗口设置 PUBG API Key 后重新打开程序')
        owner=user['id']
        if owner in self.tasks and not self.tasks[owner].done():
            raise HTTPException(409,'本人已有同步任务，请查看同步进度')
        if sum(not task.done() for task in self.tasks.values()) >= 20:
            raise HTTPException(429,'同步队列繁忙，请稍后重试')
        targets=await asyncio.to_thread(self.store.sync_targets,user,record_id,category)
        if not targets:
            raise HTTPException(400,'请先保存包含游戏ID的账号；回收站账号不参与同步')
        job={'state':'queued','total':len(targets),'completed':0,'failed':0,'skipped':0,'message':'等待共享检测队列'}
        self.jobs[owner]=job
        self.tasks[owner]=asyncio.create_task(self._manual(user,targets,job))
        return dict(job)

    async def notify(self,user,record_id=None):
        if not self.started:
            return
        try:
            await self.trigger(user,record_id)
        except HTTPException as exc:
            if exc.status_code==409:
                self.dirty[user['id']]=dict(user)
        except Exception:
            logger.error('账号已保存，但自动加入台账同步队列失败；请手动同步')

    async def _manual(self,user,targets,job):
        try:
            await self.execute(targets,job)
        except asyncio.CancelledError:
            job.update(state='cancelled',message='同步已取消，保留已完成结果')
            raise
        except Exception:
            job.update(state='failed',message='同步未完成，请检查数据库与运行环境')
            logger.error('台账同步任务异常；未记录账号数据')
        finally:
            self.tasks.pop(user['id'],None)
            changed=self.dirty.pop(user['id'],None)
            if changed and self.started:
                await self.notify(changed)

    async def cancel(self,user):
        task=self.tasks.get(user['id'])
        if not task or task.done():
            raise HTTPException(409,'没有可取消的本人同步任务')
        self.dirty.pop(user['id'],None)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        self.tasks.pop(user['id'],None)
        self.jobs[user['id']].update(state='cancelled',message='同步已取消，保留已完成结果')

    async def execute(self,targets,job,fresh_for=120):
        async with TASK_RUNNING_LOCK:
            job.update(state='running',message='正在官网同步')
            # Refresh timestamps after waiting for another task, coalescing queued repeats.
            live={row['id']:row for row in await asyncio.to_thread(self.store.sync_targets)}
            grouped={}
            for target in targets:
                current=live.get(target['id'])
                if not current or current['game_id']!=target['game_id']:
                    job['completed']+=1
                    job['skipped']+=1
                    continue
                attempted=current.get('attempted')
                if attempted and self.store.clock()-attempted<fresh_for:
                    job['completed']+=1
                    job['skipped']+=1
                    continue
                name=target['game_id']
                if len(name)>64 or any(char.isspace() or char in ',#/\\' for char in name):
                    await asyncio.to_thread(self.store.save_official,target['id'],name,{},'游戏ID格式不适合官方查询，请使用真实游戏昵称')
                    job['completed']+=1
                    job['failed']+=1
                    continue
                grouped.setdefault(name,[]).append(target)
            try:
                if grouped:
                    async with http_session() as session:
                        clients=await create_client_pool(session)
                        names=list(grouped)
                        for offset in range(0,len(names),BATCH_SIZE):
                            batch=names[offset:offset+BATCH_SIZE]
                            client=clients[(offset//BATCH_SIZE)%len(clients)]
                            bans=await client.get_batch_ban_status(batch)
                            players={name:player_base_cache.get(name) for name in batch}
                            for index,name in enumerate(batch):
                                data,error={},''
                                state=GOOD_BANS.get(bans.get(name))
                                player=players.get(name)
                                if state and player:
                                    data['status']=state
                                    aid=player['id']
                                    detail_clients=[clients[(index+n)%len(clients)] for n in range(3)]
                                    detail=await asyncio.gather(detail_clients[0].get_player_ranked_info(aid),
                                        detail_clients[1].get_player_survival_level(aid),
                                        detail_clients[2].get_player_latest_match_details(aid,player),return_exceptions=True)
                                    rank,level,match=detail
                                    if not isinstance(rank,BaseException) and rank[0] not in BAD_VALUES:
                                        data.update(rank_tier=rank[0],rank_point=rank[1])
                                    if not isinstance(level,BaseException) and level not in BAD_VALUES:
                                        data['survival_level']=level
                                    if isinstance(match,dict) and match.get('summary') not in BAD_VALUES:
                                        data.update(latest_match=match.get('summary',''),match_details=match)
                                    if any(key not in data for key in ('rank_tier','survival_level','latest_match')):
                                        error='部分信息未获取，保留上次有效数据，稍后可重试'
                                else:
                                    error='官方查询失败或账号不存在，保留上次有效数据'
                                for target in grouped[name]:
                                    await asyncio.to_thread(self.store.save_official,target['id'],name,data,error)
                                    job['completed']+=1
                                    job['failed']+=bool(error)
                job.update(state='completed',message='同步完成' if not job['failed'] else '同步完成，部分账号需重试')
            except asyncio.CancelledError:
                raise
            except Exception:
                job.update(state='failed',message='同步未完成，请检查API Key配置与网络；已完成结果保留')
                logger.error('台账官网同步失败，请检查API配置与网络；未记录账号、凭据或请求内容')

    async def _automatic(self):
        while True:
            self.auto_running=True
            self.next_run=None
            try:
                targets=await asyncio.to_thread(self.store.sync_targets)
                await self.execute(targets,{'state':'queued','total':len(targets),'completed':0,'failed':0,'skipped':0},self.interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.error('台账自动同步异常，等待下一轮；未记录账号数据')
            finally:
                self.auto_running=False
            self.next_run=time.time()+self.interval
            await asyncio.sleep(self.interval)

    def start(self):
        if DESKTOP and not API_KEYS:
            return
        if self.started:
            return
        self.started=True
        if GLOBAL_CONFIG.get('ledger',{}).get('enable_auto_sync',True):
            self.auto_task=asyncio.create_task(self._automatic())

    async def stop(self):
        self.started=False
        self.dirty.clear()
        tasks=[*self.tasks.values(),*([self.auto_task] if self.auto_task else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.tasks.clear()
        self.auto_task=None

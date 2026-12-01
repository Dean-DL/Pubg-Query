import test from 'node:test';
import assert from 'node:assert/strict';
import {accountRows, statusCounts, filterAccounts, statusType} from '../static/guild-data.mjs';

const cached = [{account_list:[
  {account_name:'Alpha',status:'✅ 正常'},
  {account_name:'Bravo',status:'⚠️ 临时封禁'},
  {account_name:'Charlie',status:'❌ 永久封禁'},
  {account_name:'ErrorOne',status:'账号不存在'},
  {account_name:'Removed',status:'❌ 永久封禁'},
]}];

test('counts partition the unique current roster and exclude deleted cached names',()=>{
  const rows=accountRows(['Alpha','Bravo','Charlie','Pending','ErrorOne','Alpha'],cached);
  assert.deepEqual(statusCounts(rows),{all:5,normal:1,temp:1,perm:1,unknown:2});
  assert.equal(rows.some(row=>row.account_name==='Removed'),false);
});
test('every status filter matches its displayed number',()=>{
  const rows=accountRows(['Alpha','Bravo','Charlie','Pending','ErrorOne'],cached);
  const counts=statusCounts(rows);
  for(const type of ['all','normal','temp','perm','unknown'])assert.equal(filterAccounts(rows,type).length,counts[type]);
  assert.deepEqual(filterAccounts(rows,'unknown').map(row=>row.account_name),['Pending','ErrorOne']);
});
test('search narrows the selected category without changing summary counts',()=>{
  const rows=accountRows(['Alpha','Bravo','Charlie','Pending','ErrorOne'],cached);
  assert.deepEqual(filterAccounts(rows,'temp','  bRaV  ').map(row=>row.account_name),['Bravo']);
  assert.equal(filterAccounts(rows,'normal','Bravo').length,0);
  assert.equal(statusCounts(rows).all,5);
});
test('empty roster has no phantom pending accounts',()=>{
  assert.deepEqual(statusCounts(accountRows([],cached)),{all:0,normal:0,temp:0,perm:0,unknown:0});
});
test('new and renamed accounts do not inherit another account status',()=>{
  const rows=accountRows(['NewAlpha','Bravo','NewOne'],cached);
  assert.deepEqual(statusCounts(rows),{all:3,normal:0,temp:1,perm:0,unknown:2});
});
test('building rows leaves cached results intact',()=>{
  const before=JSON.stringify(cached);
  const rows=accountRows(['Alpha'],cached);rows[0].status='changed';
  assert.equal(JSON.stringify(cached),before);
});
test('raw PUBG ban states are recognized and failures stay unknown',()=>{
  assert.equal(statusType('Innocent'),'normal');
  assert.equal(statusType('TemporaryBan'),'temp');
  assert.equal(statusType('PermanentBan'),'perm');
  for(const value of [null,'状态未知','账号不存在','请求失败','未获取'])assert.equal(statusType(value),'unknown');
});

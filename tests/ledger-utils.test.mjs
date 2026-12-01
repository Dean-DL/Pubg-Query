import test from 'node:test';
import assert from 'node:assert/strict';
import {escapeHTML,countdown,chinaInput,releasePreview} from '../static/ledger-utils.mjs';
import {officialBadge,officialDetails} from '../static/ledger-view.mjs';

test('countdown handles rounding, days and exact expiry',()=>{
  assert.equal(countdown(100.1,100),'00:00:01');
  assert.equal(countdown(86400+3661,0),'1天 01:01:01');
  assert.equal(countdown(100,100),'已到期，等待更新');
  assert.equal(countdown(0,100),'已到期，等待更新');
});
test('China time is independent of browser timezone and crosses year correctly',()=>{
  const stamp=Date.parse('2026-12-31T20:00:00Z')/1000;
  assert.equal(chinaInput(stamp),'2027-01-01T04:00');
  assert.equal(releasePreview('2026-12-31T23:00',1),'预计解封：2027-01-01 23:00（北京时间）');
  assert.equal(releasePreview('2026-10-21T12:00',0.5),'预计解封：2026-10-22 00:00（北京时间）');
  assert.equal(releasePreview('',36500),'永久封禁');
  assert.equal(releasePreview('',3),'请选择开始时间和天数');
});
test('account text is HTML escaped before rendering',()=>{
  assert.equal(escapeHTML('<img src=x onerror="x">&\''),'&lt;img src=x onerror=&quot;x&quot;&gt;&amp;&#39;');
  assert.equal(escapeHTML(undefined),'');
});

test('official and manual status cannot be confused by an old successful snapshot',()=>{
  assert.match(officialBadge(null),/未同步/);
  const markup=officialBadge({status:'normal',error:'网络失败'});
  assert.match(markup,/上次：正常/);
  assert.match(markup,/同步异常/);
  assert.match(officialBadge({status:'permanent'}),/永久封禁/);
});
test('official match details escape remote fields and preserve zero kills',()=>{
  const markup=officialDetails({status:'normal',rank_tier:'<img onerror=x>',match_details:{map:'<svg>',kills:0,place:1,damage:1.5}});
  assert.doesNotMatch(markup,/<img|<svg/);
  assert.match(markup,/淘汰<strong>0<\/strong>/);
});

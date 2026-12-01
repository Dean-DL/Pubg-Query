import {escapeHTML as esc} from './ledger-utils.mjs?v=2.6.0';
export const officialLabels={normal:'正常',temp:'临时封禁',permanent:'永久封禁',unknown:'同步异常',unsynced:'未同步'};
export function stamp(value){return value?new Date(value*1000+8*3600000).toISOString().slice(0,16).replace('T',' ')+' 北京时间':'尚未同步';}
export function officialBadge(value){
  if(!value)return '<span class="badge neutral">未同步</span>';
  const label=officialLabels[value.status]||'状态未知',type={normal:'success',temp:'warning',permanent:'danger'}[value.status]||'neutral';
  return `<span class="badge ${type}">${esc(value.error&&!value.ban_ok&&value.status?'上次：'+label:label)}</span>${value.error?`<span class="ledger-sync-error" title="${esc(value.error)}">${value.ban_ok?'部分信息待同步':'同步异常'} · 查看详情</span>`:''}`;
}
export function officialDetails(value){
  if(!value)return '<p class="ledger-modal-note">尚未同步官方信息。保存游戏ID后可点击“官网同步”。</p>';
  const match=value.match_details||{};
  return `${value.error?`<p class="ledger-sync-warning" role="status">${esc(value.error)}</p>`:''}<div class="ledger-official-grid"><div><span>官方封禁</span>${officialBadge(value)}</div><div><span>官方段位</span><strong>${esc(value.rank_tier||'未获取')}</strong><small>${esc(value.rank_point||'0')} RP</small></div><div><span>官方等级</span><strong>${esc(value.survival_level||'未获取')}</strong></div></div><div class="ledger-match-detail"><h3>最近比赛</h3><p>${esc(value.latest_match||'未获取')}</p><div class="ledger-match-metrics">${[['地图',match.map],['排名',match.place],['淘汰',match.kills],['伤害',match.damage]].filter(([,v])=>v!==undefined&&v!=='').map(([k,v])=>`<span>${k}<strong>${esc(v)}</strong></span>`).join('')}</div></div><p class="ledger-sync-at">官方数据：${esc(stamp(value.updated))} · 最近尝试：${esc(stamp(value.attempted))}</p>`;
}

'use strict';
import { decodeTxtFile } from './import-utils.mjs?v=2.6.0';
import { STATUS_FILTERS, statusType, accountRows, statusCounts, filterAccounts } from './guild-data.mjs?v=2.6.0';

const paths = {
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M16 3a4 4 0 0 1 0 8 M22 21v-2a4 4 0 0 0-3-3.87 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
  search:'M21 21l-4.35-4.35 M19 10.5a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0',
  activity:'M3 12h4l3-8 4 16 3-8h4',
  bell:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9 M10 21h4',
  shield:'M12 22s9-4 9-11V5l-9-3-9 3v6c0 7 9 11 9 11 M8 12l3 3 5-6',
  key:'M21 3l-9 9 M15 9l3 3 M18 6l3 3 M12 16a5 5 0 1 1-10 0 5 5 0 0 1 10 0',
  plus:'M12 5v14 M5 12h14', refresh:'M20 7v5h-5 M4 17v-5h5 M6.1 7a7 7 0 0 1 11.55-2.6L20 7 M4 17l2.35 2.6A7 7 0 0 0 17.9 17',
  edit:'M12 20H4V12 M16 3l5 5-11 11H5v-5z M13 6l5 5',
  trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
  copy:'M9 9h12v12H9z M5 15H3V3h12v2',
  download:'M12 3v12 M7 10l5 5 5-5 M3 16v5h18v-5',
  upload:'M12 16V4 M7 9l5-5 5 5 M3 16v5h18v-5',
  arrow:'M5 12h14 M13 6l6 6-6 6', close:'M6 6l12 12 M18 6L6 18',
  check:'M5 12l4 4L19 6', clock:'M12 8v5l3 2 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  trophy:'M8 3h8v6a4 4 0 0 1-8 0z M8 5H3v3a4 4 0 0 0 5 4 M16 5h5v3a4 4 0 0 1-5 4 M12 13v6 M7 21h10',
  file:'M14 2H4v20h16V8z M14 2v6h6 M8 13h8 M8 17h5',
  logout:'M9 3H3v18h6 M14 8l5 4-5 4 M8 12h13',
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name] || paths.grid}"/></svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
let GROUPS = [];
const PAGES = [{key:'dashboard',name:'分组总览',icon:'grid'},{key:'accounts',name:'账号管理',icon:'users'},{key:'logs',name:'日志与更新',icon:'activity'}];
const S = {page:'dashboard',group:'7xi',tab:'ban',filter:'all',search:'',managerSearch:'',groupSearch:'',pageIndex:1,pageSize:50,accounts:{},bans:{},ranks:{},overview:null,overviewError:'',errors:{},loading:new Set(),selected:new Set(),stats:{},tasks:{},progress:{},changes:[],authenticated:false,desktop:false,logTab:'changes',logLines:[],logFile:'',logLevel:'all',logAuto:false,logBusy:false,jobSeen:'',polling:false};
let pendingAction = null;
let pollTimer;
let modalReturnFocus;
let importDraft = null;
const groupName = (key=S.group) => GROUPS.find(group => group.key === (key==='hwx'?'7xi':key))?.name || key;
const currentNames = () => S.accounts[S.group] || [];
const displayTime = value => value ? String(value).replace('T',' ').slice(0,19) : '尚未更新';
const button = (text,action,options={}) => `<button class="button ${options.primary?'primary':''} ${options.small?'small':''} ${options.danger?'danger':''}" data-action="${action}" ${options.disabled?'disabled':''} ${options.attrs||''}>${options.icon?icon(options.icon):''}${esc(text)}</button>`;
const ROW_ACTION_LABELS = {copy:'复制',edit:'编辑',delete:'删除'};
const actionIcon = (name,action,label,attrs='') => `<button class="icon-button ${action==='delete'?'delete':''}" data-action="${action}" aria-label="${esc(label)}" title="${esc(label)}" ${attrs}>${icon(name)}${ROW_ACTION_LABELS[action]?`<span class="row-action-label">${ROW_ACTION_LABELS[action]}</span>`:''}</button>`;

async function api(url, options={}) {
  const response = await fetch(url,{credentials:'same-origin',...options,headers:{'Content-Type':'application/json',...options.headers}});
  let result;
  try { result = await response.json(); } catch { throw new Error('服务器响应异常，请稍后重试'); }
  if (!response.ok || result.code !== 200) {
    const detail = result.detail;
    const message = Array.isArray(detail) ? detail.map(item => item.msg).join('；') : detail;
    const error = new Error(message || result.msg || '请求失败，请稍后重试');
    error.status = response.status;
    if (response.status === 401) { S.authenticated=false; renderNavigation(); }
    throw error;
  }
  return result;
}
const post = (url,body={},method='POST') => api(url,{method,body:JSON.stringify(body)});
function toast(message,error=false) {
  const node=document.createElement('div'); node.className=`toast ${error?'error':''}`;
  node.innerHTML=icon(error?'activity':'check')+`<span>${esc(message)}</span>`;
  document.querySelector('#toasts').append(node); setTimeout(()=>node.remove(),5000);
}
async function safely(work) { try { await work(); } catch(error) { toast(error.message || '操作失败',true); } }
function statusBadge(status='待检测') {
  const type=statusType(status),classes={normal:'success',temp:'warning',perm:'danger',unknown:'neutral'};
  return `<span class="badge ${classes[type]}">${esc(({normal:'正常',temp:'临时封禁',perm:'永久封禁'})[type]||String(status||'待检测').replace(/[✅⚠️❌❓]/gu,'').trim())}</span>`;
}
function playerCell(name) { return `<span class="player-name">${esc(name)}</span>`; }
function empty(title,description,action='') { return `<div class="empty-state">${icon('shield')}<h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`; }
function heading(title,actions='') { return `<div class="page-heading"><h1>${esc(title)}</h1><div class="actions">${actions}</div></div>`; }

function renderNavigation() {
  const active = S.page === 'details' ? 'dashboard' : S.page;
  document.querySelector('#navigation').innerHTML=PAGES.map(page=>`<button class="nav-item ${active===page.key?'active':''}" data-action="navigate" data-page="${page.key}" ${active===page.key?'aria-current="page"':''}>${icon(page.icon)}<span>${page.name}</span>${page.key==='accounts'?`<span class="nav-count">${S.overview?.totals.total_count??S.stats.total_accounts??'—'}</span>`:''}</button>`).join('');
  document.querySelector('#breadcrumb-current').textContent=S.page==='details'?`${groupName()} / 账号详情`:PAGES.find(page=>page.key===S.page)?.name;
  document.querySelector('#admin-button').hidden=S.desktop;
  document.querySelector('#local-session').hidden=!S.desktop;
  document.querySelector('#local-session').textContent=S.authenticated?'本机管理':'本机会话未连接';
  document.querySelector('#admin-button').innerHTML=icon(S.authenticated?'logout':'key')+`<span>${S.authenticated?'管理模式 · 退出':'管理员验证'}</span>`;
}
function groupSelectorMarkup() {
  if(GROUPS.length>6)return `<div class="group-switch group-select"><label for="active-group">账号分组</label><select id="active-group" aria-label="选择账号分组">${GROUPS.map(group=>`<option value="${esc(group.key)}" ${S.group===group.key?'selected':''}>${esc(group.name)}（${S.overview?.guilds.find(item=>item.key===group.key)?.total_count??0}）</option>`).join('')}</select></div>`;
  return `<div class="group-switch" role="group" aria-label="选择分组">${GROUPS.map(group=>`<button class="group-button ${S.group===group.key?'active':''}" data-action="group" data-group="${group.key}" aria-pressed="${S.group===group.key}">${esc(group.short)}<small>${S.overview?.guilds.find(item=>item.key===group.key)?.total_count??S.accounts[group.key]?.length??'—'}</small></button>`).join('')}</div>`;
}
function groupsMarkup() { return `<div id="group-selector">${groupSelectorMarkup()}</div>`; }
function banRows() { return accountRows(currentNames(), S.bans[S.group] || []); }
function visibleRows() {
  return filterAccounts(S.tab==='rank'?(S.ranks[S.group]?.rank_list||[]):banRows(), S.tab==='rank'?'all':S.filter, S.search);
}
function overviewCounts(guild) {
  return {all:guild.total_count,normal:guild.normal_count,temp:guild.temp_ban_count,perm:guild.perm_ban_count,unknown:guild.unknown_count};
}
function totalsMarkup() {
  const totals=S.overview?.totals, counts=totals?overviewCounts(totals):null;
  return `<div class="overview-totals" aria-label="全部分组状态汇总">${STATUS_FILTERS.map(item=>`<div class="overview-total ${item.key}"><span>${item.label}</span><strong>${counts?counts[item.key]:'—'}</strong></div>`).join('')}</div>`;
}
function guildCardsMarkup() {
  const error=S.overviewError?`<div class="error-banner" role="alert">${esc(S.overviewError)}${S.overview?'，以下保留上次读取的数据。':'，请点击“刷新数据”重试。'}</div>`:'';
  if(!S.overview&&!S.overviewError)return '<div class="loading-line"><span class="spinner"></span>正在读取分组…</div>';
  if(S.overview&&S.groupSearch&&!GROUPS.some(group=>group.name.toLocaleLowerCase().includes(S.groupSearch.trim().toLocaleLowerCase())))return empty('没有匹配的分组','更换分组名称重试。',button('清除搜索','clear-group-search'));
  return error+`<div class="guild-cards">${GROUPS.filter(group=>group.name.toLocaleLowerCase().includes(S.groupSearch.trim().toLocaleLowerCase())).map(group=>{
    const data=S.overview?.guilds.find(item=>item.key===group.key), counts=data?overviewCounts(data):null;
    return `<article class="guild-card ${group.tone}" aria-label="${esc(group.name)}状态概览">
      <div class="guild-card-heading"><h2>${esc(group.name)}</h2></div>
      <div class="guild-account-total"><strong>${data?data.total_count:'—'}</strong><span>个账号</span></div>
      <button class="guild-open" data-action="open-group" data-group="${group.key}" aria-label="查看${esc(group.name)}账号详情">查看账号详情 ${icon('arrow')}</button>
      <div class="guild-status-bar" aria-hidden="true">${counts&&counts.all?STATUS_FILTERS.slice(1).map(item=>`<span class="${item.key}" style="width:${counts[item.key]/counts.all*100}%"></span>`).join(''):'<span class="unknown" style="width:100%"></span>'}</div>
      <div class="guild-status-grid">${STATUS_FILTERS.slice(1).map(item=>`<button class="guild-status ${item.key}" data-action="open-group" data-group="${group.key}" data-filter="${item.key}" ${data?'':'disabled'} aria-label="查看${esc(group.name)}${item.label}，${counts?counts[item.key]:'尚未加载'}个账号"><span><i></i>${item.label}</span><strong>${counts?counts[item.key]:'—'}</strong>${icon('arrow')}</button>`).join('')}</div>
      <div class="guild-card-footer"><span>${data?.updated_at?'最近更新 '+esc(displayTime(data.updated_at)):data?.total_count===0?'暂无账号，可进入后添加':'尚未检测'}</span></div>
    </article>`;
  }).join('')}</div>`;
}
function filtersMarkup() {
  const ready=Boolean(S.accounts[S.group]), counts=statusCounts(banRows());
  return `<div class="status-cards" role="group" aria-label="按封禁状态筛选账号">${STATUS_FILTERS.map(item=>`<button class="status-card ${item.key} ${S.tab==='ban'&&S.filter===item.key?'active':''}" data-action="filter" data-filter="${item.key}" aria-pressed="${S.tab==='ban'&&S.filter===item.key}" aria-label="${item.label}，${ready?counts[item.key]:'尚未加载'}个账号"><span class="status-card-label"><i></i>${item.label}</span><strong>${ready?counts[item.key]:'—'}</strong><span class="status-card-action">${S.tab==='ban'&&S.filter===item.key?'当前显示':''} ${icon('arrow')}</span></button>`).join('')}</div>`;
}
function pagination(total) {
  const pages=Math.max(1,Math.ceil(total/S.pageSize)); S.pageIndex=Math.min(S.pageIndex,pages);
  return `<div class="table-footer"><span>共 ${total} 个账号 · 每页 ${S.pageSize} 条${total?' · '+((S.pageIndex-1)*S.pageSize+1)+'–'+Math.min(S.pageIndex*S.pageSize,total):''}</span><div class="pagination"><button class="page-button" data-action="previous" aria-label="上一页" ${S.pageIndex===1?'disabled':''}>‹</button><span>${S.pageIndex} / ${pages}</span><button class="page-button" data-action="next" aria-label="下一页" ${S.pageIndex===pages?'disabled':''}>›</button></div></div>`;
}
function dataTableMarkup() {
  if(S.loading.has(S.group) && !S.accounts[S.group]) return '<div class="loading-line"><span class="spinner"></span>正在读取分组数据…</div>';
  if(S.errors[S.group]) return empty('分组数据暂时无法读取',S.errors[S.group],button('重新加载','reload',{icon:'refresh'}));
  const rows=visibleRows(),footer=pagination(rows.length),pageRows=rows.slice((S.pageIndex-1)*S.pageSize,S.pageIndex*S.pageSize);
  if(!rows.length&&S.tab==='ban'&&(S.search||S.filter!=='all'))return empty('没有符合条件的账号','可以清除搜索和状态筛选，查看当前分组的全部账号。',button('清除筛选','reset-filter',{icon:'refresh'}));
  if(!rows.length) return empty(S.tab==='rank'?'尚无排位数据':'没有匹配的账号',S.tab==='rank'?'执行一次段位检测，即可查看排行、RP 分数与当天变化。':'试试其他筛选条件，或新增游戏 ID 后执行检测。',S.tab==='rank'?button('检测段位','run',{primary:true,icon:'trophy',attrs:'data-kind="rank"',disabled:isTaskBusy()}):button('新增游戏 ID','add',{primary:true,icon:'plus'}));
  const heads=S.tab==='rank'?['排名','游戏 ID','排位等级','RP 分数','当日变化','操作']:['游戏 ID','账号状态','生存等级','排位等级','最后比赛','操作'];
  const body=pageRows.map(row=>{
    const attrs=`data-name="${esc(row.account_name)}"`;
    const operations=`<div class="row-actions">${actionIcon('copy','copy','复制 '+row.account_name,attrs)}${actionIcon('edit','edit','修改 '+row.account_name,attrs)}${actionIcon('trash','delete','删除 '+row.account_name,attrs)}</div>`;
    if(S.tab==='rank') return `<tr><td><span class="rank-number top-${row.rank}">${String(row.rank).padStart(2,'0')}</span></td><td>${playerCell(row.account_name)}</td><td>${esc(row.rank_tier)}</td><td class="rp-value">${esc(row.rank_point)}</td><td class="${row.rank_change>0?'change-up':row.rank_change<0?'change-down':''}">${row.rank_change>0?'↗ +':row.rank_change<0?'↘ ':''}${row.rank_change||'—'}</td><td>${operations}</td></tr>`;
    return `<tr><td class="player-col">${playerCell(row.account_name)}</td><td>${statusBadge(row.status)}</td><td>${esc(row.survival_level)}</td><td>${esc(row.rank_tier)}</td><td class="number">${esc(row.latest_match)}</td><td>${operations}</td></tr>`;
  }).join('');
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="分组数据列表，可横向滚动"><table><thead><tr>${heads.map(head=>`<th>${head}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>${footer}`;
}
function changePage(step) {
  S.pageIndex=Math.max(1,S.pageIndex+step);
  const container=document.querySelector(S.page==='accounts'?'#manager-table':'#data-table');
  container.innerHTML=S.page==='accounts'?managerTableMarkup():dataTableMarkup();
  const table=container.querySelector('.table-scroll');
  if(table){table.scrollIntoView({block:'start'});table.focus({preventScroll:true});}
}
function runningTasks() {
  return GROUPS.flatMap(group=>['ban','rank'].filter(kind=>S.tasks[group.key]?.[kind]?.is_running).map(kind=>({name:`${group.short} · ${kind==='ban'?'封禁检测':'段位排行'}`,progress:S.progress[group.key]?.[`${kind}_progress`]||0})));
}
function isTaskBusy() { return runningTasks().length>0 || ['queued','running'].includes(S.tasks.job?.status); }
function taskMarkup() {
  const tasks=runningTasks(),job=S.tasks.job;
  return `<div class="panel-header"><h2 class="panel-title">检测任务</h2><span class="badge ${isTaskBusy()?'warning':'success'}">${isTaskBusy()?'进行中':'就绪'}</span></div><div class="aside-content">${tasks.length?tasks.map(task=>`<div class="task-row"><div class="task-label"><span>${esc(task.name)}</span><strong>${task.progress}%</strong></div><div class="progress-track" role="progressbar" aria-label="${esc(task.name)}" aria-valuenow="${task.progress}" aria-valuemin="0" aria-valuemax="100"><div class="progress-bar" style="width:${task.progress}%"></div></div></div>`).join(''):`<div class="task-empty"><span class="task-empty-icon">${icon(isTaskBusy()?'clock':'check')}</span><div><strong>${isTaskBusy()?'任务已提交，等待执行':job?.status==='failed'?'上次手动检测失败':'当前没有正在执行的任务'}</strong><p>${isTaskBusy()?'可继续浏览和管理账号':'所有数据均展示最近一次检测结果'}</p></div></div>`}<p class="task-note">${job?.message?esc(job.message)+'<br>':''}${S.stats.auto_task_enabled?`自动检测已开启，每轮结束后间隔 ${esc(S.stats.interval_hours??2)} 小时。`:'自动检测已关闭，可手动发起检测。'}</p>${['queued','running'].includes(job?.status)?button('取消手动任务','cancel-task',{small:true,danger:true}):''}</div>`;
}
function updatesMarkup(full=false) {
  if(!S.changes.length) return '<p class="form-hint">更新记录暂时不可用。</p>';
  return (full?S.changes:S.changes.slice(0,2)).map(release=>`<article class="release-card"><div class="release-meta"><span class="version-tag">v${esc(release.version)}</span><time>${esc(release.date)}</time></div><h3>${esc(release.title)}</h3>${full?`<ul class="change-list">${release.changes.map(change=>`<li>${esc(change)}</li>`).join('')}</ul>`:`<p>${esc(release.changes[0])}</p>`}</article>`).join('');
}
function groupSearchMarkup() {
  return `<div class="section-caption"><h2>账号分组 <span class="group-total">${GROUPS.length}</span></h2>${GROUPS.length>6?`<label class="search-field">${icon('search')}<input id="group-search" type="search" placeholder="搜索分组" aria-label="搜索分组" value="${esc(S.groupSearch)}"></label>`:''}</div>`;
}
function dashboardMarkup() {
  return heading('分组数据总览',button('新建分组','create-group',{icon:'plus'})+button('刷新数据','reload',{icon:'refresh'})+button('账号管理','navigate',{primary:true,icon:'users',attrs:'data-page="accounts"'}))+
    `<div id="overview-totals">${totalsMarkup()}</div><div id="group-search-tools">${groupSearchMarkup()}</div><div id="guild-cards">${guildCardsMarkup()}</div><div class="overview-bottom"><section class="panel" id="task-panel">${taskMarkup()}</section><section class="panel"><div class="panel-header"><h2 class="panel-title">最近更新</h2><button class="text-button" data-action="navigate" data-page="logs">全部记录 ${icon('arrow')}</button></div><div class="aside-content">${updatesMarkup()}</div></section></div>`;
}
function detailsMarkup() {
  const last=S.tab==='rank'?S.ranks[S.group]?.update_time:S.bans[S.group]?.[0]?.update_time;
  const title=STATUS_FILTERS.find(item=>item.key===S.filter)?.label||'全部账号';
  return `<button class="back-button" data-action="navigate" data-page="dashboard">← 返回分组总览</button>`+
    heading(groupName()+' · 账号详情',button('导入 TXT','import-txt',{icon:'upload'})+button('新增账号','add',{primary:true,icon:'plus'}))+
    groupsMarkup()+`<div id="status-cards">${filtersMarkup()}</div><section class="panel"><div class="panel-header"><div><h2 class="panel-title">${S.tab==='rank'?'段位排行':title}</h2></div><div class="actions">${button('刷新数据','reload',{small:true,icon:'refresh'})}${button('导出列表','export',{small:true,icon:'download'})}${button('检测'+(S.tab==='rank'?'段位':'封禁'),'run',{primary:true,small:true,icon:'refresh',attrs:`data-kind="${S.tab}"`,disabled:isTaskBusy()})}</div></div><div class="table-tabs"><div class="tab-buttons"><button class="tab-button ${S.tab==='ban'?'active':''}" data-action="tab" data-tab="ban">账号与封禁</button><button class="tab-button ${S.tab==='rank'?'active':''}" data-action="tab" data-tab="rank">段位排行</button></div><span class="updated-at" id="updated-at">${last?'更新于 '+esc(displayTime(last)):'等待首次检测'}</span></div><div class="table-tools"><label class="search-field">${icon('search')}<input id="table-search" type="search" placeholder="在当前名单中搜索游戏 ID" aria-label="搜索分组账号" value="${esc(S.search)}"></label></div><div id="data-table">${dataTableMarkup()}</div></section><div class="detail-task panel" id="task-panel">${taskMarkup()}</div>`;
}
function managerRows() { const search=S.managerSearch.trim().toLowerCase(); return currentNames().filter(name=>name.toLowerCase().includes(search)); }
function managerTableMarkup() {
  const names=managerRows(),footer=pagination(names.length),pageNames=names.slice((S.pageIndex-1)*S.pageSize,S.pageIndex*S.pageSize),banMap=new Map(banRows().map(row=>[row.account_name,row]));
  if(!names.length) return empty('没有找到游戏 ID','新增一个账号，或批量粘贴名单，保存后即可参与后续检测。',button('新增游戏 ID','add',{primary:true,icon:'plus'}));
  return `${S.selected.size?`<div class="bulk-banner">已选择 ${S.selected.size} 个账号<div class="actions">${button('批量删除','bulk-delete',{small:true,danger:true,icon:'trash'})}</div></div>`:''}<div class="table-scroll" tabindex="0" role="region" aria-label="账号管理列表，可横向滚动"><table><thead><tr><th><input type="checkbox" id="select-all" aria-label="选择当前页全部账号" ${pageNames.every(name=>S.selected.has(name))?'checked':''}></th><th>游戏 ID</th><th>最近检测状态</th><th>操作</th></tr></thead><tbody>${pageNames.map(name=>`<tr><td><input type="checkbox" data-select-name="${esc(name)}" aria-label="选择 ${esc(name)}" ${S.selected.has(name)?'checked':''}></td><td>${playerCell(name)}</td><td>${statusBadge(banMap.get(name)?.status)}</td><td><div class="row-actions">${actionIcon('copy','copy','复制 '+name,`data-name="${esc(name)}"`)}${button('编辑','edit',{small:true,icon:'edit',attrs:`data-name="${esc(name)}"`})}${actionIcon('trash','delete','删除 '+name,`data-name="${esc(name)}"`)}</div></td></tr>`).join('')}</tbody></table></div>${footer}`;
}
function accountsMarkup() {
  return heading('游戏 ID 管理',button('新建分组','create-group',{icon:'plus'})+button('导出名单','export-accounts',{icon:'download'})+button('新增游戏 ID','add',{primary:true,icon:'plus'}))+
  `<section class="panel"><div class="panel-header"><div><h2 class="panel-title">分组名单 <span class="badge neutral">${currentNames().length} 个账号</span></h2></div><span class="badge success">即时保存</span></div>${groupsMarkup()}<div class="manager-toolbar"><label class="search-field">${icon('search')}<input id="manager-search" type="search" placeholder="搜索游戏 ID…" aria-label="搜索管理名单" value="${esc(S.managerSearch)}"></label><div class="actions">${button('导入 TXT','import-txt',{icon:'upload'})}${button('批量粘贴','batch-add',{icon:'plus'})}${button('刷新名单','reload',{icon:'refresh'})}</div></div><div id="manager-table">${managerTableMarkup()}</div>${isTaskBusy()?'<div class="inline-note">本轮检测使用原名单，下轮使用已保存的修改。</div>':''}</section>`;
}
function runtimeMarkup() {
  if(!S.authenticated) return empty('运行日志需要管理员验证','登录后可查看检测进度、账号操作和异常信息。',button('验证管理员','login-logs',{primary:true,icon:'key'}));
  const lines=S.logLines.filter(line=>S.logLevel==='all'||line.includes(`[${S.logLevel}]`));
  return `<div class="section-toolbar"><span class="form-hint">${esc(S.logFile||'暂无日志文件')}</span><div class="log-controls"><label>级别<select id="log-level"><option value="all">全部</option><option value="INFO" ${S.logLevel==='INFO'?'selected':''}>INFO</option><option value="WARNING" ${S.logLevel==='WARNING'?'selected':''}>WARNING</option><option value="ERROR" ${S.logLevel==='ERROR'?'selected':''}>ERROR</option></select></label><label><input id="log-auto" type="checkbox" ${S.logAuto?'checked':''}>自动刷新</label>${button(S.logBusy?'读取中':'刷新日志','refresh-logs',{small:true,icon:'refresh',disabled:S.logBusy})}</div></div><pre class="log-view" tabindex="0" aria-label="运行日志">${lines.length?lines.map(line=>`<span class="log-line ${line.includes('[ERROR]')?'error':line.includes('[WARNING]')?'warning':'info'}">${esc(line.trimEnd())}</span>`).join('\n'):'暂无符合条件的运行日志'}</pre>`;
}
function systemMarkup() {
  const limits=S.stats.api_rate_limits||[];
  return `<div class="panel-header"><h2 class="panel-title">运行概况</h2><span class="badge success">v${esc(S.stats.version||'2.6.0')}</span></div><div class="aside-content">${[['运行时长',S.stats.uptime||'—'],['CPU 使用率',`${S.stats.cpu_usage??'—'}%`],['内存使用率',`${S.stats.memory_usage??'—'}%`],['最近任务',S.stats.last_task_time||'从未执行']].map(([label,value])=>`<div class="system-metric"><span>${label}</span><strong>${esc(value)}</strong></div>`).join('')}<p class="task-note">API 配额状态 · 数据仅来自当前服务</p>${limits.length?limits.map(limit=>`<div class="quota-row"><span>KEY ${String(limit.key_index).padStart(2,'0')}</span><span class="quota-value">${limit.disabled?'已停用':limit.cooldown_seconds>0?`等待 ${Math.ceil(limit.cooldown_seconds)} 秒`:`${limit.requests_per_minute} 次 / 分钟`} · 429: ${limit.rate_limited}</span></div>`).join(''):'<p class="task-note">首次请求后显示配额状态。</p>'}</div>`;
}
function logsMarkup() {
  return heading('日志与更新',button('刷新动态','reload',{icon:'refresh'}))+
  `<div class="logs-layout"><section class="panel"><div class="panel-header"><div><h2 class="panel-title">工作台动态</h2></div>${icon('activity')}</div><div class="table-tabs"><div class="tab-buttons"><button class="tab-button ${S.logTab==='changes'?'active':''}" data-action="log-tab" data-tab="changes">更新记录</button><button class="tab-button ${S.logTab==='runtime'?'active':''}" data-action="log-tab" data-tab="runtime">运行日志</button></div></div><div id="log-content">${S.logTab==='changes'?`<div class="timeline">${updatesMarkup(true)}</div>`:runtimeMarkup()}</div></section><div class="aside-stack system-stack"><section class="panel" id="system-panel">${systemMarkup()}</section><section class="panel" id="task-panel">${taskMarkup()}</section></div></div>`;
}
function render() {
  renderNavigation();
  document.querySelector('#workspace').innerHTML=({dashboard:dashboardMarkup,details:detailsMarkup,accounts:accountsMarkup,logs:logsMarkup}[S.page])();
}
function updateLiveParts() {
  const navCount=document.querySelector('.nav-count');
  if(navCount)navCount.textContent=S.overview?.totals.total_count??S.stats.total_accounts??'—';
  const parts={'group-selector':groupSelectorMarkup,'group-search-tools':groupSearchMarkup,'overview-totals':totalsMarkup,'guild-cards':guildCardsMarkup,'status-cards':filtersMarkup,'task-panel':taskMarkup,'system-panel':systemMarkup,'data-table':dataTableMarkup,'manager-table':managerTableMarkup};
  for(const [id,markup] of Object.entries(parts)) {
    const element=document.getElementById(id);if(!element)continue;
    const content=markup();if(element.innerHTML===content)continue;
    const focused=element.contains(document.activeElement)?document.activeElement:null;
    const label=focused?.getAttribute('aria-label');
    const scrollLeft=element.querySelector('.table-scroll')?.scrollLeft||0;
    element.innerHTML=content;
    const table=element.querySelector('.table-scroll');if(table)table.scrollLeft=scrollLeft;
    if(label){const replacement=[...element.querySelectorAll('[aria-label]')].find(node=>node.getAttribute('aria-label')===label);replacement?.focus({preventScroll:true});}
  }
  if(S.page==='details') {
    const last=S.tab==='rank'?S.ranks[S.group]?.update_time:S.bans[S.group]?.[0]?.update_time;
    document.querySelector('#updated-at').textContent=last?'更新于 '+displayTime(last):'等待首次检测';
    document.querySelector('[data-action="run"]').disabled=isTaskBusy();
  }
}
function applyGroups(groups) {
  GROUPS=groups.map((group,index)=>{
    const name=['7xi','bn','701'].includes(group.key)?group.name.replace(/\s*公会$/,''):group.name;
    return {key:group.key,name,short:name,tone:['neutral','coral','gold'][index%3]};
  });
}
async function loadOverview() {
  try {
    S.overview=(await api('/api/clan/overview')).data;
    applyGroups(S.overview.guilds);S.overviewError='';
  }
  catch(error) { S.overviewError='分组统计读取失败';throw error; }
}
async function loadGroup(group=S.group) {
  S.loading.add(group);
  try {
    const suffix=`-${group}`;
    const [accounts,bans,ranks]=await Promise.all([api(`/api/accounts/${group}`),api(`/api/clan/ban-list${suffix}`),api(`/api/clan/rank-list${suffix}`)]);
    S.accounts[group]=accounts.data.accounts;S.bans[group]=bans.data||[];S.ranks[group]=ranks.data||{};delete S.errors[group];
  } catch(error) { S.errors[group]=error.message;throw error; }
  finally { S.loading.delete(group); }
}
async function loadStatus() {
  const [stats,tasks,progress]=await Promise.all([api('/api/system/status'),api('/api/task/status'),api('/api/task/progress')]);
  S.stats=stats.data;S.tasks=tasks.data;S.progress=progress.data;
  const connection=document.querySelector('#connection');connection.className='connection';connection.innerHTML='<span class="live-dot"></span>系统在线';
}
async function refresh() {
  try {
    await Promise.all([loadOverview(),loadStatus(),...(['details','accounts'].includes(S.page)?[loadGroup()]:[])]);
    if(S.page==='logs') { S.changes=(await api('/api/system/changelog')).data||[];if(S.logTab==='runtime'&&S.authenticated)await loadLogs(); }
  } finally { render(); }
}
async function navigate(page) {
  if(!PAGES.some(item=>item.key===page))return;
  S.page=page;S.pageIndex=1;
  if(page==='accounts')S.loading.add(S.group);
  render();
  try {
    if(page==='dashboard')await loadOverview();
    if(page==='accounts')await loadGroup();
    if(page==='logs'&&S.logTab==='runtime'&&S.authenticated)await loadLogs();
  } finally { render(); }
  window.scrollTo({top:0,behavior:'instant'});document.querySelector('#main').focus({preventScroll:true});
}
async function openGroup(group, filter='all') {
  if(!GROUPS.some(item=>item.key===group))return;
  S.group=group;S.page='details';S.tab='ban';S.filter=STATUS_FILTERS.some(item=>item.key===filter)?filter:'all';S.search='';S.managerSearch='';S.pageIndex=1;S.selected.clear();S.loading.add(group);render();
  try { await loadGroup(group); }
  finally { render(); }
  window.scrollTo({top:0,behavior:'instant'});document.querySelector('#main').focus({preventScroll:true});
}

function openModal(title,body,submitLabel,kind,options={}) {
  if(kind!=='import')importDraft=null;
  const modal=document.querySelector('#modal');modalReturnFocus=document.activeElement;
  modal.innerHTML=`<form id="modal-form" data-kind="${kind}" data-group="${esc(options.group||S.group)}" data-original="${esc(options.original||'')}"><div class="modal-header"><h2 id="modal-title">${esc(title)}</h2>${actionIcon('close','close-modal','关闭窗口')}</div><div class="modal-body">${body}<div id="modal-error" class="modal-error" role="alert" hidden></div></div><div class="modal-footer"><button type="button" class="button" data-action="close-modal">取消</button><button type="submit" class="button ${options.danger?'danger':'primary'}" id="modal-submit">${esc(submitLabel)}</button></div></form>`;
  // 所有非提交按钮都必须显式声明 type，避免 dialog 内触发表单提交。
  modal.querySelectorAll('button:not([type])').forEach(node=>node.type='button');modal.showModal();
  (modal.querySelector('input:not([type="hidden"]),textarea')||modal.querySelector('#modal-submit')).focus();
}
function closeModal() { document.querySelector('#modal').close();pendingAction=null;importDraft=null;if(modalReturnFocus?.isConnected)modalReturnFocus.focus(); }
async function requireAdmin(work) {
  if(S.desktop&&!S.authenticated)throw new Error('请返回 Windows 桌面窗口，点击「打开账号台账」。');
  if(S.authenticated) return work();
  pendingAction=work;
  openModal('管理员验证','<p>验证后可管理游戏 ID、执行检测并查看运行日志。本次登录最多保持 8 小时。</p><label class="form-field"><span>管理员密码</span><input name="password" type="password" autocomplete="current-password" required maxlength="256" placeholder="输入管理员密码"></label>','验证并继续','login');
}
function openCreateGroup() {
  openModal('新建账号分组','<label class="form-field"><span>分组名称</span><input name="group_name" maxlength="24" placeholder="输入分组名称" required autocomplete="off"></label>','创建分组','create-group');
}
function openAdd(batch=false) {
  const body=`<div class="modal-intro">添加至 <strong>${esc(groupName())}</strong>。保存后立即生效，无需重启服务。</div><label class="form-field"><span>${batch?'游戏 ID 名单':'游戏 ID'}</span>${batch?'<textarea name="accounts" placeholder="每行一个游戏 ID，也支持逗号分隔" required spellcheck="false"></textarea>':'<input name="account" placeholder="输入完整的游戏 ID" maxlength="64" required spellcheck="false">'}</label>${batch?'<p class="form-hint">最多1000个，自动去重并跳过已存在账号。</p>':''}`;
  openModal(batch?'批量新增游戏 ID':'新增游戏 ID',body,batch?'保存名单':'保存游戏 ID',batch?'batch-add':'add');
}
function openEdit(name) { openModal('修改游戏 ID',`<div class="modal-intro">所属分组：${esc(groupName())}。修改后，下次检测使用新 ID。</div><label class="form-field"><span>游戏 ID</span><input name="account" value="${esc(name)}" maxlength="64" required spellcheck="false"></label>`,'保存修改','edit',{original:name}); }
function openDelete(names) {
  openModal(names.length===1?'删除游戏 ID':'批量删除游戏 ID',`<p class="danger-callout">确定从 ${esc(groupName())} 的名单中删除 ${names.length===1?`<strong>${esc(names[0])}</strong>`:`选中的 <strong>${names.length}</strong> 个游戏 ID`}？</p><p class="form-hint">这只会移除本地检测名单，不会影响游戏账号本身。</p><input type="hidden" name="names" value="${esc(JSON.stringify(names))}">`,'确认删除','delete',{danger:true});
}
function openImport() {
  importDraft={group:'',text:'',filename:'',preview:null,reading:false};
  openModal('导入 TXT 账号名单',`<div class="import-steps"><span class="active">01 选择分组与文件</span><span>02 预览并确认导入</span></div><label class="form-field"><span>导入到哪个分组</span><select id="import-group" name="import_group" required><option value="" selected disabled>请先选择目标分组</option>${GROUPS.map(group=>`<option value="${group.key}">${esc(group.name)}</option>`).join('')}</select></label><label class="form-field file-picker"><span>选择 TXT 文件</span><input type="file" id="import-file" name="file" accept=".txt,text/plain" disabled required><small>每行一个游戏 ID · 最大 1 MB · UTF-8 / UTF-16 / GB18030</small></label><div id="import-file-note" class="form-hint">先选择目标分组，再选择名单文件。</div><div id="import-preview"></div>`,'预览导入','import');
  document.querySelector('#modal-submit').disabled=true;
}
function resetImportPreview() {
  importDraft.preview=null;document.querySelector('#import-preview').innerHTML='';
  const submit=document.querySelector('#modal-submit');submit.textContent='预览导入';submit.disabled=!importDraft.text||importDraft.reading;
}
function importPreviewMarkup(preview) {
  const invalid=preview.invalid_lines;
  return `<div class="import-summary"><div class="import-destination">${icon('shield')}目标分组：<strong>${esc(groupName(preview.group))}</strong></div><div class="import-counts"><div><strong>${preview.new_accounts.length}</strong><span>将新增</span></div><div><strong>${preview.existing_accounts.length+preview.duplicate_count}</strong><span>重复 / 已存在</span></div><div class="${invalid.length?'invalid-count':''}"><strong>${invalid.length}</strong><span>错误行</span></div></div>${preview.new_accounts.length?`<div class="import-id-preview">${preview.new_accounts.slice(0,12).map(name=>`<span>${esc(name)}</span>`).join('')}${preview.new_accounts.length>12?`<small>还有 ${preview.new_accounts.length-12} 个账号</small>`:''}</div>`:'<p class="form-hint">没有需要新增的账号，可更换文件或选择其他分组。</p>'}${invalid.length?`<div class="import-errors"><strong>以下行需要处理</strong>${invalid.slice(0,8).map(line=>`<p>第 ${line.line} 行 · ${esc(line.value)}</p>`).join('')}${invalid.length>8?`<p>另有 ${invalid.length-8} 行错误</p>`:''}<p class="form-hint">游戏 ID 不允许包含空白、逗号、#、斜杠或超过64个字符。</p><label class="confirm-skip"><input type="checkbox" name="skip_invalid" required>我已确认，跳过错误行，仅导入有效账号</label></div>`:''}<p class="form-hint">共 ${preview.total_lines} 行，忽略空行和注释 ${preview.ignored_count} 行。确认后保存到所选分组，立即生效。</p></div>`;
}
async function submitModal(event) {
  event.preventDefault();const form=event.target,kind=form.dataset.kind,group=form.dataset.group,fields=new FormData(form),submit=document.querySelector('#modal-submit');
  submit.disabled=true;document.querySelector('#modal-error').hidden=true;
  try {
    if(kind==='login') {
      await post('/api/auth/login',{password:fields.get('password')});S.authenticated=true;
      const work=pendingAction;pendingAction=null;document.querySelector('#modal').close();renderNavigation();toast('管理员验证成功');if(work)await work();return;
    }
    if(kind==='create-group') {
      const result=await post('/api/groups',{name:fields.get('group_name')});
      applyGroups([...GROUPS,result.data]);
      S.group=result.data.key;S.page='accounts';S.search='';S.managerSearch='';S.pageIndex=1;S.selected.clear();S.accounts[S.group]=[];
      await Promise.allSettled([loadOverview(),loadStatus(),loadGroup()]);
      closeModal();render();window.scrollTo({top:0,behavior:'instant'});toast('分组已创建，可批量粘贴或导入 TXT 账号');return;
    }
    if(kind==='import') {
      if(!importDraft?.group||!importDraft.text)throw new Error('请选择目标分组和 TXT 文件');
      form.querySelectorAll('#import-group,#import-file').forEach(node=>node.disabled=true);
      if(!importDraft.preview) {
        const draft=importDraft,result=await post(`/api/accounts/${draft.group}/import-preview`,{content:draft.text,filename:draft.filename});
        if(importDraft!==draft||!document.querySelector('#modal').open||!form.isConnected)return;
        draft.preview=result.data;document.querySelector('#import-preview').innerHTML=importPreviewMarkup(result.data);
        submit.textContent=`确认导入 ${result.data.new_accounts.length} 个账号`;submit.disabled=!result.data.new_accounts.length;
        document.querySelectorAll('.import-steps span').forEach(node=>node.classList.toggle('active'));return;
      }
      if(importDraft.preview.invalid_lines.length&&!fields.get('skip_invalid'))throw new Error('请确认跳过错误行，或更换名单文件');
      const target=importDraft.group,result=await post(`/api/accounts/${target}/batch-add`,{accounts:importDraft.preview.new_accounts});
      S.group=target;S.page='accounts';S.managerSearch='';S.search='';S.pageIndex=1;S.selected.clear();S.accounts[target]=result.data.accounts;
      await Promise.allSettled([loadGroup(target),loadStatus(),loadOverview()]);closeModal();render();toast(`${groupName(target)}：${result.msg}`);importDraft=null;return;
    }
    let result;
    if(kind==='add') result=await post(`/api/accounts/${group}/add`,{account:fields.get('account')});
    if(kind==='batch-add') result=await post(`/api/accounts/${group}/batch-add`,{accounts:String(fields.get('accounts')).split(/[\n,，]+/).map(name=>name.trim()).filter(Boolean)});
    if(kind==='edit') result=await post(`/api/accounts/${group}/${encodeURIComponent(form.dataset.original)}`,{new_account:fields.get('account')},'PUT');
    if(kind==='delete') result=await post(`/api/accounts/${group}/batch-delete`,{accounts:JSON.parse(fields.get('names'))});
    if(result) {
      S.accounts[group]=result.data.accounts;S.selected.clear();
      await Promise.allSettled([loadGroup(group),loadStatus(),loadOverview()]);closeModal();render();toast(result.msg);return;
    }
    if(kind==='run') {
      const taskType=String(fields.get('task_type'));
      const result=await post('/api/task/start',{task_type:taskType});S.tasks.job=result.data;closeModal();render();toast(result.msg);schedulePoll(400);return;
    }
  } catch(error) {
    const alert=document.querySelector('#modal-error');if(alert){alert.textContent=error.message;alert.hidden=false;}
  } finally {
    if(submit.isConnected){
      submit.disabled=kind==='import'&&(!importDraft?.text||importDraft.reading||(importDraft.preview&&!importDraft.preview.new_accounts.length));
      if(kind==='import'){form.querySelector('#import-group').disabled=false;form.querySelector('#import-file').disabled=!importDraft?.group;}
    }
  }
}
function confirmRun(kind) {
  const type=`${kind}_${S.group}`;
  openModal('开始'+(kind==='rank'?'段位':'封禁')+'检测',`<p>检测 <strong>${esc(groupName())}</strong> 的 ${currentNames().length} 个游戏 ID。任务在后台按 API 配额执行，完成后会更新页面数据。</p><input type="hidden" name="task_type" value="${type}"><p class="form-hint">检测期间可以继续浏览页面和管理名单。</p>`,'开始检测','run');
}
async function loadLogs() {
  if(S.logBusy)return;S.logBusy=true;
  try { const result=await api('/api/system/logs?lines=200');S.logLines=result.data.lines||[];S.logFile=result.data.file||''; }
  finally { S.logBusy=false; }
}
function csvValue(value) { let text=String(value??'');if(/^[=+\-@\t\r]/.test(text))text="'"+text;return '"'+text.replaceAll('"','""')+'"'; }
function downloadCSV(rows,filename) {
  if(!rows.length)throw new Error('暂无可导出的数据');
  const blob=new Blob(['\ufeff'+rows.map(row=>row.map(csvValue).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8;'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('列表已导出');
}
function exportData(mode) {
  let rows;
  if(mode==='accounts') {const names=managerRows();if(!names.length)throw new Error('暂无可导出的账号');rows=[['游戏 ID','所属分组'],...names.map(name=>[name,groupName()])];}
  else {const data=visibleRows();if(!data.length)throw new Error('暂无可导出的数据');rows=S.tab==='rank'?[['排名','游戏 ID','段位','RP分','当日变化'],...data.map(row=>[row.rank,row.account_name,row.rank_tier,row.rank_point,row.rank_change])]:[['游戏 ID','状态','分组','生存等级','段位','RP分','最后比赛'],...data.map(row=>[row.account_name,row.status,groupName(),row.survival_level,row.rank_tier,row.rank_point,row.latest_match])];}
  downloadCSV(rows,`PUBG-${S.group}-${mode}-${new Date().toISOString().slice(0,10)}.csv`);
}

document.addEventListener('click',event=>{
  const target=event.target.closest('[data-action]');if(!target||target.disabled)return;
  if(target.tagName==='BUTTON')event.preventDefault();
  safely(async()=>{
    const {action}=target.dataset;
    switch(action) {
      case 'navigate':await navigate(target.dataset.page);break;
      case 'open-group':await openGroup(target.dataset.group,target.dataset.filter||'all');break;
      case 'group':if(S.page==='details'){await openGroup(target.dataset.group);break;}S.group=target.dataset.group;S.selected.clear();S.pageIndex=1;S.managerSearch='';S.loading.add(S.group);render();try{await loadGroup();}finally{render();}break;
      case 'tab':S.tab=target.dataset.tab;S.pageIndex=1;render();break;
      case 'reset-filter':S.tab='ban';S.filter='all';S.search='';S.pageIndex=1;render();break;
      case 'filter':S.tab='ban';S.filter=target.dataset.filter;S.pageIndex=1;render();document.querySelector(`[data-action="filter"][data-filter="${S.filter}"]`)?.focus({preventScroll:true});break;
      case 'reload':target.disabled=true;try{await refresh();toast('数据已刷新');}finally{if(target.isConnected)target.disabled=false;}break;
      case 'add':await requireAdmin(()=>openAdd());break;
      case 'batch-add':await requireAdmin(()=>openAdd(true));break;
      case 'create-group':await requireAdmin(openCreateGroup);break;
      case 'clear-group-search':S.groupSearch='';render();break;
      case 'import-txt':await requireAdmin(async()=>{await loadOverview();openImport();});break;
      case 'edit':await requireAdmin(()=>openEdit(target.dataset.name));break;
      case 'delete':await requireAdmin(()=>openDelete([target.dataset.name]));break;
      case 'bulk-delete':if(!S.selected.size)break;await requireAdmin(()=>openDelete([...S.selected]));break;
      case 'copy':if(!navigator.clipboard)throw new Error('浏览器不支持自动复制，请直接选中 ID 复制');await navigator.clipboard.writeText(target.dataset.name);toast('游戏 ID 已复制');break;
      case 'run':if(!currentNames().length)throw new Error('请先新增游戏 ID');await requireAdmin(()=>confirmRun(target.dataset.kind));break;
      case 'cancel-task':await requireAdmin(async()=>{await post('/api/task/cancel');await loadStatus();render();toast('手动检测任务已取消');});break;
      case 'auth':if(S.authenticated){await post('/api/auth/logout');S.authenticated=false;render();toast('已退出管理员模式');}else await requireAdmin(()=>render());break;
      case 'close-modal':closeModal();break;
      case 'previous':changePage(-1);break;
      case 'next':changePage(1);break;
      case 'export':exportData('results');break;
      case 'export-accounts':exportData('accounts');break;
      case 'log-tab':S.logTab=target.dataset.tab;render();if(S.logTab==='runtime'&&S.authenticated){await loadLogs();render();}break;
      case 'login-logs':await requireAdmin(async()=>{await loadLogs();render();});break;
      case 'refresh-logs':await loadLogs();document.querySelector('#log-content').innerHTML=runtimeMarkup();break;
    }
  });
});
document.addEventListener('input',event=>{
  const target=event.target;
  if(target.id==='group-search'){S.groupSearch=target.value;document.querySelector('#guild-cards').innerHTML=guildCardsMarkup();}
  if(target.id==='table-search'){S.search=target.value;S.pageIndex=1;document.querySelector('#data-table').innerHTML=dataTableMarkup();}
  if(target.id==='manager-search'){S.managerSearch=target.value;S.pageIndex=1;document.querySelector('#manager-table').innerHTML=managerTableMarkup();}
});
document.addEventListener('change',event=>{
  const target=event.target;
  if(target.id==='active-group'){safely(async()=>{if(S.page==='details')await openGroup(target.value);else{S.group=target.value;S.pageIndex=1;S.managerSearch='';S.selected.clear();await loadGroup();render();}});}
  if(target.dataset.selectName){target.checked?S.selected.add(target.dataset.selectName):S.selected.delete(target.dataset.selectName);document.querySelector('#manager-table').innerHTML=managerTableMarkup();}
  if(target.id==='select-all'){const pageNames=managerRows().slice((S.pageIndex-1)*S.pageSize,S.pageIndex*S.pageSize);pageNames.forEach(name=>target.checked?S.selected.add(name):S.selected.delete(name));document.querySelector('#manager-table').innerHTML=managerTableMarkup();}
  if(target.id==='log-level'){S.logLevel=target.value;document.querySelector('#log-content').innerHTML=runtimeMarkup();}
  if(target.id==='log-auto'){S.logAuto=target.checked;if(S.logAuto)schedulePoll(100);}
  if(target.id==='import-group'){
    importDraft.group=target.value;importDraft.text='';importDraft.filename='';importDraft.reading=false;importDraft.readToken=null;
    document.querySelector('#import-file').disabled=false;document.querySelector('#import-file').value='';
    document.querySelector('#import-file-note').textContent=`将导入到 ${groupName(target.value)}，请选择名单文件。`;resetImportPreview();
  }
  if(target.id==='import-file'){
    const draft=importDraft,group=draft.group,file=target.files[0],token=Symbol();draft.readToken=token;draft.text='';draft.reading=true;resetImportPreview();
    (async()=>{try{const decoded=await decodeTxtFile(file);if(importDraft!==draft||draft.group!==group||draft.readToken!==token)return;Object.assign(draft,decoded);document.querySelector('#import-file-note').textContent=`${decoded.filename} · ${decoded.encoding} · ${(file.size/1024).toFixed(1)} KB`;document.querySelector('#modal-error').hidden=true;}
      catch(error){if(importDraft===draft&&draft.readToken===token){const alert=document.querySelector('#modal-error');if(alert){alert.textContent=error.message;alert.hidden=false;}}}
      finally{if(importDraft===draft&&draft.readToken===token&&document.querySelector('#import-preview')){draft.reading=false;resetImportPreview();}}})();
  }
});
document.addEventListener('submit',event=>{if(event.target.id==='modal-form')submitModal(event);});
document.querySelector('#modal').addEventListener('cancel',()=>{pendingAction=null;importDraft=null;});
function schedulePoll(delay) { clearTimeout(pollTimer);pollTimer=setTimeout(poll,delay); }
async function poll() {
  if(document.hidden||S.polling){schedulePoll(5000);return;}
  S.polling=true;
  try {
    const results=await Promise.allSettled([loadStatus(),loadOverview(),...(['details','accounts'].includes(S.page)?[loadGroup()]:[])]);
    if(results[0].status==='rejected')throw results[0].reason;
    const job=S.tasks.job;
    if(job?.id&&['completed','failed','cancelled'].includes(job.status)&&S.jobSeen!==job.id){S.jobSeen=job.id;toast(job.message,job.status==='failed');}
    if(S.page==='logs'&&S.logTab==='runtime'&&S.logAuto&&S.authenticated){await loadLogs();document.querySelector('#log-content').innerHTML=runtimeMarkup();}
    updateLiveParts();
  } catch(error) {const node=document.querySelector('#connection');node.className='connection error';node.innerHTML='<span class="live-dot"></span>连接暂时中断';}
  finally {S.polling=false;schedulePoll(isTaskBusy()||(S.page==='logs'&&S.logAuto)?5000:30000);}
}

document.addEventListener('visibilitychange',()=>{if(!document.hidden)schedulePoll(100);});
async function initialize() {
  document.querySelector('#update-icon').innerHTML=icon('bell');render();
  const results=await Promise.allSettled([loadStatus(),loadOverview(),api('/api/system/changelog').then(result=>S.changes=result.data||[]),api('/api/auth/session').then(result=>{S.authenticated=result.data.authenticated;S.desktop=!!result.data.desktop;})]);
  render();if(results.some(result=>result.status==='rejected'))toast('部分数据暂时无法加载，可点击刷新重试',true);schedulePoll(isTaskBusy()?5000:30000);
}
initialize();

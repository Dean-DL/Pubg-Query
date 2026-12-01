import {decodeTxtFile} from './import-utils.mjs';
import {officialLabels,officialBadge,officialDetails} from './ledger-view.mjs?v=2.6.0';
import {escapeHTML as esc,countdown,chinaInput,releasePreview} from './ledger-utils.mjs?v=2.6.0';
const L={sort:'status',legacy:[],desktop:false,user:null,ready:false,auth:'login',data:null,users:[],page:1,status:'',official_status:'',management_status:'',statSource:'official',category:'',q:'',owner_id:null,trash:false,
  statuses:[],labels:{},days:[],busy:false,seq:0,serverNow:Date.now()/1000,anchor:performance.now(),nextExpiry:0};
const workspace=document.querySelector('#ledger-workspace'),modal=document.querySelector('#ledger-modal');
let returnFocus,searchTimer,previewDraft=null,statusBaseline=[];
const fieldNames={game_id:'游戏 ID',login_account:'登录账号',category:'分类',source_status:'手动状态',management_status:'账号状态',asset_notes:'资产备注',rank:'段位',level:'等级',equipment:'皮肤 / 装备',notes:'备注',steam_id:'SteamID',phone:'绑定手机',email:'邮箱账号',email_url:'邮箱登录地址'};
const B=(label,action,extra='')=>`<button type="button" class="button small" data-la="${action}" ${extra}>${esc(label)}</button>`;
const showOwners=()=>L.user.is_super&&(!L.desktop||L.users.length>1);
const now=()=>L.serverNow+(performance.now()-L.anchor)/1000;
function notify(message,error=false){const node=document.createElement('div');node.className='toast'+(error?' error':'');node.textContent=message;document.querySelector('#ledger-toasts').append(node);setTimeout(()=>node.remove(),5000);}
async function request(path,body,method=body===undefined?'GET':'POST',blob=false){
  const actor=L.user?.id;const response=await fetch('/api/ledger'+path,{method,credentials:'same-origin',cache:'no-store',headers:body===undefined?{}:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
  if(actor&&actor!==L.user?.id)throw new Error('登录用户已切换，请重新操作');if(blob&&response.ok)return response.blob();
  let result;try{result=await response.json();}catch{throw new Error('服务器响应异常，请稍后重试');}
  if(!response.ok||result.code!==200){
    if(response.status===401&&L.user){L.user=null;L.data=null;closeModal();render();}
    const detail=Array.isArray(result.detail)?result.detail.map(item=>item.msg).join('；'):result.detail;
    throw new Error(detail||result.msg||'操作失败，请重试');
  }
  return result.data;
}
async function safely(work){try{await work();}catch(error){notify(error.message,true);}}
function renderHeader(){if(L.desktop){document.querySelector('#ledger-user').innerHTML=L.user?`<span class="local-session" title="${esc(L.user.username)}">本机台账</span>`:'';return;}document.querySelector('#ledger-user').innerHTML=L.user?`<span class="ledger-user-name" title="${esc(L.user.username)}">${L.user.is_super?'超管 · ':''}${esc(L.user.username)}</span>${B('修改密码','password')}${B('退出登录','logout')}`:'';}
function authMarkup(){
  if(L.desktop)return '<section class="panel ledger-auth"><h1>账号台账</h1><p>请返回 Windows 桌面窗口，点击「打开账号台账」。</p></section>';
  if(!L.ready)return '<section class="panel ledger-auth"><h1>账号台账</h1><p>台账尚未初始化，请联系管理员完成配置后使用。</p><div class="actions" style="margin-top:24px"><a class="button" href="/">返回功能首页</a></div></section>';
  return `<section class="panel ledger-auth"><h1>账号台账</h1><p>登录后查看和管理自己的账号记录。</p><div class="auth-tabs" role="group" aria-label="登录或注册"><button type="button" data-la="auth-tab" data-tab="login" class="${L.auth==='login'?'active':''}" aria-pressed="${L.auth==='login'}">登录</button><button type="button" data-la="auth-tab" data-tab="register" class="${L.auth==='register'?'active':''}" aria-pressed="${L.auth==='register'}">注册</button></div><form id="ledger-auth-form"><label class="form-field"><span>用户名</span><input name="username" autocomplete="username" minlength="3" maxlength="40" required placeholder="输入用户名"></label><label class="form-field"><span>密码</span><input name="password" type="password" autocomplete="${L.auth==='register'?'new-password':'current-password'}" minlength="6" maxlength="128" required placeholder="至少6个字符"></label><div class="auth-error" role="alert" id="auth-error"></div><button class="button primary" type="submit">${L.auth==='register'?'注册并进入台账':'登录台账'}</button></form><p class="auth-hint">普通用户仅能访问自己的台账。批量检测的管理验证与此处登录相互独立。</p></section>`;
}
function render(){document.querySelector('#ledger-nav').hidden=L.desktop;document.querySelector('#ledger-home-link').hidden=L.desktop;renderHeader();if(!L.user){workspace.innerHTML=authMarkup();return;}workspace.innerHTML=dashboardMarkup();renderParts();}
function dashboardMarkup(){
  const controls = L.desktop
    ? `<button type="button" class="button primary" data-la="add">新增账号</button>
       ${B('导入名单','import')}${B('导出 Excel','export')}${B('状态选项','status-options')}
       <details class="workbench-more"><summary class="button small">更多操作</summary>
         <div>${B('下载模板','template')}${B('运行日志','logs')}${B('更新记录','changelog')}</div>
       </details>`
    : `${B('官网同步','sync-all')}${B('下载模板','template')}${B('Excel 导入','import')}${B('导出 Excel','export')}
       <button type="button" class="button primary" data-la="add">${showOwners()?'新增到我的台账':'新增账号'}</button>`;
  return `<div class="page-heading ledger-heading"><h1>${L.desktop?'账号工作台':'账号台账'}</h1><div class="actions">${controls}</div></div>${L.desktop&&!showOwners()?'':`<p class="ledger-scope-note">${L.user.is_super?'超级管理员可查看全部用户。新增、导入和修改仅作用于本人台账。':'手动封禁记录按北京时间推算，列表只显示解封倒计时。'}</p>`}<div id="ledger-sync-panel"></div>${L.desktop?'':`<div class="ledger-stat-tabs" role="group" aria-label="状态统计来源">${B('官方封禁','stat-source','data-source="official"')}${B('手动记录','stat-source','data-source="manual"')}</div>`}<div class="ledger-stats" id="ledger-stats"></div><section class="panel"><div class="ledger-view-tabs" role="group" aria-label="查看账号或回收站"><button type="button" data-la="view" data-trash="false" class="${!L.trash?'active':''}" aria-pressed="${!L.trash}">账号列表</button><button type="button" data-la="view" data-trash="true" class="${L.trash?'active':''}" aria-pressed="${L.trash}">回收站</button></div><div class="ledger-filters">${showOwners()?`<label>所属用户<select id="ledger-owner" aria-label="所属用户"><option value="">全部用户</option>${L.users.map(user=>`<option value="${user.id}" ${L.owner_id===user.id?'selected':''}>${esc(user.username)}${user.id===L.user.id?'（本人）':''}</option>`).join('')}</select></label>`:''}<label>${L.desktop?'分组':'分类'}<select id="ledger-category" aria-label="账号分类">${categoryOptions()}</select></label>${L.desktop?'':`<label>手动状态<select id="ledger-status" aria-label="手动状态筛选"><option value="">全部状态</option>${Object.entries(L.labels).map(([key,label])=>`<option value="${key}" ${L.status===key?'selected':''}>${esc(label)}</option>`).join('')}</select></label>`}<label>${L.desktop?'封禁状态':'官方状态'}<select id="ledger-official-status" aria-label="官方状态筛选"><option value="">全部官方状态</option>${Object.entries(officialLabels).map(([key,label])=>`<option value="${key}" ${L.official_status===key?'selected':''}>${esc(label)}</option>`).join('')}</select></label><label>${L.desktop?'账号状态':'自定义状态'}<select id="ledger-management-status" aria-label="账号状态筛选">${managementOptions()}</select></label><label class="search-field"><input id="ledger-search" type="search" maxlength="128" value="${esc(L.q)}" placeholder="游戏ID / 完整登录账号" aria-label="搜索台账账号"></label>${L.desktop?`<label>排序<select id="ledger-sort" aria-label="排序"><option value="status" ${L.sort==='status'?'selected':''}>封禁状态</option><option value="rank" ${L.sort==='rank'?'selected':''}>段位积分</option></select></label>`:''}${B('刷新','refresh')}</div><div id="ledger-table"></div></section>`;
}
function categoryOptions(){return `<option value="">${L.desktop?'全部分组':'全部分类'}</option>`+[...new Set([...(L.data?.categories||[]),...(L.category?[L.category]:[])])].map(value=>`<option ${value===L.category?'selected':''}>${esc(value)}</option>`).join('');}
function managementOptions(){
  const values=[...new Set([...(L.data?.management_statuses||[]),...(L.management_status?[L.management_status]:[])])];
  return `<option value="">${L.desktop?'全部账号状态':'全部自定义状态'}</option>`+values.map(value=>`<option ${value===L.management_status?'selected':''}>${esc(value)}</option>`).join('');
}
function statsMarkup(){
  const official=L.statSource==='official';
  const cards=official?[['','全部账号'],['normal','官方正常'],['temp','官方临时封禁'],['permanent','官方永久封禁'],['unsynced','待同步'],['unknown','同步异常']]:[['','全部账号'],['normal','手动正常'],['temp','手动封禁中'],['pending','待登记'],['permanent','手动永久'],['data','数据号'],['sold','已卖出'],['unclassified','待完善']];
  const counts=official?L.data?.official_counts:L.data?.counts,selected=official?L.official_status:L.status;
  return cards.map(([key,label])=>`<button type="button" class="ledger-stat ${key} ${selected===key?'active':''}" data-la="status" data-status="${key}" aria-pressed="${selected===key}" aria-label="筛选${label}"><span>${label}</span><strong>${counts?(counts[key||'all']??0):'—'}</strong></button>`).join('');
}
function syncMarkup(){
  const state=L.data?.sync,job=state?.job||{},active=['queued','running'].includes(job.state);
  if(state?.api_ready===false)return '<div class="ledger-sync-bar" role="status">离线台账可正常使用。官网同步需在桌面启动窗口配置 API Key。</div>';
  let text=active?`${job.message} · ${job.completed} / ${job.total}`:job.message?`${job.message} · ${job.completed||0} / ${job.total||0}${job.failed?' · 异常 '+job.failed:''}${job.skipped?' · 复用/跳过 '+job.skipped:''}`:'';
  const auto=state?.auto_running?'自动同步进行中':state?.auto_enabled?`每 ${state?.interval_hours||2} 小时自动同步`:'自动同步已关闭';
  return `<div class="ledger-sync-bar ${active?'running':''}" role="status"><span>${active?'<i class="status-dot"></i>':''}${esc(text||auto)}</span>${text?`<small>${esc(auto)}</small>`:''}${active?B(L.desktop?'取消检测':'取消本人同步','sync-cancel'):L.desktop&&!L.trash&&(!L.owner_id||L.owner_id===L.user.id)?B(L.category?'检测当前分组':'检测我的账号','sync-all'):''}</div>`;
}
function badge(row){const type={normal:'success',temp:'warning',permanent:'danger',pending:'warning',data:'blue'}[row.current_status]||'neutral';return `<span class="badge ${type}" title="原始状态：${esc(row.source_status||'未填写')}">${esc(L.labels[row.current_status]||'待完善')}</span>${row.source_status==='上架'?'<span class="ledger-substatus">上架</span>':''}`;}
function statusOptions(selected){
  return '<option value="">未设置</option>'+(L.data?.account_status_options||[]).map(value=>
    `<option value="${esc(value)}" ${selected===value?'selected':''}>${esc(value)}</option>`).join('');
}
function accountStatusCell(row){
  if(!row.can_edit||L.trash)return `<span class="badge neutral">${esc(row.management_status||'未设置')}</span>`;
  return `<select class="account-status-select" aria-label="${esc(row.game_id||row.login_account)} 的账号状态"
    data-account-status data-id="${row.id}">${statusOptions(row.management_status)}</select>`;
}
function assetCell(row){
  const asset=[...new Set([row.asset_notes,row.equipment].filter(Boolean))].join('\n');
  return `<td data-label="资产"><span class="account-asset" title="${esc(asset)}">${esc(asset||'—')}</span></td>`;
}
function rowActions(row){
  const id=`data-id="${row.id}"`;
  if(!L.desktop)return B('查看更多','detail',id)+(row.can_edit&&!L.trash?B('资产 / 状态','metadata',id):'');
  if(!row.can_edit)return B('查看账号','read-account',id);
  if(L.trash)return B('恢复','restore',id)+B('历史','history',id);
  return B('编辑账号','edit',id);
}
async function changeAccountStatus(select){
  const row=L.data?.rows.find(item=>item.id===Number(select.dataset.id));
  if(!row?.can_edit||select.value===row.management_status)return;
  select.disabled=true;
  try{
    await request(`/records/${row.id}/account-status`,{version:row.version,management_status:select.value},'PATCH');
    await loadList();
    notify('账号状态已保存');
  }catch(error){
    select.value=row.management_status;
    throw error;
  }finally{
    select.disabled=false;
  }
}
function tableMarkup(){
  if(!L.data)return '<div class="ledger-blank">正在读取账号…</div>';
  const rows=L.data.rows;
  if(!rows.length)return `<div class="ledger-blank"><h2>${L.trash?'回收站为空':'暂无符合条件的账号'}</h2><p>${L.trash?'移入回收站的账号可在这里恢复。':'可新增账号、导入Excel，或清除筛选。'}</p><div class="actions">${B('清除筛选','reset')}${!L.trash?B('新增账号','add'):''}</div></div>`;
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="台账账号列表，可横向滚动"><table class="ledger-table"><thead><tr><th>游戏ID / 登录账号</th><th>${L.desktop?'封禁状态':'官方状态'}</th><th>${L.desktop?'账号状态':'手动记录'}</th><th>段位 / 等级</th>${L.desktop?'<th>资产</th>':''}<th>最近比赛</th><th>操作</th></tr></thead><tbody>${rows.map(row=>{
    const official=row.official;
    return `<tr><td data-label="账号"><div class="ledger-game">${esc(row.game_id||'未填写游戏ID')}</div><div class="ledger-login">${esc(row.login_account||'未填写登录账号')}</div>${showOwners()?`<div class="ledger-owner">${esc(row.owner_name)}</div>`:''}${!L.desktop&&row.management_status?`<span class="badge blue ledger-management-tag">${esc(row.management_status)}</span>`:''}</td><td data-label="${L.desktop?'封禁状态':'官方状态'}">${officialBadge(official)}</td><td data-label="${L.desktop?'账号状态':'手动记录'}">${L.desktop?accountStatusCell(row):badge(row)}${!L.desktop&&row.current_status==='temp'?`<div class="ledger-countdown ${row.ban_until-now()<=86400?'soon':''}" data-until="${row.ban_until}">${countdown(row.ban_until,now())}</div>`:''}</td><td data-label="段位 / 等级"><strong class="ledger-rank">${esc(official?.rank_tier||'未同步')}${L.desktop&&official?.rank_point!=null?' · '+esc(official.rank_point)+' RP':''}</strong><span class="ledger-level">${esc(official?.survival_level??'等级待同步')}</span></td>${L.desktop?assetCell(row):''}<td class="ledger-latest" data-label="最近比赛">${esc(official?.latest_match||'暂无同步信息')}</td><td data-label="操作"><div class="row-actions">${rowActions(row)}</div>${row.can_edit&&!L.trash&&row.game_id&&L.data.sync?.api_ready!==false?`<button type="button" class="text-button ledger-sync-link" data-la="sync-record" data-id="${row.id}">${L.desktop?'检测账号':'官网同步'}</button>`:''}</td></tr>`;
  }).join('')}</tbody></table></div><div class="table-footer"><span>共 ${L.data.total} 条 · 每页 50 条</span><div class="pagination"><button type="button" class="page-button" data-la="page" data-step="-1" aria-label="上一页" ${L.data.page<=1?'disabled':''}>‹</button><span>${L.data.page} / ${L.data.pages}</span><button type="button" class="page-button" data-la="page" data-step="1" aria-label="下一页" ${L.data.page>=L.data.pages?'disabled':''}>›</button></div></div>`;
}
function renderParts(){
  const table=document.querySelector('#ledger-table');if(!table)return;
  const scroll=table.querySelector('.table-scroll')?.scrollLeft||0;
  const focus=table.contains(document.activeElement)?document.activeElement?.getAttribute('aria-label'):null;
  table.innerHTML=tableMarkup();const region=table.querySelector('.table-scroll');if(region)region.scrollLeft=scroll;
  if(focus)[...table.querySelectorAll('[aria-label]')].find(node=>node.getAttribute('aria-label')===focus)?.focus({preventScroll:true});
  const stats=document.querySelector('#ledger-stats');stats.innerHTML=statsMarkup();stats.classList.toggle('official-stats',L.statSource==='official');document.querySelector('#ledger-sync-panel').innerHTML=syncMarkup();document.querySelectorAll('[data-la=stat-source]').forEach(node=>{node.classList.toggle('active',node.dataset.source===L.statSource);node.setAttribute('aria-pressed',node.dataset.source===L.statSource);});
  const category=document.querySelector('#ledger-category');if(category&&document.activeElement!==category)category.innerHTML=categoryOptions();
  const management=document.querySelector('#ledger-management-status');if(management&&document.activeElement!==management)management.innerHTML=managementOptions();
  tick();
}
async function loadList(){
  if(!L.user)return;
  const sequence=++L.seq;L.busy=true;
  try{const data=await request('/search',{page:L.page,sort:L.sort,status:L.status,official_status:L.official_status,management_status:L.management_status,category:L.category,q:L.q,owner_id:L.owner_id,trash:L.trash});if(sequence!==L.seq||!L.user)return;L.data=data;L.page=data.page;L.serverNow=data.server_now;L.anchor=performance.now();renderParts();}
  finally{if(sequence===L.seq)L.busy=false;}
}
async function loadUser(){const state=await request('/session');L.user=state.user;L.ready=state.ready;L.desktop=!!state.desktop;L.statuses=state.statuses;L.labels=state.status_labels;L.days=state.day_options;L.data=null;if(L.user?.is_super)L.users=await request('/users');if(L.desktop&&L.user)L.legacy=await request('/legacy-groups');render();if(L.user)await loadList();}
function openModal(title,body,label,kind,options={}){
  returnFocus=document.activeElement;modal.className='modal'+(options.wide?' ledger-wide':'');
  modal.innerHTML=`<form id="ledger-modal-form" data-kind="${kind}" data-id="${options.id||''}" data-version="${options.version||''}"><div class="modal-header"><h2 id="ledger-modal-title">${esc(title)}</h2><button type="button" class="icon-button" data-la="close" aria-label="关闭窗口">✕</button></div><div class="modal-body">${body}<div class="ledger-modal-error" id="ledger-modal-error" role="alert"></div></div><div class="modal-footer"><button type="button" class="button" data-la="close">${label?'取消':'关闭'}</button>${label?`<button type="submit" class="button primary" id="ledger-modal-submit">${esc(label)}</button>`:''}</div></form>`;
  modal.showModal();([...modal.querySelectorAll('input:not([type=hidden]),select,textarea')].find(node=>node.getClientRects().length)||modal.querySelector('[data-la=close]')).focus();
}
function closeModal(){if(modal.open)modal.close();modal.innerHTML='';previewDraft=null;if(returnFocus?.isConnected)returnFocus.focus({preventScroll:true});}
function input(key,value='',extra=''){return `<label class="form-field"><span>${fieldNames[key]}</span><input name="${key}" value="${esc(value)}" autocomplete="off" maxlength="${key==='category'?48:['notes','equipment'].includes(key)?4000:['email','email_url'].includes(key)?256:128}" ${extra}></label>`;}
function recordForm(record={},{readonly=false}={}){
  const categories=L.data?.categories||[],statuses=[...new Set([...L.statuses,record.source_status??'正常'])];
  return `<span class="ledger-owner-tag">所属用户：${esc(L.user.username)}</span><div class="ledger-form-grid">${input('game_id',record.game_id)}${input('login_account',record.login_account)}${input('category',record.category||L.category||'未分类','list="ledger-categories"')}<datalist id="ledger-categories">${categories.map(value=>`<option value="${esc(value)}">`).join('')}</datalist>${L.desktop?`<label class="form-field"><span>账号状态</span>${readonly?`<span>${esc(record.management_status||'未设置')}</span>`:`<select name="management_status">${statusOptions(record.management_status)}</select>`}</label>`:`<label class="form-field"><span>手动封禁 / 账号状态</span><input name="source_status" value="${esc(record.source_status??'正常')}" list="ledger-statuses" maxlength="30"><datalist id="ledger-statuses">${statuses.map(value=>`<option value="${esc(value)}">`).join('')}</datalist></label>`}${L.desktop?(record.id?officialFields(record):'')+assetField(record):metadataFields(record)}<label class="form-field span-two"><span>备注</span><textarea name="notes" maxlength="4000">${esc(record.notes)}</textarea></label></div><details class="ledger-more"><summary>更多账号信息</summary><div class="ledger-form-grid">${(L.desktop?['steam_id','phone','email','email_url']:['rank','level','steam_id','phone','email','email_url']).map(key=>input(key,record[key])).join('')}<label class="form-field span-two"><span>皮肤 / 装备</span><textarea name="equipment" maxlength="4000">${esc(record.equipment)}</textarea></label></div></details>${L.desktop&&record.id&&!readonly?editActions(record):''}`;
}
function metadataFields(record){
  const values=L.data?.management_statuses||[];
  return `<label class="form-field span-two"><span>自定义状态</span><input name="management_status" maxlength="48" autocomplete="off" list="ledger-management-labels" placeholder="例如：自用、待出售、借出" value="${esc(record.management_status)}"><datalist id="ledger-management-labels">${values.map(value=>`<option value="${esc(value)}">`).join('')}</datalist></label><label class="form-field span-two"><span>资产备注</span><textarea name="asset_notes" maxlength="4000" rows="4" placeholder="记录该账号的皮肤、装备、道具等资产">${esc(record.asset_notes)}</textarea></label>`;
}
function assetField(record){
  return `<label class="form-field span-two"><span>资产备注</span><textarea name="asset_notes"
    maxlength="4000" rows="4" placeholder="记录该账号的皮肤、装备、道具等资产">${esc(record.asset_notes)}</textarea></label>`;
}
function officialFields(record){
  const values=record.official;
  return `<div class="official-fields span-two">
    <span>官方段位 <strong>${esc(values?.rank_tier||'未同步')}</strong></span>
    <span>官方等级 <strong>${esc(values?.survival_level??'未同步')}</strong></span>
  </div>`;
}
function editActions(record){
  const id=`data-id="${record.id}"`;
  return `<details class="ledger-more"><summary>账号操作</summary><div class="actions">
    ${B('历史记录','history',id)}${B('移入回收站','trash',id)}</div></details>`;
}
function statusOptionRow(label=''){
  return `<div class="status-option" data-original="${esc(label)}">
    <input aria-label="选项名称" maxlength="48" required value="${esc(label)}" placeholder="输入账号状态">
    ${B('删除','remove-status-option')}</div>`;
}
function openStatusSettings(){
  statusBaseline=[...(L.data?.account_status_options||[])];
  openModal('账号状态选项',`<p class="ledger-modal-note">重命名会同步到已使用的账号。删除选项后，使用该选项的账号将显示「未设置」。</p>
    <div id="status-options-list">${statusBaseline.map(statusOptionRow).join('')}</div>
    ${B('新增状态','add-status-option')}`,'保存选项','status-options');
}
function editMetadata(row){
  openModal('编辑资产备注与状态',`<p class="ledger-modal-note">${esc(row.game_id||row.login_account)}</p><div class="ledger-form-grid">${metadataFields(row)}</div>`,'保存','metadata',{id:row.id,version:row.version});
}
async function editRecord(row){const full=await request(`/records/${row.id}`);openModal('编辑账号',recordForm(full),'保存修改','edit',{wide:true,id:row.id,version:full.version});}
function banRecord(row){openModal('登记封禁',`<p class="ledger-modal-note">${esc(row.game_id||row.login_account)} · 重新登记后使用新的倒计时，原记录保留在历史中。</p><div class="ledger-form-grid"><label class="form-field"><span>封禁开始时间（北京时间）</span><input type="datetime-local" name="start_at" id="ledger-ban-start" value="${chinaInput(now())}" required min="2000-01-01T00:00" max="2100-12-31T23:59"></label><label class="form-field"><span>封禁天数</span><select name="days" id="ledger-ban-days">${L.days.map(day=>`<option value="${day}" ${day===3?'selected':''}>${day===36500?'永久':day+' 天'}</option>`).join('')}<option value="custom">自定义天数</option></select></label><label class="form-field span-two" id="ledger-custom-days" hidden><span>自定义天数</span><input name="custom_days" type="number" step="any" min="0.0007" max="36500" placeholder="例如 0.5 表示12小时"></label></div><div class="ledger-release-preview" id="ledger-release-preview" aria-live="polite"></div>`,'保存封禁记录','ban',{id:row.id,version:row.version});updateRelease();}
function updateRelease(){const start=modal.querySelector('#ledger-ban-start'),select=modal.querySelector('#ledger-ban-days');if(!start||!select)return;const custom=select.value==='custom';modal.querySelector('#ledger-custom-days').hidden=!custom;const value=custom?modal.querySelector('[name=custom_days]').value:select.value;modal.querySelector('[name=custom_days]').required=custom;modal.querySelector('[name=custom_days]').disabled=!custom;modal.querySelector('#ledger-release-preview').textContent=releasePreview(start.value,value);}
async function detailRecord(row){
  const full=await request(`/records/${row.id}`),id=`data-id="${row.id}"`;
  openModal('账号详情',`<div class="ledger-detail-heading"><h3>${esc(full.game_id||full.login_account)}</h3><span>${esc(full.login_account)} · ${esc(full.category)}</span></div><div class="ledger-detail-actions actions">${row.can_edit&&!L.trash?B('编辑账号','edit',id)+B('登记封禁','ban',id)+(row.game_id&&L.data.sync?.api_ready!==false?B(L.desktop?'检测账号':'官网同步','sync-record',id):''):''}${B('历史记录','history',id)}${row.can_edit?B(L.trash?'恢复账号':'移入回收站',L.trash?'restore':'trash',id):''}</div><h3 class="ledger-section-title">资产与自定义状态</h3><div class="ledger-asset-summary"><strong>${esc(full.management_status||'未设置状态')}</strong><p>${esc(full.asset_notes||'暂无资产备注')}</p></div><h3 class="ledger-section-title">官方信息</h3>${officialDetails(full.official)}<div class="ledger-manual-detail"><h3>手动记录</h3>${badge(full)}${full.current_status==='temp'?`<span class="ledger-countdown" data-until="${full.ban_until}">${countdown(full.ban_until,now())}</span>`:''}</div><details class="ledger-more"><summary>账号资料</summary><div class="ledger-form-grid">${Object.entries(fieldNames).filter(([key])=>!['asset_notes','management_status'].includes(key)).map(([key,label])=>`<div class="ledger-detail-field"><span>${esc(label)}</span><strong>${esc(full[key]||'—')}</strong></div>`).join('')}</div></details>`,null,'detail',{wide:true});
}

async function historyRecord(row){const entries=await request(`/records/${row.id}/history`);openModal('封禁与操作历史',`<ul class="ledger-history">${entries.map(item=>`<li><h3>${esc(item.action)}</h3><time>${esc(item.at)} · ${esc(item.actor)}</time>${Object.entries(item.detail).map(([key,value])=>`<p>${esc(key)}：${esc(value??'—')}</p>`).join('')}</li>`).join('')||'<li>暂无历史记录</li>'}</ul>`,null,'history');}
function openImport(mode='excel'){
  if(L.desktop){openUnifiedImport(mode);return;}
  previewDraft=null;openModal('导入 Excel 账号',`<span class="ledger-owner-tag">导入到本人台账：${esc(L.user.username)}</span><label class="form-field"><span>选择 Excel 文件</span><input id="ledger-import-file" type="file" accept=".xlsx" required></label><label class="form-field" style="margin-top:20px"><span>统一分类（选填）</span><input name="category" maxlength="48" placeholder="留空时优先使用分类列，否则按工作表分类"></label><p class="form-hint" style="margin-top:15px">支持原表多工作表，跳过下拉配置；最大5MB、5000条账号。预览后确认才保存。</p><div id="ledger-import-preview"></div>`,'预览导入','import',{wide:true});}
function openUnifiedImport(mode){
  const modes=[['excel','Excel'],['txt','TXT 或粘贴游戏 ID']];
  if(L.legacy.length)modes.push(['legacy','旧分组名单']);
  const groups=L.data?.categories||[];
  const fileField=mode==='legacy'
    ? `<label class="form-field"><span>旧分组</span><select id="legacy-group" name="group" required><option value="">选择旧分组</option>${L.legacy.map(group=>`<option value="${esc(group.key)}">${esc(group.name)} · ${group.count} 条</option>`).join('')}</select></label>`
    : `<label class="form-field"><span>${mode==='excel'?'Excel 文件':'TXT 文件'}</span><input id="ledger-import-file" type="file" accept="${mode==='excel'?'.xlsx':'.txt'}" ${mode==='excel'?'required':''}></label>`;
  openModal('导入账号名单',`
    <div class="ledger-form-grid">
      <label class="form-field"><span>来源</span><select name="import_mode">${modes.map(([value,label])=>`<option value="${value}" ${value===mode?'selected':''}>${label}</option>`).join('')}</select></label>
      ${fileField}
      <label class="form-field span-two"><span>${mode==='excel'?'统一分组（选填）':'目标分组'}</span><input name="category" list="import-categories" maxlength="48" value="${esc(mode==='legacy'?'':L.category)}" ${mode==='excel'?'':'required'}>
        <datalist id="import-categories">${groups.map(value=>`<option value="${esc(value)}">`).join('')}</datalist></label>
      ${mode==='txt'?'<label class="form-field span-two"><span>或粘贴游戏 ID（每行一个）</span><textarea name="content" rows="4" maxlength="1100000"></textarea></label>':''}
    </div>
    <p class="form-hint">预览后确认才会保存。已有账号会跳过。</p>
    <div id="ledger-import-preview"></div>`,'预览导入','import',{wide:true});
}
async function createImportPreview(fields){
  const mode=fields.get('import_mode')||'excel';
  const category=String(fields.get('category')||'').trim();
  const file=modal.querySelector('#ledger-import-file')?.files[0];
  if(mode==='excel')return request('/import-preview',{filename:file?.name,content:await fileBase64(file),category});
  if(!category)throw new Error('请选择目标分组');
  if(mode==='legacy')return request('/roster-preview',{group:fields.get('group'),category});
  const pasted=String(fields.get('content')||'').trim();
  if(file&&pasted)throw new Error('TXT 文件和粘贴名单请选择一种');
  const content=file?(await decodeTxtFile(file)).text:pasted;
  if(!content)throw new Error('请选择 TXT 文件或粘贴游戏 ID');
  return request('/roster-preview',{category,content});
}
async function openSystemPanel(action){
  const logs=action==='logs';
  const response=await fetch(logs?'/api/system/logs?lines=100':'/api/system/changelog',{cache:'no-store'});
  const result=await response.json();
  if(!response.ok||result.code!==200)throw new Error('暂时读不到系统记录');
  const content=logs?`<pre class="workbench-log">${esc(result.data.lines.join('')||'暂无运行日志')}</pre>`:
    `<ul class="ledger-history">${result.data.map(entry=>`<li><h3>${esc(entry.title)} · ${esc(entry.version)}</h3><time>${esc(entry.date)}</time>${entry.changes.map(change=>`<p>${esc(change)}</p>`).join('')}</li>`).join('')}</ul>`;
  openModal(logs?'运行日志':'更新记录',content,null,action,{wide:true});
}
function previewMarkup(data){return `<div class="ledger-preview-counts"><div><strong>${data.new_count}</strong><span>将新增</span></div><div><strong>${data.duplicate_count}</strong><span>重复 / 已存在</span></div><div><strong>${data.invalid_count}</strong><span>错误行</span></div></div><ul class="ledger-preview-list">${data.rows.map(row=>`<li><span>${esc(row.game_id||row.login_account)}</span><small>${esc(row.category)}</small></li>`).join('')}</ul>${data.new_count>30?'<p class="form-hint">仅展示前30条，确认时导入全部有效账号。</p>':''}${data.invalid_count?`<div class="ledger-preview-errors">${data.errors.slice(0,10).map(item=>`<p>${esc(item.sheet||'')} 第 ${esc(item.row)} 行：${esc(item.reason)}</p>`).join('')}<label><input type="checkbox" name="skip_invalid" required>我已确认跳过错误行，仅导入有效账号</label></div>`:''}<p class="form-hint" style="margin-top:18px">确认后写入本人台账，不覆盖已有账号。预览15分钟内有效。</p>`;}
async function fileBase64(file){if(!file||!file.name.toLowerCase().endsWith('.xlsx'))throw new Error('请选择.xlsx文件');if(file.size>5*1024*1024)throw new Error('文件最大5MB');return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(new Error('文件读取失败'));reader.readAsDataURL(file);});}
async function download(path,body,filename){const blob=await request(path,body,undefined,true),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function openExport(){openModal('导出 Excel','<p class="ledger-modal-note">导出当前分组及筛选条件下的账号记录。</p>','确认导出','export');}
async function submitModal(event){event.preventDefault();const form=event.target,kind=form.dataset.kind,fields=new FormData(form),submit=modal.querySelector('#ledger-modal-submit');submit.disabled=true;modal.querySelector('#ledger-modal-error').textContent='';
  try{
    if(kind==='status-options'){
      const options=[...modal.querySelectorAll('.status-option')].map(row=>({
        original:row.dataset.original,label:row.querySelector('input').value.trim(),
      }));
      await request('/account-status-options',{original:statusBaseline,options},'PUT');
      if(L.management_status){
        L.management_status=options.find(option=>option.original===L.management_status)?.label||'';
      }
      closeModal();
      render();
      await loadList();
      notify('账号状态选项已保存');
      return;
    }
    if(kind==='import'){
      if(!previewDraft){const data=await createImportPreview(fields);previewDraft=data;modal.querySelector('#ledger-import-preview').innerHTML=previewMarkup(data);modal.querySelectorAll('#ledger-import-file,[name=category],[name=group],[name=import_mode],[name=content]').forEach(node=>node.disabled=true);submit.textContent=`确认导入 ${data.new_count} 条`;submit.disabled=!data.new_count;return;}
      await request('/import-confirm',{preview_id:previewDraft.preview_id,skip_invalid:!!fields.get('skip_invalid')});L.owner_id=L.user.is_super?L.user.id:null;L.category='';L.q='';L.status='';L.official_status='';L.management_status='';L.trash=false;L.page=1;closeModal();render();await loadList();notify('账号已导入工作台');return;
    }
    if(kind==='password'){if(fields.get('new_password')!==fields.get('repeat_password'))throw new Error('两次新密码不一致');await request('/password',{current_password:fields.get('current_password'),new_password:fields.get('new_password')});closeModal();L.user=null;++L.seq;L.auth='login';L.data=null;L.page=1;render();notify('密码已修改，请重新登录');return;}
    if(kind==='export'){await download('/export',{owner_id:L.owner_id,category:L.category,status:L.status,official_status:L.official_status,management_status:L.management_status,q:L.q},'账号台账.xlsx');closeModal();notify('Excel已导出');return;}
    if(kind==='add'||kind==='edit'){const body=Object.fromEntries(Object.keys(fieldNames).filter(key=>fields.has(key)).map(key=>[key,String(fields.get(key))]));if(!body.game_id.trim()&&!body.login_account.trim())throw new Error('请至少填写游戏ID或登录账号');if(kind==='edit')body.version=Number(form.dataset.version);await request(kind==='add'?'/records':`/records/${form.dataset.id}`,body,kind==='add'?'POST':'PUT');L.owner_id=L.user.is_super?L.user.id:null;closeModal();render();await loadList();notify('账号已保存');return;}
    if(kind==='metadata'){await request(`/records/${form.dataset.id}/metadata`,{version:Number(form.dataset.version),asset_notes:String(fields.get('asset_notes')||''),management_status:String(fields.get('management_status')||'')},'PATCH');closeModal();await loadList();notify('资产备注与自定义状态已保存');return;}
    if(kind==='ban'){const days=fields.get('days')==='custom'?Number(fields.get('custom_days')):Number(fields.get('days'));await request(`/records/${form.dataset.id}/ban`,{start_at:fields.get('start_at'),days,version:Number(form.dataset.version)});closeModal();await loadList();notify('封禁记录已更新');return;}
    if(kind==='trash'||kind==='restore'){await request(`/records/${form.dataset.id}/${kind}`,{version:Number(form.dataset.version)});closeModal();await loadList();notify(kind==='trash'?'已移入回收站':'账号已恢复');return;}
  }catch(error){const alert=modal.querySelector('#ledger-modal-error');if(alert)alert.textContent=error.message;else notify(error.message,true);}
  finally{if(submit.isConnected)submit.disabled=kind==='import'&&previewDraft&&!previewDraft.new_count;}
}
document.addEventListener('click',event=>{const button=event.target.closest('[data-la]');if(!button||button.disabled)return;const action=button.dataset.la,row=L.data?.rows.find(item=>item.id===Number(button.dataset.id));safely(async()=>{
  if(action==='auth-tab'){L.auth=button.dataset.tab;render();return;}
  if(action==='close'){closeModal();return;}
  if(action==='logout'){await request('/logout',{});L.user=null;++L.seq;L.auth='login';L.data=null;L.users=[];L.owner_id=null;L.category='';L.q='';L.status='';L.official_status='';L.management_status='';L.trash=false;L.page=1;render();return;}
  if(action==='password'){openModal('修改登录密码',`<label class="form-field"><span>原密码</span><input name="current_password" type="password" autocomplete="current-password" required maxlength="128"></label><label class="form-field"><span>新密码</span><input name="new_password" type="password" autocomplete="new-password" required minlength="6" maxlength="128"></label><label class="form-field"><span>确认新密码</span><input name="repeat_password" type="password" autocomplete="new-password" required minlength="6" maxlength="128"></label>`,'修改并重新登录','password');return;}
  if(action==='metadata'&&row?.can_edit&&!L.trash){editMetadata(row);return;}
  if(action==='add'){openModal('新增账号',recordForm(),'保存账号','add',{wide:true});return;}
  if(action==='template'){await download('/template',undefined,'账号台账导入模板.xlsx');return;}
  if(action==='import'){openImport();return;}
  if(action==='logs'||action==='changelog'){await openSystemPanel(action);return;}
  if(action==='export'){openExport();return;}
  if(action==='status-options'){if(!L.data)throw new Error('账号状态正在读取，请稍后再试');openStatusSettings();return;}
  if(action==='add-status-option'){modal.querySelector('#status-options-list').insertAdjacentHTML('beforeend',statusOptionRow());modal.querySelector('#status-options-list .status-option:last-child input').focus();return;}
  if(action==='remove-status-option'){button.closest('.status-option').remove();return;}
  if(action==='refresh'){await loadList();return;}
  if(action==='status'){if(L.statSource==='official'){L.official_status=button.dataset.status;L.status='';}else{L.status=button.dataset.status;L.official_status='';}L.page=1;if(!L.desktop)document.querySelector('#ledger-status').value=L.status;document.querySelector('#ledger-official-status').value=L.official_status;await loadList();return;}
  if(action==='stat-source'){L.statSource=button.dataset.source;L.status='';L.official_status='';L.page=1;render();await loadList();return;}
  if(action==='sync-all'||action==='sync-record'){if(action==='sync-record'&&(!row?.can_edit||!row.game_id||L.trash))return;closeModal();await request('/sync',action==='sync-record'?{record_id:row.id}:{category:L.desktop?L.category:''});await loadList();notify(L.desktop?'检测已加入队列':'官网同步已加入队列');return;}
  if(action==='sync-cancel'){await request('/sync-cancel',{});await loadList();return;}
  if(action==='view'){L.trash=button.dataset.trash==='true';L.management_status='';L.page=1;L.status='';L.official_status='';render();await loadList();return;}
  if(action==='reset'){L.category='';L.status='';L.official_status='';L.management_status='';L.q='';L.page=1;render();await loadList();return;}
  if(action==='page'){L.page+=Number(button.dataset.step);await loadList();const region=document.querySelector('#ledger-table .table-scroll');region?.scrollIntoView({block:'start'});region?.focus({preventScroll:true});return;}
  if(!row)return;if(['edit','ban','history','trash','restore'].includes(action))closeModal();
  if(action==='edit'&&row.can_edit){await editRecord(row);return;}
  if(action==='read-account'&&L.desktop){
    const full=await request(`/records/${row.id}`);
    openModal('查看账号',`<fieldset class="account-readonly" disabled>${recordForm(full,{readonly:true})}</fieldset>`,
      null,'read-account',{wide:true});
    return;
  }
  if(action==='ban'&&row.can_edit){banRecord(row);return;}
  if(action==='detail'&&!L.desktop){await detailRecord(row);return;}
  if(action==='history'){await historyRecord(row);return;}

  if((action==='trash'||action==='restore')&&row.can_edit){openModal(action==='trash'?'移入回收站':'恢复账号',`<p class="ledger-modal-note">${esc(row.game_id||row.login_account)}${action==='trash'?'将移入回收站，后续可恢复。':'将恢复到账号列表。'}</p>`,action==='trash'?'确认移入':'确认恢复',action,{id:row.id,version:row.version});}
});});
document.addEventListener('submit',event=>{if(event.target.id==='ledger-modal-form'){submitModal(event);return;}if(event.target.id!=='ledger-auth-form')return;event.preventDefault();const form=event.target,fields=new FormData(form),submit=form.querySelector('button[type=submit]');submit.disabled=true;safely(async()=>{try{await request('/'+L.auth,{username:fields.get('username'),password:fields.get('password')});form.reset();L.owner_id=null;L.q='';L.category='';L.status='';L.official_status='';L.management_status='';L.trash=false;L.page=1;await loadUser();}catch(error){const target=document.querySelector('#auth-error');if(target)target.textContent=error.message;else throw error;}finally{if(submit.isConnected)submit.disabled=false;}});});
document.addEventListener('input',event=>{if(event.target.id==='ledger-search'){L.q=event.target.value;L.page=1;clearTimeout(searchTimer);searchTimer=setTimeout(()=>safely(loadList),300);}if(['ledger-ban-start','ledger-ban-days'].includes(event.target.id)||event.target.name==='custom_days')updateRelease();});
document.addEventListener('change',event=>{const target=event.target;if(target.matches('[data-account-status]')){safely(()=>changeAccountStatus(target));return;}if(target.name==='import_mode'){closeModal();openImport(target.value);return;}if(target.id==='legacy-group'){const field=modal.querySelector('[name=category]');field.value=L.legacy.find(group=>group.key===target.value)?.name||'';}if(target.id==='ledger-sort'){L.sort=target.value;L.page=1;safely(loadList);}if(target.id==='ledger-owner'){L.owner_id=target.value?Number(target.value):null;L.category='';L.management_status='';L.page=1;safely(loadList);}if(target.id==='ledger-category'){L.category=target.value;L.page=1;safely(loadList);}if(target.id==='ledger-management-status'){L.management_status=target.value;L.page=1;safely(loadList);}if(target.id==='ledger-status'){L.status=target.value;L.statSource='manual';L.page=1;safely(loadList);}if(target.id==='ledger-official-status'){L.official_status=target.value;L.statSource='official';L.page=1;safely(loadList);}if(target.id==='ledger-ban-days')updateRelease();});
modal.addEventListener('cancel',event=>{event.preventDefault();closeModal();});
function tick(){if(!L.user||document.hidden)return;let expired=false;for(const node of document.querySelectorAll('[data-until]')){if(!node.dataset.until)continue;node.textContent=countdown(Number(node.dataset.until),now());if(Number(node.dataset.until)<=now())expired=true;}if(expired&&!L.busy&&!modal.open&&performance.now()>L.nextExpiry){L.nextExpiry=performance.now()+10000;safely(loadList);}}
setInterval(()=>{if(L.user&&!document.hidden&&!modal.open&&!L.busy&&!document.activeElement?.matches('[data-account-status]')&&['queued','running'].includes(L.data?.sync?.job?.state))safely(loadList);},3000);
setInterval(tick,1000);setInterval(()=>{if(L.user&&!document.hidden&&!modal.open&&!L.busy&&!document.activeElement?.matches('[data-account-status]'))safely(loadList);},30000);
document.addEventListener('visibilitychange',()=>{if(L.user){renderParts();if(!document.hidden&&!modal.open)safely(loadList);}});
loadUser().catch(error=>{workspace.innerHTML='<section class="panel ledger-auth"><h1>台账暂时不可用</h1><p>请稍后刷新页面，或联系管理员检查服务。</p></section>';notify(error.message,true);});







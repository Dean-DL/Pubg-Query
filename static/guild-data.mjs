// Pure view-model helpers: counts and filters always use the current roster.
export const STATUS_FILTERS = [
  {key:'all', label:'全部账号'},
  {key:'normal', label:'正常账号'},
  {key:'temp', label:'临时封禁'},
  {key:'perm', label:'永久封禁'},
  {key:'unknown', label:'待检测 / 异常'},
];

export function statusType(value) {
  const status = String(value ?? '').trim();
  if (['✅ 正常','正常','Innocent'].includes(status)) return 'normal';
  if (['⚠️ 临时封禁','⚠ 临时封禁','临时封禁','TemporaryBan'].includes(status)) return 'temp';
  if (['❌ 永久封禁','永久封禁','PermanentBan'].includes(status)) return 'perm';
  return 'unknown';
}

export function accountRows(names = [], results = []) {
  const records = new Map(results.flatMap(group => group.account_list || []).map(row => [row.account_name, row]));
  return [...new Set(names)].map(name => ({status:'待检测',clan_name:'',survival_level:'—',rank_tier:'—',latest_match:'—',...records.get(name),account_name:name}));
}

export function statusCounts(rows) {
  const counts = {all:rows.length, normal:0, temp:0, perm:0, unknown:0};
  for (const row of rows) counts[statusType(row.status)]++;
  return counts;
}

export function filterAccounts(rows, filter = 'all', search = '') {
  const term = search.trim().toLowerCase();
  return rows.filter(row => (filter === 'all' || statusType(row.status) === filter)
    && (!term || row.account_name.toLowerCase().includes(term)));
}

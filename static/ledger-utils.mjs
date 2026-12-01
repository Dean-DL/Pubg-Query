export const escapeHTML = value => String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
export function countdown(until, now) {
  const seconds=Math.max(0,Math.ceil(Number(until)-now));
  if(!seconds)return '已到期，等待更新';
  const days=Math.floor(seconds/86400),hours=Math.floor(seconds%86400/3600),minutes=Math.floor(seconds%3600/60),rest=seconds%60;
  return `${days?days+'天 ':''}${[hours,minutes,rest].map(value=>String(value).padStart(2,'0')).join(':')}`;
}
export function chinaInput(stamp) {return new Date(stamp*1000+8*3600*1000).toISOString().slice(0,16);}
export function releasePreview(start, days) {
  if(Number(days)>=36500)return '永久封禁';
  const stamp=Date.parse(start+':00+08:00')+Number(days)*86400*1000;
  if(!Number.isFinite(stamp)||!(Number(days)>0))return '请选择开始时间和天数';
  return '预计解封：'+new Date(stamp+8*3600*1000).toISOString().slice(0,16).replace('T',' ')+'（北京时间）';
}

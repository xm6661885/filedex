const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hs=n=>{for(const u of['B','K','M','G','T']){if(n<1024||u=='T')return(u=='B'?n:n.toFixed(1))+u;n/=1024}};
const dt=t=>t?new Date(t*1000).toLocaleString('zh-CN',{hour12:false}):'-';
async function api(p,b,sig){const r=await fetch(p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{signal:sig});
 if(r.status==401){show(false);throw new Error('login')}const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
function show(a){$('#login').classList.toggle('hide',a);$('#app').classList.toggle('hide',!a);if(!a)$('#pw').focus()}
$('#lf').onsubmit=async e=>{e.preventDefault();const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:$('#pw').value})});
 if(r.ok){show(true);tab(location.hash.slice(1));$('#q').focus()}else $('#lerr').textContent=(await r.json()).error};
$('#logout').onclick=async()=>{await api('/api/logout',{});show(false)};
function tab(t){if(t=='plugins')t='config';if(t.startsWith('browse')){const g=decodeURIComponent(t.slice(7));t='browse';BR.parent=g||null}const b=document.querySelector(`#nav button[data-t="${t}"]`)||document.querySelector('#nav button');document.querySelectorAll('#nav button').forEach(x=>x.removeAttribute('aria-current'));b.setAttribute('aria-current','page');
 document.querySelectorAll('main>section').forEach(s=>s.classList.add('hide'));$('#t-'+b.dataset.t).classList.remove('hide');({status:loadStatus,config:loadConfig,files:()=>cwd?ls(cwd):roots(),agent:restoreAgent,browse:()=>browse(),organize:loadOrganize})[b.dataset.t]?.()}
document.querySelectorAll('#nav button').forEach(b=>b.onclick=()=>{history.replaceState(null,'','#'+b.dataset.t);tab(b.dataset.t)});
// search
let off=0,sac=null;const LIM=50;
function updateFilterCount(){const n=[...$('#filters').querySelectorAll('input:not([type=checkbox])')].filter(x=>x.value.trim()).length+($('#suntag').checked?1:0);$('#filter-count').textContent=n?`（已设置 ${n} 项）`:''}
$('#filters').addEventListener('input',updateFilterCount);
updateFilterCount();
function hl(s){return esc(s).replace(/\[/g,'<mark>').replace(/\]/g,'</mark>')}
const CAP=1001;
const IMAGE_EXTS=new Set(['.jpg','.jpeg','.png','.webp','.gif','.bmp','.tif','.tiff','.heic','.heif','.avif']);
const THUMB_EXTS=new Set([...IMAGE_EXTS,'.mp4','.mov','.m4v','.mkv','.avi','.flv','.webm','.wmv','.ts','.mts','.3gp']);
// tags: chips are clickable -> browse that virtual folder
const srcLabel=s=>s=='manual'?'手动':s=='import'?'导入时':s=='llm'?'AI 建议':s.startsWith('rule:')?'规则 '+s.slice(5):s;
const tagChips=(ts,cls='')=>ts?.length?`<div class="tags ${cls}">${ts.map(t=>{const n=t.tag||t;const src=t.sources||[];
 return `<button type="button" class="tg${src.length&&!src.includes('manual')?' auto':''}" data-tag="${esc(n)}" title="${esc(src.map(srcLabel).join('，'))}">${esc(n)}</button>`}).join('')}</div>`:'';
document.addEventListener('click',e=>{const b=e.target.closest('button[data-tag]');if(!b||b.closest('.tagedit'))return;e.stopPropagation();closeDlg();browseTo(b.dataset.tag)},true);
function terms(q){const o=[];q.replace(/"([^"]*)"?|(\S+)/g,(_,a,b)=>{const t=a??b;if(t)o.push(t)});return o}
function hlT(s,ts){s=String(s??'');if(!ts.length)return esc(s);const l=s.toLowerCase(),m=new Array(s.length).fill(0);
 for(const t of ts){const x=t.toLowerCase();let j=l.indexOf(x);while(j>=0){m.fill(1,j,j+x.length);j=l.indexOf(x,j+x.length)}}
 let o='',on=0;for(let i=0;i<s.length;i++){if(m[i]!=on){o+=m[i]?'<mark>':'</mark>';on=m[i]}o+=esc(s[i])}return o+(on?'</mark>':'')}
function resultCard(r,ts=[],i=0){return `<div class="res" style="animation-delay:${Math.min(i,15)*25}ms"><div class="res-body"><div class="res-main"><a data-id="${r.id}" tabindex="0">${hlT(r.path,ts)}</a>
 <div class="meta">${hs(r.size)} · ${dt(r.mtime)} · ${esc(r.plugin||'仅元数据')}${r.status=='manual'?' · <span class="st manual">手动</span>':''}</div>${r.snip&&r.snip.replace(/[…\[\]\s]/g,'')?`<div class="snip">${hl(r.snip)}</div>`:''}${tagChips(r.tags)}${acts(r.id,r.path)}</div>${THUMB_EXTS.has(r.ext?.toLowerCase())?`<img class="res-preview" src="/api/thumb?id=${r.id}" alt="${esc(r.name)} 预览" loading="lazy">`:''}</div></div>`}
function pager(total){const n=Math.ceil(total/LIM),cur=off/LIM+1;if(n<=1)return'';
 const a=Math.max(1,Math.min(cur-4,n-9)),z=Math.min(n,a+9);let h='';
 const b=(p,t,c)=>`<button class="s pg"${c?' aria-current="page" disabled':''} data-pg="${p}">${t}</button>`;
 if(cur>1)h+=b(cur-1,'上一页');for(let p=a;p<=z;p++)h+=b(p,p,p==cur);if(cur<n)h+=b(cur+1,'下一页');
 return h+(total>=CAP?`<span class="meta">（超过 ${CAP-1} 条，请缩小范围）</span>`:'')}
function searchParams(){const p=new URLSearchParams();if($('#fast').checked)p.set('fast','1');
 for(const k of['q','field','sort','ext','under','after','before','min_size','max_size']){const v=$('#'+k).value.trim();if(v)p.set(k,v)}
 for(const t of tagList($('#stag').value))p.append('tag',t);for(const t of tagList($('#sntag').value))p.append('not_tag',t);
 if($('#suntag').checked)p.set('tagged','0');return p}
const tagList=v=>v.split(/[,，\n]/).map(x=>x.trim()).filter(Boolean);
function searchFilters(){const p=searchParams(),f={};for(const[k,v]of p){if(k=='q'||k=='sort')continue;if(k=='tag'||k=='not_tag')(f[k]??=[]).push(v);else f[k]=v}return f}
async function doSearch(keep){if(!keep)off=0;const p=searchParams();p.set('limit',LIM);p.set('offset',off);p.set('count',CAP);
 const box=$('#results');sac?.abort();const ac=sac=new AbortController();
 {box.innerHTML='<span class="meta"><span class="spin"></span>搜索中… </span><button class="s" id="cancel">取消</button>';$('#cancel').onclick=()=>ac.abort()}
 try{const t0=performance.now();const res=await api('/api/search?'+p,null,ac.signal),rows=res.rows,ts=terms($('#q').value);const ms=Math.round(performance.now()-t0);
  const html=rows.map((r,i)=>resultCard(r,ts,i)).join('');
  box.innerHTML=(rows.length?`<div class="row"><span class="meta grow">${res.total>=CAP?(CAP-1)+'+':res.total} 条 · 第 ${off/LIM+1} 页 · ${ms} ms</span><button class="s" type="button" id="bulktag">给全部结果打标签</button></div>`:'<span class="meta">没有结果</span>')+html;
  $('#bulktag')?.addEventListener('click',()=>bulkTag($('#q').value,searchFilters(),res.total));
  $('#more').innerHTML=pager(res.total);$('#more').querySelectorAll('[data-pg]').forEach(x=>x.onclick=()=>{off=(x.dataset.pg-1)*LIM;doSearch(true);$('#sf').scrollIntoView()});
 }catch(e){if(e.name=='AbortError'){if(sac===ac)box.innerHTML='<span class="meta">已取消</span>'}else if(e.message!='login')box.innerHTML=`<span class="err">${esc(e.message)}</span>`}
 finally{if(sac===ac)sac=null}}
$('#sf').onsubmit=e=>{e.preventDefault();doSearch()};
$('#results').addEventListener('click',e=>{const a=e.target.closest('a[data-id]');if(a)openDoc(a.dataset.id)});
const acts=(id,path)=>`<div class="acts"><a class="s" href="/api/file?path=${encodeURIComponent(path)}" download>下载</a><button class="s" type="button" data-act="prop" data-path="${esc(path)}">属性</button><button class="s" type="button" data-act="edit" data-path="${esc(path)}">手动编辑</button><button class="s" type="button" data-act="idx" data-path="${esc(path)}">立即索引</button></div>`;
document.addEventListener('click',async e=>{const b=e.target.closest('button[data-act]');if(!b)return;const p=b.dataset.path;
 if(b.dataset.act=='prop')openDoc(null,p);else if(b.dataset.act=='edit')openDoc(null,p,true);
 else if(b.dataset.act=='idx'){const t=b.textContent;b.disabled=true;b.innerHTML='<span class="spin"></span>索引中';try{const r=await api('/api/index_file',{path:p});b.textContent='完成：'+r.status;if(!$('#t-files').classList.contains('hide'))ls(cwd)}catch(x){b.textContent=t;alert(x.message)}finally{b.disabled=false}}});
$('#results').addEventListener('keydown',e=>{if(e.key=='Enter'){const a=e.target.closest('a[data-id]');if(a)openDoc(a.dataset.id)}});
let DP=null;
async function openDoc(id,path,edit){let r;$('#dmsg').textContent='';
 try{r=await api('/api/show?'+(id?'id='+id:'path='+encodeURIComponent(path)))}catch(e){if(e.message=='login')return;r=null;if(!path){alert(e.message);return}}
 DP=r?r.path:path;$('#dt').textContent=DP;
 const keys=['id','path','origin','category','name','ext','size','mtime','ctime','plugin','status','error','indexed_at','body_chars','exists'];
 $('#dm').innerHTML=r?'<table>'+keys.filter(k=>k in r).map(k=>{let v=r[k];if(['mtime','ctime','indexed_at'].includes(k))v=v?dt(v)+' ('+v+')':'-';else if(k=='size')v=hs(v)+' ('+v+' B)';
  return `<tr><th>${k}</th><td style="font-family:ui-monospace,monospace">${k=='status'?`<span class="st ${esc(v)}">${esc(v)}</span>`:esc(v??'-')}</td></tr>`}).join('')+'</table>':'<p class="meta">该文件尚未被索引；可以“立即索引”或直接手动编辑创建记录。</p>';
 $('#dbv').textContent=r?.body||'(无内容)';$('#db').value=r?.body||'';
 $('#dact').innerHTML=`<a class="s" style="padding:7px 12px" href="/api/file?path=${encodeURIComponent(DP)}" download>下载</a><a class="s" style="padding:7px 12px" href="/api/file?path=${encodeURIComponent(DP)}&inline=1" target="_blank" rel="noopener">打开</a><button class="s" id="dedit">手动编辑</button><button class="s" id="didx">立即索引</button>`;
 renderDocTags(r);
 $('#dedit').onclick=()=>setEdit(true);$('#didx').onclick=async()=>{$('#dmsg').innerHTML='<span class="spin"></span>索引中…';try{await api('/api/index_file',{path:DP});await openDoc(null,DP);$('#dmsg').textContent='已重新索引'}catch(e){$('#dmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
 setEdit(!!edit);$('#dlg').classList.remove('hide');(edit?$('#db'):$('#dclose')).focus()}
function setEdit(on){$('#db').classList.toggle('hide',!on);$('#dbv').classList.toggle('hide',on);
 if(on&&!$('#dsave')){$('#dact').insertAdjacentHTML('beforeend','<button class="p" id="dsave">保存编辑</button><button class="s" id="dcancel">取消</button>');
  $('#dcancel').onclick=()=>{$('#db').value=$('#dbv').textContent=='(无内容)'?'':$('#dbv').textContent;setEdit(false)};
  $('#dsave').onclick=async()=>{try{const r=await api('/api/edit',{path:DP,body:$('#db').value});await openDoc(null,DP);$('#dmsg').textContent=r.unchanged?'内容未修改，未标记为手动':'已保存为手动记录';if(!$('#t-files').classList.contains('hide'))ls(cwd)}catch(e){$('#dmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}}}
 if(!on){$('#dsave')?.remove();$('#dcancel')?.remove()}else $('#db').focus()}
function closeDlg(){$('#dlg').classList.add('hide')}
// files
let cwd=null,cpar=null;
async function roots(){cwd=null;cpar=null;$('#fcwd').textContent='已配置的索引目录';$('#fup').disabled=true;
 const rs=(await api('/api/roots')).roots;$('#fl').innerHTML=rs.map(r=>`<div class="fe"><button class="nm" data-dir="${esc(r.path)}">📁 ${esc(r.path)}</button>${r.exists?'':'<span class="st error">不存在</span>'}</div>`).join('')||'<span class="meta">未配置</span>'}
async function ls(d){try{const r=await api('/api/ls?path='+encodeURIComponent(d));cwd=r.path;cpar=r.parent;$('#fcwd').textContent=r.path;$('#fup').disabled=false;
 $('#fl').innerHTML=(r.entries.map(e=>e.is_dir?`<div class="fe"><button class="nm" data-dir="${esc(e.path)}">📁 ${esc(e.name)}</button><span class="meta">${dt(e.mtime)}</span></div>`:
  `<div class="fe"><button class="nm" data-act="prop" data-path="${esc(e.path)}">${esc(e.name)}</button><span class="meta">${hs(e.size)} · ${dt(e.mtime)}</span><span class="st ${esc(e.status||'')}">${e.id?esc(e.status)+(e.plugin?' · '+esc(e.plugin):''):'未索引'}</span>${tagChips(e.tags,'w100')}${acts(e.id,e.path).replace('<div class="acts">','<div class="acts" style="width:100%">')}</div>`).join('')||'<span class="meta">空目录</span>')+(r.total>r.entries.length?`<p class="meta">仅显示前 ${r.entries.length} / ${r.total} 项</p>`:'')}
 catch(e){if(e.message!='login')$('#fl').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
$('#fl').addEventListener('click',e=>{const b=e.target.closest('[data-dir]');if(b)ls(b.dataset.dir)});
$('#fup').onclick=()=>cpar?ls(cpar):roots();$('#froots').onclick=roots;
$('#dclose').onclick=closeDlg;$('#dlg').onclick=e=>{if(e.target.id=='dlg')closeDlg()};document.addEventListener('keydown',e=>{if(e.key=='Escape')closeDlg()});
// Agent: each question gets its own scrollable process and answer in one conversation.
let agentRun=0,agentAbort=null,agentSession=null,agentFileOff=0,agentFileTotal=0,agentTurn=null,agentRestored=false;
const AGENT_PAGE=30;
const agentHeader=document.querySelector('header');
new ResizeObserver(()=>document.documentElement.style.setProperty('--header-h',agentHeader.offsetHeight+'px')).observe(agentHeader);
function agentTab(which){document.querySelectorAll('[data-agent-tab]').forEach(b=>b.setAttribute('aria-current',b.dataset.agentTab==which?'page':'false'));
 $('#agent-chat').classList.toggle('hide',which!='chat');$('#agent-files').classList.toggle('hide',which!='files');if(which=='files')loadAgentFiles()}
document.querySelectorAll('[data-agent-tab]').forEach(b=>b.onclick=()=>agentTab(b.dataset.agentTab));
function agentBusy(on){$('#agent-go').disabled=on;$('#agent-stop').classList.toggle('hide',!on);agentTurn?.draft.classList.toggle('live',on)}
function agentStatus(t,spin=false){agentTurn.status.innerHTML=(spin?'<span class="spin"></span>':'<span class="dot"></span>')+esc(t);agentTurn.process.querySelector('summary').textContent='查询过程 · '+t}
function agentCount(n){agentFileTotal=n;$('#agent-count').textContent=n}
function newAgentTurn(question){$('#agent-feed .agent-empty')?.remove();const root=document.createElement('article');root.className='card agent-turn';
 root.innerHTML='<div class="agent-user"><b>你</b><div class="agent-user-text"></div></div><details class="agent-process" open><summary>查询过程 · 连接模型</summary><div class="agent-process-scroll"><div class="agent-status"></div><div class="agent-steps"></div><div class="agent-draft live"></div></div></details><div class="agent-answer"></div>';
 root.querySelector('.agent-user-text').textContent=question;$('#agent-feed').append(root);
 return {root,process:root.querySelector('.agent-process'),scroll:root.querySelector('.agent-process-scroll'),status:root.querySelector('.agent-status'),
  steps:root.querySelector('.agent-steps'),draft:root.querySelector('.agent-draft'),answer:root.querySelector('.agent-answer'),step:null,reason:null}}
async function restoreAgent(){if(agentRestored)return;agentRestored=true;const sid=sessionStorage.getItem('filedex_agent_session');if(!sid)return;
 try{const snapshot=await api('/api/agent/session?session='+encodeURIComponent(sid));if(agentRun||$('#agent-feed .agent-turn'))return;
  agentSession=sid;agentCount(snapshot.files_total);const cards=Object.fromEntries(snapshot.cards.map(r=>[r.id,r]));
  for(let i=0;i<snapshot.history.length-1;i+=2){const q=snapshot.history[i],a=snapshot.history[i+1];if(q.role!='user'||a.role!='assistant')continue;
   const turn=newAgentTurn(q.content);turn.process.remove();turn.answer.innerHTML='<h3>回答</h3>'+renderAgentMarkdown(a.content,cards)}
  agentTurn=null;
 }catch(e){sessionStorage.removeItem('filedex_agent_session')}}
function agentFollow(){const sc=agentTurn?.scroll;if(sc&&agentTurn.process.open)sc.scrollTop=sc.scrollHeight}
function agentEvent(ev){
 if(ev.type=='session'){agentSession=ev.id;sessionStorage.setItem('filedex_agent_session',ev.id);return}
 if(ev.type=='stage'){agentStatus(ev.text,true);agentTurn.step=null;agentTurn.reason=null;agentFollow();return}
 if(ev.type=='reasoning'){
  if(!agentTurn.reason){const d=document.createElement('details');d.className='agent-reason';d.open=true;d.innerHTML='<summary>模型推理</summary><pre></pre>';agentTurn.steps.append(d);agentTurn.reason=d.querySelector('pre')}
  if(agentTurn.reason.textContent.length<100000)agentTurn.reason.textContent+=ev.text;
  agentFollow();return}
 if(ev.type=='token'){agentTurn.draft.textContent+=ev.text;agentFollow();return}
 if(ev.type=='tool_start'){
  if(agentTurn.draft.textContent.trim()){const note=document.createElement('div');note.className='agent-step';note.innerHTML='<div class="agent-step-head">模型说明</div><div class="agent-note"></div>';note.querySelector('.agent-note').textContent=agentTurn.draft.textContent;agentTurn.steps.append(note);agentTurn.draft.textContent=''}
  const el=document.createElement('div');el.className='agent-step running';
  el.innerHTML='<div class="agent-step-head"></div><pre></pre><div class="meta"><span class="spin"></span>执行中…</div>';
  el.querySelector('.agent-step-head').textContent=ev.name=='sql_query'?'查询索引':'读取文件';
  el.querySelector('pre').textContent=ev.name=='sql_query'?String(ev.args.sql||''):JSON.stringify(ev.args,null,2);
  agentTurn.steps.append(el);agentTurn.step=el;agentStatus('执行 '+ev.name,true);agentFollow();return}
 if(ev.type=='tool_result'){
  if(agentTurn.step){agentTurn.step.classList.remove('running');const note=agentTurn.step.querySelector('.meta');note.textContent=ev.summary;note.classList.toggle('err',!!ev.error);
   if(ev.sample?.length){const d=document.createElement('details');d.innerHTML='<summary>查看前 3 行</summary><pre></pre>';d.querySelector('pre').textContent=JSON.stringify(ev.sample,null,2);agentTurn.step.append(d)}}
  if(Number.isInteger(ev.files_total)){agentCount(ev.files_total);if(!$('#agent-files').classList.contains('hide'))loadAgentFiles()}
  agentStatus('继续分析结果',true);agentFollow();return}
 if(ev.type=='done'){
  agentCount(ev.files_total);agentTurn.draft.textContent='';agentTurn.draft.classList.remove('live');
  agentTurn.answer.innerHTML='<h3>回答</h3>'+renderAgentMarkdown(ev.answer,Object.fromEntries(ev.cards.map(r=>[r.id,r])));
  agentStatus('完成');agentTurn.process.open=false;if(!$('#agent-files').classList.contains('hide'))loadAgentFiles();return}
 if(ev.type=='cancelled'){agentStatus('已停止');agentTurn.process.open=false;return}
 if(ev.type=='error')throw new Error(ev.message||'Agent 出错')
}
function agentInline(raw){const slots=[];let s=esc(raw).replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,(_,label,url)=>{const i=slots.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`)-1;return `\u0001${i}\u0002`});
 s=s.replace(/`([^`]+)`/g,'<code>$1</code>').replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/\*([^*]+)\*/g,'<em>$1</em>');return s.replace(/\u0001(\d+)\u0002/g,(_,i)=>slots[+i])}
function agentFileLine(line,cards){let out='',last=0,found=false;const rx=/\[\[file:(\d+)\]\]/g;let m;
 while((m=rx.exec(line))){if((line.slice(0,m.index).match(/`/g)||[]).length%2)continue;
  const before=line.slice(last,m.index).trim();if(before)out+=`<p>${agentInline(before)}</p>`;
  const card=cards[+m[1]];out+=card?resultCard(card):`<p>${esc(m[0])}</p>`;
  last=rx.lastIndex;found=true}
 if(!found)return null;const after=line.slice(last).trim();if(after)out+=`<p>${agentInline(after)}</p>`;return out}
function renderAgentMarkdown(md,cards){let html='',code=false,list=false;
 for(const line of md.split(/\r?\n/)){
  if(/^\s*```/.test(line)){if(list){html+='</ul>';list=false}html+=code?'</code></pre>':'<pre><code>';code=!code;continue}
  if(code){html+=esc(line)+'\n';continue}
  const fileHtml=agentFileLine(line,cards);
  if(fileHtml!==null){if(list){html+='</ul>';list=false}html+=fileHtml;continue}
  const bullet=line.match(/^\s*[-*]\s+(.+)$/);
  if(bullet){if(!list){html+='<ul>';list=true}html+='<li>'+agentInline(bullet[1])+'</li>';continue}
  if(list){html+='</ul>';list=false}
  if(!line.trim())continue;
  const heading=line.match(/^(#{1,3})\s+(.+)$/);html+=heading?`<h${heading[1].length}>${agentInline(heading[2])}</h${heading[1].length}>`:`<p>${agentInline(line)}</p>`
 }
 if(list)html+='</ul>';if(code)html+='</code></pre>';return html}
async function loadAgentFiles(){if(!agentSession){$('#agent-file-list').innerHTML='<div class="agent-empty">查询到的文件会显示在这里。</div>';return}
 const sid=agentSession,off=agentFileOff;$('#agent-file-list').innerHTML='<span class="meta"><span class="spin"></span>加载文件…</span>';
 try{const r=await api('/api/agent/files?'+new URLSearchParams({session:sid,offset:off,limit:AGENT_PAGE}));if(sid!=agentSession||off!=agentFileOff)return;
  agentCount(r.total);$('#agent-file-list').innerHTML=r.rows.length?`<div class="meta">共 ${r.total} 个 · 第 ${Math.floor(off/AGENT_PAGE)+1} 页</div>`+r.rows.map((x,i)=>resultCard(x,[],i)).join(''):'<div class="agent-empty">还没有找到文件。</div>';
  $('#agent-file-pages').innerHTML=r.total>AGENT_PAGE?`<button class="s" id="agent-prev" ${off?'':'disabled'}>上一页</button><span class="meta">${Math.floor(off/AGENT_PAGE)+1} / ${Math.ceil(r.total/AGENT_PAGE)}</span><button class="s" id="agent-next" ${off+AGENT_PAGE<r.total?'':'disabled'}>下一页</button>`:'';
  $('#agent-prev')?.addEventListener('click',()=>{agentFileOff-=AGENT_PAGE;loadAgentFiles()});$('#agent-next')?.addEventListener('click',()=>{agentFileOff+=AGENT_PAGE;loadAgentFiles()})
 }catch(e){if(sid==agentSession)$('#agent-file-list').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
$('#agent-form').onsubmit=async e=>{e.preventDefault();const question=$('#agent-q').value.trim();if(!question)return;
 if(agentAbort)return;const run=++agentRun,ac=agentAbort=new AbortController(),sid=agentSession;agentTab('chat');
 agentTurn=newAgentTurn(question);$('#agent-q').value='';agentStatus('连接模型',true);agentBusy(true);
 requestAnimationFrame(()=>agentTurn?.root.scrollIntoView({block:'end',behavior:'smooth'}));
 try{const resp=await fetch('/api/agent/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,session:sid}),signal:ac.signal});
  if(resp.status==401){show(false);throw new Error('login')}if(!resp.ok){const j=await resp.json();throw new Error(j.error||String(resp.status))}
  const reader=resp.body.getReader(),decoder=new TextDecoder();let buf='',done=false;
  while(true){const chunk=await reader.read();if(chunk.done)break;buf+=decoder.decode(chunk.value,{stream:true});let end;
   while((end=buf.indexOf('\n'))>=0){const line=buf.slice(0,end);buf=buf.slice(end+1);if(!line.trim())continue;if(run!=agentRun)return;
    const ev=JSON.parse(line);agentEvent(ev);if(ev.type=='done'||ev.type=='cancelled')done=true}}
  if(!done)throw new Error('连接提前结束');
 }catch(err){if(run==agentRun){agentStatus(err.name=='AbortError'?'已停止':err.message=='login'?'登录已过期':'出错');agentTurn.process.open=false;
   if(err.name!='AbortError'&&err.message!='login')agentTurn.answer.innerHTML=`<p class="err">${esc(err.message)}</p>`}}
 finally{if(run==agentRun){agentBusy(false);agentAbort=null}}};
$('#agent-stop').onclick=()=>{if(agentSession)api('/api/agent/cancel',{session:agentSession}).catch(()=>{});agentAbort?.abort()};
$('#agent-clear').onclick=()=>{const sid=agentSession;agentRun++;agentAbort?.abort();agentAbort=null;agentSession=null;agentTurn=null;agentFileOff=0;agentCount(0);agentBusy(false);sessionStorage.removeItem('filedex_agent_session');
 $('#agent-q').value='';$('#agent-feed').innerHTML='<div class="card agent-empty">输入问题后，Agent 会查询索引并展示调用过程。</div>';
 $('#agent-file-list').innerHTML='<div class="agent-empty">查询到的文件会显示在这里。</div>';$('#agent-file-pages').innerHTML='';agentTab('chat');
 if(sid)api('/api/agent/clear',{session:sid}).catch(()=>{})};
$('#t-agent').addEventListener('click',e=>{const a=e.target.closest('a[data-id]');if(a)openDoc(a.dataset.id)});
$('#t-agent').addEventListener('keydown',e=>{if(e.key=='Enter'){const a=e.target.closest('a[data-id]');if(a)openDoc(a.dataset.id)}});
const fv=v=>v&&typeof v=='object'?JSON.stringify(v):String(v);
const chips=o=>{const e=Object.entries(o||{});return e.length?'<div class="chips">'+e.map(([k,v])=>`<span class="chip"><i>${esc(k||'-')}</i><b>${esc(fv(v))}</b></span>`).join('')+'</div>':'<span class="meta">-</span>'};
const kv=o=>{const e=Object.entries(o||{});return e.length?'<dl class="kv">'+e.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(fv(v))||'""'}</dd>`).join('')+'</dl>':'<span class="meta">-</span>'};
// status
function setH(q,h){const e=$(q);if(e._h!==h){e._h=h;e.innerHTML=h}}
let lgS=0,lgT;async function loadLog(){clearTimeout(lgT);try{const r=await api('/api/log?since='+lgS);const c=$('#con');
 if(r.seq<lgS){lgS=0;c.textContent=''}
 r.lines=r.lines.filter(l=>l[0]>lgS);if(r.lines.length){const atB=c.scrollHeight-c.scrollTop-c.clientHeight<20;
  c.append(r.lines.map(([n,t,m])=>new Date(t*1000).toLocaleTimeString()+'  '+m).join('\n')+'\n');lgS=r.seq;
  while(c.childNodes.length>500)c.firstChild.remove();if(atB)c.scrollTop=c.scrollHeight}}catch(e){}
 if(!$('#t-status').classList.contains('hide'))lgT=setTimeout(loadLog,1500)}
let stT;async function loadStatus(){loadLog();clearTimeout(stT);try{const s=await api('/api/status');let sum='';try{sum=chips(JSON.parse(s.last_scan_summary))}catch{sum=esc(s.last_scan_summary||'')}
 setH('#st',`<table><tr><th>运行中</th><td>${s.running?'<span class="dot on"></span>是（'+esc(s.scan_state)+'）':'<span class="dot"></span>否'}</td></tr><tr><th>文件数</th><td>${s.files}（目录 ${s.dirs}，手动编辑 ${s.manual||0}）</td></tr>
 <tr><th>总大小</th><td>${hs(s.total_size)}</td></tr><tr><th>数据库</th><td>${hs(s.db_bytes)}</td></tr>
 <tr><th>状态分布</th><td>${chips(s.by_status)}</td></tr><tr><th>插件分布</th><td>${chips(Object.fromEntries(Object.entries(s.by_plugin||{}).map(([k,v])=>[k=='-'?'无插件（仅元数据）':k,v])))}</td></tr>
 <tr><th>上次扫描</th><td>${dt(+s.last_scan_start)} → ${dt(+s.last_scan_end)}<div style="margin-top:6px">${sum}</div></td></tr>
 <tr><th>下次定时索引</th><td>${s.running?'进行中':s.next_scan?dt(s.next_scan)+(s.next_scan-Date.now()/1000<60?'（即将开始）':''):'定时扫描已关闭'}${s.scan_interval_minutes?`<span class="meta">（每 ${esc(s.scan_interval_minutes)} 分钟）</span>`:''}</td></tr>
 ${s.last_error?`<tr><th>错误</th><td class="err">${esc(s.last_error)}</td></tr>`:''}</table>`);
 const er=await api('/api/errors');setH('#errs',er.length?'<table>'+er.map(r=>`<tr><td>${esc(r.path)}</td><td>${esc(r.plugin)}</td><td class="err">${esc(r.error)}</td></tr>`).join('')+'</table>':'<span class="meta">无</span>');
 const sk=await api('/api/skipped');setH('#skip-exts',chips(Object.fromEntries(sk.extensions.map(r=>[r.ext||'无扩展名',r.count]))));
 setH('#skipped',sk.files.length?'<table><tr><th>文件</th><th>扩展名</th></tr>'+sk.files.map(r=>`<tr><td>${esc(r.path)}</td><td>${esc(r.ext||'无扩展名')}</td></tr>`).join('')+'</table>':'<span class="meta">无</span>');
 clearTimeout(stT);if(!$('#t-status').classList.contains('hide'))stT=setTimeout(loadStatus,5000)}catch(e){}}
$('#reidx').onclick=async()=>{await api('/api/reindex',{});setTimeout(loadStatus,1500)};
$('#retry').onclick=async()=>{await api('/api/reindex',{retry_errors:true});setTimeout(loadStatus,1500)};
$('#stop').onclick=async()=>{await api('/api/stop',{});$('#smsg').textContent='已请求停止';setTimeout(loadStatus,1500)};
$('#clear').onclick=async()=>{if(!confirm('确定清除全部索引数据？配置保留，需重新扫描。'))return;const b=$('#clear');b.disabled=true;$('#smsg').innerHTML='<span class="spin"></span>正在清除…';try{await api('/api/clear',{});$('#smsg').textContent='已清除';loadStatus()}catch(e){$('#smsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}finally{b.disabled=false}};
$('#refresh').onclick=()=>{$('#smsg').textContent='';loadStatus()};
// config
async function loadConfig(){await loadPlugins();const c=PC;$('#raw').value=JSON.stringify(c,null,2);$('#roots').value=c.roots.join('\n');
 $('#exclude').value=c.exclude.join('\n');$('#conc').value=c.concurrency;$('#intv').value=c.scan_interval_minutes;
 $('#agent-reasoning').value=c.agent?.reasoning_effort||'';$('#agent-tokens').value=c.agent?.max_output_tokens||3000;
 $('#agent-temperature').value=c.agent?.temperature??'';
 $('#agent-extra').value=JSON.stringify(c.agent?.extra_body||{},null,2);$('#cmsg').textContent='';
 renderProviders(c);const L=c.library||{};$('#lroot').value=L.root||'';$('#lauto').checked=!!L.auto_organize;$('#lsettle').value=L.settle_minutes??10;
 $('#lcats').value=JSON.stringify(L.categories||[],null,1);$('#vdir').value=c.views?.dir||'';$('#vauto').checked=!!c.views?.auto;loadTokens()}
// LLM providers: one list, every model user picks a provider (+ optional model override)
const PROV_FIELDS=[['base_url','Base URL（含 /v1）','https://api.example.com/v1'],['api_key','API Key',''],['model','默认模型',''],
 ['token_limit_param','上限参数名','max_tokens'],['timeout','超时秒',120],['retries','重试次数',3]];
function provCard(name,p){return `<div class="card prov" data-prov="${esc(name)}"><div class="row"><input class="pname" value="${esc(name)}" aria-label="服务名" style="font-weight:600;width:10em">
 <span class="grow"></span><button class="s ptest" type="button">测试</button><button class="s pdel" type="button">删除</button><span class="meta pmsg"></span></div>
 <div class="pg2">${PROV_FIELDS.map(([k,l,ph])=>`<label>${l}<input data-pk="${k}" ${k=='api_key'?'type="password" autocomplete="off"':''} ${typeof ph=='number'?'type="number"':''} value="${esc(p[k]??'')}" placeholder="${esc(ph)}"></label>`).join('')}
 <label>额外请求参数 JSON<input data-pk="extra_body" value="${esc(JSON.stringify(p.extra_body||{}))}"></label></div></div>`}
function renderProviders(c){const ps=c.llm?.providers||{};$('#provs').innerHTML=Object.entries(ps).map(([n,p])=>provCard(n,p)).join('');provSelects(c)}
function provNames(){return [...document.querySelectorAll('#provs .prov .pname')].map(x=>x.value.trim()).filter(Boolean)}
function provSelects(c){const names=provNames(),def=c.llm?.default;
 $('#pdef').innerHTML=names.map(n=>`<option ${n==def?'selected':''}>${esc(n)}</option>`).join('');
 const users=[['agent','Agent',c.agent],['suggest','标签建议',c.suggest],...PS.filter(p=>p.llm).map(p=>['plugin:'+p.name,'插件 '+p.name,c.plugins?.[p.name]])];
 $('#pusers').innerHTML=users.map(([k,l,u])=>`<label class="er"><span>${esc(l)}</span><select data-user="${esc(k)}"><option value="">（默认）</option>${names.map(n=>`<option ${u?.provider==n?'selected':''}>${esc(n)}</option>`).join('')}</select>
  <input data-umodel="${esc(k)}" placeholder="模型（可选）" value="${esc(u?.model||'')}" style="width:9em"></label>`).join('')}
function collectProviders(c){const ps={};document.querySelectorAll('#provs .prov').forEach(el=>{const n=el.querySelector('.pname').value.trim();if(!n)return;
  const p={};el.querySelectorAll('[data-pk]').forEach(x=>{const k=x.dataset.pk;p[k]=k=='extra_body'?JSON.parse(x.value||'{}'):x.type=='number'?+x.value:x.value.trim()});
  if(el.dataset.prov&&el.dataset.prov!=n)p._from=el.dataset.prov;ps[n]=p});  // renamed: server keeps the stored key
 c.llm={default:$('#pdef').value||Object.keys(ps)[0]||'default',providers:ps};
 document.querySelectorAll('[data-user]').forEach(x=>{const k=x.dataset.user,m=document.querySelector(`[data-umodel="${k}"]`).value.trim();
  const tgt=k.startsWith('plugin:')?(c.plugins[k.slice(7)]??={}):(c[k]??={});tgt.provider=x.value;tgt.model=m})}
$('#padd').onclick=()=>{let n='provider',i=2;while(provNames().includes(n))n='provider'+i++;$('#provs').insertAdjacentHTML('beforeend',provCard(n,{token_limit_param:'max_tokens',timeout:120,retries:3}));provSelects({...PC,llm:{default:$('#pdef').value}})};
$('#provs').addEventListener('click',async e=>{const el=e.target.closest('.prov');if(!el)return;
 if(e.target.closest('.pdel')){if(confirm('删除这个服务？使用它的地方会回到默认服务。')){el.remove();provSelects({...PC,llm:{default:$('#pdef').value}})}}
 if(e.target.closest('.ptest')){const m=el.querySelector('.pmsg');m.innerHTML='<span class="spin"></span>先保存再测试…';
  try{await $('#save').onclick();const r=await api('/api/llm/test',{provider:el.querySelector('.pname').value.trim()});m.textContent=r.ok?`可用 · ${r.model} · ${r.seconds}s`:'失败：'+r.error}catch(x){m.textContent=x.message}}});
$('#provs').addEventListener('change',e=>{if(e.target.classList.contains('pname'))provSelects({...PC,llm:{default:$('#pdef').value}})});
// API tokens
async function loadTokens(){try{const ts=await api('/api/tokens');$('#toks').innerHTML=ts.length?'<table><tr><th>名称</th><th>ID</th><th>创建</th><th>最近使用</th><th></th></tr>'+ts.map(t=>`<tr><td>${esc(t.name)}</td><td><code>${esc(t.id)}</code></td><td>${dt(t.created)}</td><td>${dt(t.last_used)}</td><td><button class="s" data-revoke="${esc(t.id)}">撤销</button></td></tr>`).join('')+'</table>':'<span class="meta">暂无</span>'}catch(e){$('#toks').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
$('#tokadd').onclick=async()=>{const r=await api('/api/tokens/create',{name:$('#tokname').value});$('#toknew').classList.remove('hide');$('#toknew').textContent=`${r.token}\n（只显示这一次，请立即保存）`;$('#tokname').value='';loadTokens()};
$('#toks').addEventListener('click',async e=>{const b=e.target.closest('[data-revoke]');if(b&&confirm('撤销后使用该 token 的客户端将无法访问'))await api('/api/tokens/revoke',{id:b.dataset.revoke}).then(loadTokens)});
// plugins
let PS=[],PC=null;
function optInput(pn,k,d,v,sec){const id=`o-${pn}-${k}`,a=`data-p="${esc(pn)}" data-k="${esc(k)}" id="${esc(id)}"`;
 if(typeof d=='boolean')return `<label><input type="checkbox" ${a} data-t="b" ${v?'checked':''}> ${esc(k)}</label>`;
 const l=`<label for="${esc(id)}">${esc(k)}</label>`;
 if(typeof d=='number')return l+`<input type="number" step="any" ${a} data-t="n" value="${esc(v)}">`;
 if(d&&typeof d=='object')return l+`<textarea rows="3" ${a} data-t="j">${esc(JSON.stringify(v))}</textarea>`;
 if(String(d).length>60||String(v).length>60)return l+`<textarea rows="3" ${a} data-t="s">${esc(v)}</textarea>`;
 return l+`<input class="grow" style="width:100%" ${a} data-t="s" value="${esc(v)}" ${sec?'type="password" autocomplete="off"':''}>`}
function autoFor(e){let b=null;PS.forEach(p=>{if(p.enabled&&p.extensions.includes(e)&&(!b||p.priority>=b.priority))b=p});return b?.name||'__off'}
function renderExt(){const em=PC.ext_map||{};
 const all=[...new Set([...PS.flatMap(p=>p.extensions),...Object.keys(em)])].sort();
 $('#em').innerHTML='<div class="eg">'+all.map(e=>{const v=e in em?(em[e]===''?'__off':em[e]):autoFor(e);
  return `<label class="er"><span>${esc(e)}</span><select data-e="${esc(e)}" aria-label="${esc(e)} 插件">${PS.map(p=>`<option ${v==p.name?'selected':''}>${esc(p.name)}</option>`).join('')}<option value="__off" ${v=='__off'?'selected':''}>不提取</option></select></label>`}).join('')+'</div>'}
async function loadPlugins(){[PS,PC]=await Promise.all([api('/api/plugins'),api('/api/config')]);
 $('#pl').innerHTML=PS.map(p=>{const c=PC.plugins?.[p.name]||{};const en=c.enabled!==false;
  return `<div class="card"><div class="row"><b class="grow">${esc(p.name)}</b><label style="margin:0"><input type="checkbox" data-en="${esc(p.name)}" ${en?'checked':''}> 启用</label></div>
  <div class="meta">${esc(p.description)}</div>${p.check?`<div class="err">不可用：${esc(p.check)}</div>`:''}
  <div class="meta">声明后缀：${esc(p.extensions.join(' '))||'-'}</div>
  ${Object.keys(p.defaults).length?'<details><summary>参数</summary>'+Object.entries(p.defaults).map(([k,d])=>optInput(p.name,k,d,k in c?c[k]:d,(p.secrets||[]).includes(k))).join('')+'</details>':''}</div>`}).join('');
 renderExt()}
$('#addext').onclick=()=>{let e=$('#newext').value.trim().toLowerCase();if(!e)return;if(e[0]!='.')e='.'+e;PC.ext_map={...PC.ext_map};if(!(e in PC.ext_map))PC.ext_map[e]='';renderExt();$('#newext').value=''};
$('#save').onclick=async()=>{try{const c=JSON.parse($('#raw').value);const L=s=>s.split('\n').map(x=>x.trim()).filter(Boolean);
 c.roots=L($('#roots').value);c.exclude=L($('#exclude').value);c.concurrency=+$('#conc').value||1;c.scan_interval_minutes=+$('#intv').value;c.plugins=c.plugins||{};
 const extra=JSON.parse($('#agent-extra').value||'{}');if(!extra||Array.isArray(extra)||typeof extra!='object')throw new Error('额外请求参数必须是 JSON 对象');
 c.agent={...(c.agent||{}),reasoning_effort:$('#agent-reasoning').value,max_output_tokens:+$('#agent-tokens').value||3000,
  temperature:$('#agent-temperature').value===''?null:+$('#agent-temperature').value,extra_body:extra};
 collectProviders(c);
 c.library={...(c.library||{}),root:$('#lroot').value.trim(),auto_organize:$('#lauto').checked,settle_minutes:+$('#lsettle').value||0,categories:JSON.parse($('#lcats').value||'[]')};
 c.views={...(c.views||{}),dir:$('#vdir').value.trim(),auto:$('#vauto').checked};
 document.querySelectorAll('[data-en]').forEach(x=>{(c.plugins[x.dataset.en]??={}).enabled=x.checked});
 document.querySelectorAll('#pl [data-k]').forEach(x=>{const o=(c.plugins[x.dataset.p]??={});const t=x.dataset.t;
  o[x.dataset.k]=t=='b'?x.checked:t=='n'?+x.value:t=='j'?JSON.parse(x.value):x.value});
 const em={};document.querySelectorAll('#em select').forEach(x=>{if(x.value!=autoFor(x.dataset.e))em[x.dataset.e]=x.value=='__off'?'':x.value});c.ext_map=em;
 await api('/api/config',c);await loadConfig();$('#cmsg').textContent='已保存，下次扫描生效（路由变化的文件会重新提取）'}catch(e){$('#cmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
fetch('/api/me').then(r=>r.json()).then(j=>{show(j.authed);if(j.authed)tab(location.hash.slice(1))});
// ---------- tag editing in the detail dialog
let DOC=null;
function renderDocTags(r){DOC=r;if(!r){$('#dtags').innerHTML='<span class="meta">未索引的文件不能打标签</span>';$('#dsugg').innerHTML='';return}
 const ts=r.tags||[];$('#dtags').innerHTML=ts.length?`<div class="tags">${ts.map(t=>{const manual=t.sources.includes('manual'),auto=t.sources.filter(s=>s!='manual');
  return `<span class="tgx"><button type="button" class="tg${manual?'':' auto'}" data-tag="${esc(t.tag)}" title="${esc(t.sources.map(srcLabel).join('，'))}">${esc(t.tag)}</button>${
   auto.some(s=>s.startsWith('rule:'))&&!manual?`<span class="meta" title="由规则维护，去掉需修改规则">⚙</span>`:`<button type="button" class="x" data-untag="${esc(t.tag)}" aria-label="移除 ${esc(t.tag)}">×</button>`}</span>`}).join('')}</div>`:'<span class="meta">还没有标签</span>';
 $('#dsugg').innerHTML=r.suggestions?.length?`<div class="row meta">AI 建议：${r.suggestions.map(t=>`<button type="button" class="s sg" data-accept="${esc(t)}">＋${esc(t)}</button>`).join('')}<button type="button" class="s" data-reject="1">忽略</button></div>`:''}
async function docTag(fn){try{await fn();const r=await api('/api/show?id='+DOC.id);renderDocTags(r);refreshTagList()}catch(e){$('#dmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
$('#dtag-add').onclick=()=>{const v=tagList($('#dtag-in').value);if(!v.length||!DOC)return;$('#dtag-in').value='';docTag(()=>api('/api/tags/add',{ids:[DOC.id],tags:v}))};
$('#dtag-in').addEventListener('keydown',e=>{if(e.key=='Enter'){e.preventDefault();$('#dtag-add').click()}});
$('#dtag-ai').onclick=async()=>{if(!DOC)return;$('#dsugg').innerHTML='<span class="meta"><span class="spin"></span>询问模型…</span>';
 try{await api('/api/suggest/run',{ids:[DOC.id]});for(let i=0;i<60;i++){await new Promise(r=>setTimeout(r,1500));const s=await api('/api/status');if(!s.job||!s.job.running)break}
  docTag(async()=>{})}catch(e){$('#dsugg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
document.querySelector('.tagedit').addEventListener('click',e=>{const u=e.target.closest('[data-untag]'),a=e.target.closest('[data-accept]'),j=e.target.closest('[data-reject]');
 if(u)docTag(()=>api('/api/tags/remove',{ids:[DOC.id],tags:[u.dataset.untag]}));
 if(a)docTag(()=>api('/api/suggest/resolve',{accept:true,file_id:DOC.id,tags:[a.dataset.accept]}));
 if(j)docTag(()=>api('/api/suggest/resolve',{accept:false,file_id:DOC.id}))});
let TL=0;async function refreshTagList(force){if(!force&&Date.now()-TL<30000)return;TL=Date.now();
 try{const ts=await api('/api/tags?limit=2000');$('#taglist').innerHTML=ts.map(t=>`<option value="${esc(t.name)}">`).join('')}catch(e){}}
async function bulkTag(q,filters,total){const add=prompt(`给 ${total} 个文件添加标签（逗号分隔；以 - 开头表示移除）：`);if(!add)return;
 const items=tagList(add),body={q,filters,add:items.filter(x=>!x.startsWith('-')),remove:items.filter(x=>x.startsWith('-')).map(x=>x.slice(1))};
 try{const r=await api('/api/tags/bulk',body);alert(`完成：${r.files} 个文件，新增 ${r.added} 个标签链接，移除 ${r.removed}${r.kept_by_rules?`（${r.kept_by_rules} 个由规则维护未移除）`:''}`);refreshTagList(true)}catch(e){alert(e.message)}}
// ---------- browse: tags as virtual folders
const BR={parent:null,off:0,grid:localStorage.getItem('fdx_grid')=='1'};const BLIM=60;
const KINDS={'图片':'jpg,jpeg,png,gif,webp,heic,heif,avif,bmp,tif,tiff','视频':'mp4,mov,m4v,mkv,avi,flv,webm','音频':'mp3,m4a,flac,wav,aac,ogg,opus','文档':'pdf,doc,docx,xls,xlsx,ppt,pptx,md,txt,pages,epub'};
$('#bkind').innerHTML+=Object.keys(KINDS).map(k=>`<option>${k}</option>`).join('');
function browseTo(tag){BR.parent=tag;BR.off=0;history.replaceState(null,'','#browse/'+encodeURIComponent(tag||''));tab('browse/'+encodeURIComponent(tag||''))}
function bParams(){const p=new URLSearchParams();const q=$('#bq').value.trim();if(q)p.set('q',q);const k=$('#bkind').value;if(k)p.set('ext',KINDS[k]);return p}
let bac=null;
async function browse(){refreshTagList();bac?.abort();const ac=bac=new AbortController();const par=BR.parent;
 const tp=bParams();if(par)tp.set('parent',par);
 $('#bfolders').innerHTML='<span class="meta"><span class="spin"></span></span>';
 try{const t=await api('/api/tags/tree?'+tp,null,ac.signal);if(ac!==bac)return;
  const crumbs=[`<button type="button" class="s" data-go="">全部标签</button>`,...t.path.map(c=>`<span>›</span><button type="button" class="s" data-go="${esc(c.name)}">${esc(c.label)}</button>`)];
  $('#bcrumbs').innerHTML=crumbs.join('');
  const kids=t.children.filter(c=>c.count||!par);
  $('#bfolders').innerHTML=(kids.length?kids.map(c=>`<button type="button" class="folder" data-go="${esc(c.name)}" ${c.color?`style="border-color:${esc(c.color)}"`:''}>
    <span class="fi">${esc(c.icon||(c.has_children?'🗂':'🏷'))}</span><span class="fl">${esc(c.label)}</span><span class="meta">${c.count} · ${hs(c.size)}</span></button>`).join(''):'')+
   (!par?`<button type="button" class="folder" data-untagged="1"><span class="fi">📥</span><span class="fl">未打标签</span><span class="meta">${t.untagged}</span></button>`:'')||'<span class="meta">还没有标签。在“整理”页添加规则，或在文件详情里手动添加。</span>';
  BR.total=par?t.total:null;BR.direct=t.direct;loadBrowseFiles(ac)}
 catch(e){if(e.name!='AbortError'&&e.message!='login')$('#bfolders').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
async function loadBrowseFiles(ac){const par=BR.parent;
 if(!par&&!BR.untagged){$('#bhead').textContent='选择一个标签查看文件';$('#bfiles').innerHTML='';$('#bmore').innerHTML='';$('#bbulk').classList.add('hide');return}
 $('#bbulk').classList.remove('hide');
 const p=bParams();if(par)p.set('tag',par);if(BR.untagged)p.set('tagged','0');p.set('sort',$('#bsort').value);p.set('limit',BLIM);p.set('offset',BR.off);p.set('count',100000);
 $('#bfiles').innerHTML='<span class="meta"><span class="spin"></span>加载…</span>';
 try{const r=await api('/api/search?'+p,null,ac?.signal);BR.ftotal=r.total;
  $('#bhead').textContent=`${r.total} 个文件${par?`（含子标签；直接标记 ${BR.direct??'-'}）`:''} · 第 ${BR.off/BLIM+1} 页`;
  $('#bfiles').className=BR.grid?'grid':'';
  $('#bfiles').innerHTML=r.rows.length?(BR.grid?r.rows.map(x=>`<button type="button" class="cell" data-id="${x.id}" title="${esc(x.path)}">${THUMB_EXTS.has(x.ext)?`<img loading="lazy" src="/api/thumb?id=${x.id}&size=320" alt="">`:`<span class="ext">${esc((x.ext||'?').slice(1,6))}</span>`}<span class="cn">${esc(x.name)}</span></button>`).join(''):r.rows.map((x,i)=>resultCard(x,[],i)).join('')):'<span class="meta">没有文件</span>';
  const n=Math.ceil(r.total/BLIM),cur=BR.off/BLIM+1;
  $('#bmore').innerHTML=n>1?`<button class="s" data-bp="-1" ${cur<=1?'disabled':''}>上一页</button><span class="meta">${cur} / ${n}</span><button class="s" data-bp="1" ${cur>=n?'disabled':''}>下一页</button>`:''}
 catch(e){if(e.name!='AbortError'&&e.message!='login')$('#bfiles').innerHTML=`<span class="err">${esc(e.message)}</span>`}}
$('#t-browse').addEventListener('click',e=>{const g=e.target.closest('[data-go]');if(g){BR.untagged=false;browseTo(g.dataset.go||null);return}
 if(e.target.closest('[data-untagged]')){BR.untagged=true;BR.off=0;loadBrowseFiles();return}
 const c=e.target.closest('.cell[data-id]');if(c){openDoc(c.dataset.id);return}
 const a=e.target.closest('a[data-id]');if(a){openDoc(a.dataset.id);return}
 const b=e.target.closest('[data-bp]');if(b){BR.off+=(+b.dataset.bp)*BLIM;loadBrowseFiles();$('#t-browse').scrollIntoView()}});
let bqT;$('#bq').addEventListener('input',()=>{clearTimeout(bqT);bqT=setTimeout(()=>{BR.off=0;browse()},350)});
$('#bkind').onchange=$('#bsort').onchange=()=>{BR.off=0;browse()};
$('#bmode').textContent=BR.grid?'列表':'网格';$('#bmode').onclick=()=>{BR.grid=!BR.grid;localStorage.setItem('fdx_grid',BR.grid?'1':'0');$('#bmode').textContent=BR.grid?'列表':'网格';loadBrowseFiles()};
$('#bbulk').onclick=()=>{const f={};const p=bParams();for(const[k,v]of p)if(k!='q')f[k]=v;if(BR.parent)f.tag=[BR.parent];if(BR.untagged)f.tagged='0';bulkTag(p.get('q')||'',f,BR.ftotal)};
// ---------- organize: inbox, AI suggestions, rules, tag admin
async function loadOrganize(){refreshTagList(true);loadSugg();loadRules();
 try{const L=await api('/api/library');$('#olib').innerHTML=L.enabled?`库：<code>${esc(L.root)}</code> · 收件箱 <code>${esc(L.inbox)}</code>${L.warning?` · <span class="err">${esc(L.warning)}</span>`:''}<br>`+
  L.categories.map(c=>`${esc(c.name)} ${c.files}`).join(' · '):'未配置文件库（设置 → 文件库）'}catch(e){}}
function planTable(p){const rows=p.ops.map(o=>`<tr><td>${esc(o.op)}</td><td>${esc(o.src)}</td><td>${esc(o.dst)}</td><td>${esc((o.tags||[]).join(' '))}</td></tr>`).join('');
 const s=p.summary;return `<p class="meta">${s.ops} 项 · 复制 ${hs(s.copy_bytes)} · ${Object.entries(s.categories).map(([k,v])=>`${k} ${v.files}`).join(' · ')}${Object.entries(s.skipped).filter(x=>x[1]).map(([k,v])=>` · 跳过 ${k} ${v}`).join('')}</p>`+(rows?`<table><tr><th>操作</th><th>来源</th><th>目标</th><th>标签</th></tr>${rows}</table>`:'')+(p.more?`<p class="meta">另有 ${p.more} 项</p>`:'')}
$('#oplan').onclick=async()=>{$('#oplanv').innerHTML='<span class="spin"></span>';try{$('#oplanv').innerHTML=planTable(await api('/api/library/plan',{auto:$('#oauto').checked}))}catch(e){$('#oplanv').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
$('#oapply').onclick=async()=>{try{const r=await api('/api/library/apply',{auto:$('#oauto').checked});$('#omsg').textContent=r.ops?`已开始整理 ${r.ops} 项，进度见“状态”页控制台`:'没有需要整理的文件'}catch(e){$('#omsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
async function loadSugg(){try{const r=await api('/api/suggest?limit=30');$('#scount').textContent=r.total?`（待确认 ${r.total}）`:'';
 $('#slist').innerHTML=r.files.length?r.files.map(f=>`<div class="res"><a data-id="${f.id}" tabindex="0">${esc(f.path)}</a>${tagChips(f.current.map(t=>({tag:t})))}
  <div class="row" style="margin-top:4px">${f.tags.map(t=>`<button type="button" class="s sg" data-sacc="${f.id}" data-t="${esc(t.tag)}">＋${esc(t.tag)}${t.exists?'':' <i class="meta">新</i>'}</button>`).join('')}
  <button class="s" data-sall="${f.id}">全部接受</button><button class="s" data-srej="${f.id}">全部忽略</button></div></div>`).join(''):'<span class="meta">没有待确认的建议</span>'}catch(e){}}
$('#slist').addEventListener('click',async e=>{const a=e.target.closest('[data-sacc]'),all=e.target.closest('[data-sall]'),rej=e.target.closest('[data-srej]'),l=e.target.closest('a[data-id]');
 if(l)return openDoc(l.dataset.id);
 if(a)await api('/api/suggest/resolve',{accept:true,file_id:+a.dataset.sacc,tags:[a.dataset.t]});
 if(all)await api('/api/suggest/resolve',{accept:true,file_id:+all.dataset.sall});
 if(rej)await api('/api/suggest/resolve',{accept:false,file_id:+rej.dataset.srej});
 if(a||all||rej)loadSugg()});
$('#srun').onclick=async()=>{const q=$('#sq').value.trim();try{const r=await api('/api/suggest/run',q?{q,filters:{},limit:+$('#sn').value}:{limit:+$('#sn').value,untagged:true});
 $('#scount').textContent=r.files?`（正在分析 ${r.files} 个文件，完成后点刷新）`:'（没有可分析的文件）'}catch(e){alert(e.message)}};
$('#sref').onclick=loadSugg;
let RULES=[];
async function loadRules(){try{const r=await api('/api/rules');RULES=r.rules;$('#rph').textContent=r.placeholders;
 $('#rlist').innerHTML=RULES.length?'<table><tr><th>规则</th><th>条件</th><th>标签</th><th>匹配</th><th></th></tr>'+RULES.map(x=>`<tr${x.enabled?'':' style="opacity:.55"'}><td>${esc(x.name)}</td>
  <td><code>${esc(x.query)}</code> ${esc(Object.entries(x.filters).map(([k,v])=>k+'='+[].concat(v).join(',')).join(' '))}</td><td>${esc(x.tags.join(' '))}</td><td>${x.last_count??'-'}</td>
  <td class="row"><button class="s" data-redit="${x.id}">编辑</button><button class="s" data-rtog="${x.id}">${x.enabled?'停用':'启用'}</button><button class="s" data-rdel="${x.id}">删除</button></td></tr>`).join('')+'</table>':'<span class="meta">暂无规则</span>'}catch(e){}}
function ruleForm(){const L=v=>v.split('\n').map(x=>x.trim()).filter(Boolean);const f={};
 const u=L($('#runder').value);if(u.length)f.under=u;if($('#rext').value.trim())f.ext=$('#rext').value.trim();if($('#rfield').value!='all')f.field=$('#rfield').value;
 if(tagList($('#rtag').value).length)f.tag=tagList($('#rtag').value);if(tagList($('#rnot').value).length)f.not_tag=tagList($('#rnot').value);if($('#rregex').value.trim())f.regex=$('#rregex').value.trim();
 return {id:+$('#rid').value||null,name:$('#rname').value.trim(),query:$('#rquery').value.trim(),filters:f,tags:L($('#rtags').value)}}
function fillRule(x){x=x||{filters:{},tags:[]};const f=x.filters||{};$('#rid').value=x.id||'';$('#rname').value=x.name||'';$('#rquery').value=x.query||'';
 $('#runder').value=[].concat(f.under||[]).join('\n');$('#rext').value=[].concat(f.ext||[]).join(',');$('#rfield').value=f.field||'all';
 $('#rtag').value=[].concat(f.tag||[]).join(',');$('#rnot').value=[].concat(f.not_tag||[]).join(',');$('#rregex').value=f.regex||'';$('#rtags').value=(x.tags||[]).join('\n');$('#rprevv').innerHTML='';$('#rmsg').textContent=''}
$('#rlist').addEventListener('click',async e=>{const ed=e.target.closest('[data-redit]'),tg=e.target.closest('[data-rtog]'),dl=e.target.closest('[data-rdel]');
 if(ed){fillRule(RULES.find(x=>x.id==ed.dataset.redit));$('#redit').open=true;$('#rname').focus()}
 if(tg){const x=RULES.find(r=>r.id==tg.dataset.rtog);await api('/api/rules/save',{...x,enabled:!x.enabled});loadRules()}
 if(dl&&confirm('删除规则？它打的标签会一并移除。')){await api('/api/rules/delete',{id:+dl.dataset.rdel});loadRules()}});
$('#rprev').onclick=async()=>{try{const r=await api('/api/rules/preview',ruleForm());$('#rprevv').innerHTML=`<p class="meta">匹配 ${r.count} 个文件，示例：</p><table>${r.sample.map(x=>`<tr><td>${esc(x.path)}</td><td>${esc(x.tags.join(' '))}</td></tr>`).join('')}</table>`}catch(e){$('#rprevv').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
$('#rsave').onclick=async()=>{try{const r=await api('/api/rules/save',ruleForm());const x=r.run[0]||{};$('#rmsg').textContent=x.error?'错误：'+x.error:`已保存：匹配 ${x.matched}，新增 ${x.added}，移除 ${x.removed}`;fillRule(null);loadRules();refreshTagList(true)}catch(e){$('#rmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
$('#rnew').onclick=()=>fillRule(null);
$('#tmv').onclick=async()=>{try{await api('/api/tags/rename',{from:$('#tfrom').value,to:$('#tto').value});$('#tmsg').textContent='完成';refreshTagList(true);loadRules()}catch(e){$('#tmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};
$('#tdel').onclick=async()=>{const n=$('#tfrom').value.trim();if(!n||!confirm(`删除标签 ${n} 及其子标签（所有文件上的都会移除）？`))return;try{const r=await api('/api/tags/delete',{name:n});$('#tmsg').textContent=`已删除，涉及 ${r.files} 个文件`;refreshTagList(true);loadRules()}catch(e){$('#tmsg').innerHTML=`<span class="err">${esc(e.message)}</span>`}};

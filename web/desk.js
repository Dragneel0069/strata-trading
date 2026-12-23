import { chartTools } from './chart-tools.js';
import {aggregate, chainStats, decisions, flow, sample, structure, validate} from './structure.js';

const $ = id => document.getElementById(id);
for (const i of document.querySelectorAll('[data-icon]'))
  i.outerHTML='<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#'+i.dataset.icon+'"/></svg>';
const sid=crypto.randomUUID().replaceAll('-','');
const fmt=(v,d=2)=>Number.isFinite(v)?v.toLocaleString('en-IN',{maximumFractionDigits:d,minimumFractionDigits:d}):'—';
const whole=v=>fmt(v,0);
const pct=(v,d=1)=>Number.isFinite(v)?fmt(v*100,d)+'%':'—';
const signed=v=>Number.isFinite(v)?(v>0?'+':'')+whole(v):'—';
const money=v=>Number.isFinite(v)?fmt(v/1e7)+' Cr':'—';
const tone=v=>v>0?'up':v<0?'down':'';
const color=v=>'<span class="'+tone(v)+'">'+signed(v)+'</span>';
const empty=t=>'<p class="empty">'+t+'</p>';
const stats=list=>'<dl>'+list.map(([label,v])=>'<div><dt>'+label+'</dt><dd>'+(v??'—')+'</dd></div>').join('')+'</dl>';
const table=(columns,rows)=>'<div class="scroll"><table><thead><tr>'+columns.map(c=>'<th>'+c+'</th>').join('')+
  '</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>';
const row=(cells,cls='')=>'<tr class="'+cls+'">'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>';
const instrument=p=>p?'NIFTY '+whole(p.strike)+' '+p.right:'Flat';
const source=()=>$('source').value;
const isKite=()=>source()==='kite';
const blank='No option chain at this time. Use the generated demo, a recorded session or Zerodha Kite.';
let data=null, cursor=0, timer=null, watch=null, audio=null, loading=false;
let live=null, signalAge=0, observedAt=0, snapshots=new Map(), lastAlert='';
const current=()=>data && cursor===data.frames.length-1;
const age=()=>signalAge+(performance.now()-observedAt)/1000;
const expired=()=>isKite()&&current()&&age()>=300;
const hot=()=>isKite()&&current()&&live&&(performance.now()-observedAt)<45000;
const note=(t,error=false)=>{ $('note').textContent=t; $('note').className=error?'bad':''; };

function plot(frames,orders,chain) {
  const el=$('plot'), interval=+$('tf').value, marks=$('overlay').checked;
  const bars=structure(aggregate(frames,interval));
  const scope = source() + ':' + $('day').value;
  if (!el.querySelector('.desk-price')) {
    el.innerHTML = '<svg class="desk-price" role="img"></svg><p class="empty" hidden></p>';
  }
  const surface = el.querySelector('.desk-price');
  const info = el.querySelector('p');
  const view = chartTools(surface, () => plot(frames, orders, chain));
  surface.hidden = !bars.length;
  info.hidden = Boolean(bars.length);
  const [start, end] = view.range(bars.length, scope, scope + ':' + interval, { retainDrawings: true });
  const visible = bars.slice(start, end);
  const w=el.clientWidth||720,h=el.clientHeight||288;
  surface.onpointermove=surface.onpointerleave=surface.onclick=null;
  $('readout').textContent='';
  if (!bars.length) {
    view.coordinates(null);
    info.textContent = 'No completed '+interval+'-minute candle yet.';
    return;
  }
  const highs=visible.map(b=>b.high), lows=visible.map(b=>b.low);
  const levels=marks?[chain?.putWall,chain?.callWall].filter(Number.isFinite):[];
  const hi=Math.max(...highs,...levels),lo=Math.min(...lows,...levels),range=hi-lo||1;
  const gap=(w-72)/visible.length,x=i=>60+gap*(i-start+.5), y=v=>24+(hi-v)*(h-65)/range;
  const width=Math.max(1,Math.min(13,gap*.6));
  let svg='';
  for(let i=0;i<=4;i++){
    const value=lo+i*range/4, at=y(value);
    svg+=`<path d="M57 ${at}H${w-5}" stroke="#e6ebef"/><text x="50" y="${at+4}" text-anchor="end">${whole(value)}</text>`;
  }
  if (marks && chain) {
    const peak=Math.max(1,...chain.rows.map(r=>r.call.oi+r.put.oi));
    for(const r of chain.rows) {
      if (r.strike<lo || r.strike>hi) continue;
      const cw=(w-72)*.22*r.call.oi/peak, pw=(w-72)*.22*r.put.oi/peak;
      svg+=`<rect x="${w-cw-4}" y="${y(r.strike)-4}" width="${cw}" height="4" fill="#d94657" opacity=".4"/>
        <rect x="${w-pw-4}" y="${y(r.strike)}" width="${pw}" height="4" fill="#008568" opacity=".4"/>`;
    }
  }
  for(const v of levels)
    svg+=`<path d="M56 ${y(v)}H${w}" stroke="#9055bd" stroke-dasharray="5 4"/>`;
  for (const [name,col] of [['fast','#3568b9'],['slow','#c78931']]) {
    const points=visible.map((b,i)=>b[name]==null?'':x(i+start)+','+y(b[name])).join(' ').trim();
    if(points) svg+=`<polyline fill="none" stroke="${col}" stroke-width="1.5" points="${points}"/>`;
  }
  for(const [j,b] of visible.entries()){
    const i = start + j;
    const mid=x(i), col=b.close>=b.open?'#008568':'#d94657';
    const action=orders[i];
    svg+=`<path stroke="${col}" d="M${mid} ${y(b.high)}V${y(b.low)}"/>
      <rect x="${mid-width/2}" y="${Math.min(y(b.open),y(b.close))}" width="${width}" height="${Math.max(1,Math.abs(y(b.open)-y(b.close)))}" fill="${col}"/>`;
    if (interval===5 && action?.event) {
      const up=action.action==='BUY';
      svg+=`<path d="M${mid} ${up?y(b.low)+5:y(b.high)-5}l-5 ${up?9:-9}h10Z" fill="${up?'#00785c':'#c43246'}"/>`;
    }
    if (marks) {
      for (const m of b.marks) {
        if((m.label==='High'||m.label==='Low') && m.at >= start) svg+=`<circle cx="${x(m.at)}" cy="${y(m.level)}" r="3" fill="#684dac"/>`;
        if (/^(BOS|CHoCH)/.test(m.label)) svg+=`<path d="M${Math.max(57,mid-40)} ${y(m.level)}H${mid}" stroke="#5c4faa" stroke-width="2"/>`;
      }
    }
    if (j%Math.max(1,Math.ceil(60/gap))===0 && mid<w-13)
      svg+=`<text x="${mid}" y="${h-6}" text-anchor="middle">${b.time}</text>`;
  }
  el.querySelector('.desk-price').setAttribute('aria-label', `NIFTY ${interval}-minute candles`);
  el.querySelector('.desk-price').setAttribute('viewBox', `0 0 ${w} ${h}`);
  el.querySelector('.desk-price').innerHTML = svg;
  view.coordinates({
    width: w, height: h, left: 60, right: w-12, top: 24, bottom: h-41,
    x, y, value: (py) => hi - (py-24)*range/(h-65),
    keys: bars.map((b) => Number(b.time.slice(0, 2)) * 60 + Number(b.time.slice(3, 5))),
  });
  const read=b=>$('readout').textContent=b.time+' IST · O '+fmt(b.open)+'   H '+fmt(b.high)+'   L '+fmt(b.low)+'   C '+fmt(b.close)+
    (b.marks.length?' · '+b.marks.map(m=>m.label).join(' / '):'');
  const locate=e=>Math.max(start,Math.min(end-1,start+Math.floor((e.clientX-el.getBoundingClientRect().left-60)/gap)));
  read(visible.at(-1));
  surface.onpointermove=e=>read(bars[locate(e)]);
  surface.onpointerleave=()=>read(visible.at(-1));
  surface.onclick=e=>seek((locate(e)+1)*interval/5-1);
}

function options(c, frame) {
  $('scope').textContent=c?data.expiry+' expiry · '+c.rows.length+' strikes · '+c.matched+' matched over '+$('period').value+'m':'No snapshot';
  $('movers').textContent='';
  if (!c) {
    $('chain').innerHTML=empty(blank);
    $('gamma').innerHTML=empty('Requires a chain with IV or option prices.');
    return;
  }
  const max=Math.max(1,...c.rows.flatMap(r=>[r.call.oi,r.put.oi]));
  const bar=(v,leg)=>`<span class="bar ${leg}"><b style="width:${100*v/max}%"></b></span>`;
  const quote=q=>fmt(q.bid)+' / '+fmt(q.ask);
  $('chain').innerHTML=table(['CE bid / ask','CE IV','Δ OI','Call OI','Strike','Put OI','Δ OI','PE IV','PE bid / ask','GEX ₹ Cr'],
    c.rows.map(r=>row([
      quote(r.call),pct(r.call.iv),color(r.call.change),whole(r.call.oi)+bar(r.call.oi,'call'),
      '<b>'+whole(r.strike)+'</b>',bar(r.put.oi,'put')+whole(r.put.oi),color(r.put.change),
      pct(r.put.iv),quote(r.put),money(r.gex)
    ],r===c.atm?'atm':'')));
  const atm=$('chain').querySelector('.atm'), sc=$('chain').querySelector('.scroll');
  if (atm && sc) {
    sc.scrollTop=atm.offsetTop-sc.clientHeight/2;
    sc.scrollLeft=Math.max(0,(sc.scrollWidth-sc.clientWidth)/2);
  }
  $('movers').innerHTML='<p><b>Largest OI changes</b> · '+(c.movers.slice(0,4).map(m=>
    whole(m.strike)+' '+m.side+' '+color(m.change)).join(' &nbsp; · &nbsp; ')||
    (c.matched?'Unchanged':'Requires an earlier matching chain'))+'</p>';
  const greek=(k,d)=>fmt(c.atm.call[k],d)+' / '+fmt(c.atm.put[k],d);
  const region=c.gex==null?'Insufficient IV':c.gex>0?'Positive':c.gex<0?'Negative':'Balanced';
  $('gamma').innerHTML=stats([
    ['Modeled GEX · ₹ Cr',money(c.gex)],['Regime',region],
    ['Nearest flip',c.gex!=null&&c.flip==null?'None within ±5%':fmt(c.flip)],
    ['Largest |GEX| strike',whole(c.key)],['ATM IV',pct(c.iv)],['OTM skew · put − call',pct(c.skew)],
    ['Move to expiry',c.move?'±'+fmt(c.move)+' pts':'—'],['ATM Δ · CE / PE',greek('delta',3)],
    ['Γ · CE / PE',greek('gamma',5)],['Θ / day · CE / PE',greek('theta',2)],['Vega · CE / PE',greek('vega',2)]
  ])+'<p>Modeled using the loaded strikes. Dealer positions are unknown.</p>';
}

function pressure(f,b) {
  $('pressure').innerHTML=b.future?stats([
    ['Futures',fmt(b.future.price)],['Basis vs spot',fmt(f.basis)],['Since '+f.since+' IST',f.read],
    ['Price change',fmt(f.price)],['Open interest',whole(b.future.oi)],['OI change',color(f.oi)],
    ['Spot vs futures',f.alignment],['Depth imbalance',pct(f.imbalance)],
    ['Distance to POC',f.poc?fmt(b.future.price-f.poc):'—']
  ])+'<p>Changes use the first observed futures quote in this session.</p>':
    empty('No futures quote. The NIFTY index has no tradeable book.');
  $('tape').innerHTML=f.prints?stats([
    ['Prints',whole(f.prints)],['Five-point POC band',whole(f.poc)+'–'+whole(f.poc+5)],
    ['Classified volume Δ',color(f.delta)],['Unclassified units',whole(f.unknown)],['Bars with tape',f.coverage]
  ])+(f.clusters.length?table(['Band','Prints','Buy','Sell'],f.clusters.slice(0,5).map(c=>
    row([whole(c.level),c.count,whole(c.buy),whole(c.sell)]))):empty('No trades ≥ 3× average size.')):
    empty('No classified futures trades. Import prints to calculate volume delta, large trades and point of control. Snapshots alone cannot show these.');
}

const escapeText = value => value.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
function context(frames) {
  const sectors=frames.at(-1).sectors;
  $('sectors').innerHTML=sectors?.length?
    '<div class="heat">'+[...sectors].sort((a,b)=>b.change-a.change).map(r=>
      '<div class="'+tone(r.change)+'">'+escapeText(r.name)+' <b>'+fmt(r.change)+'%</b></div>').join('')+
      '</div><p>Change from previous close · available indices</p>':
    empty('No sector observations. Use Kite or include sector changes in a replay.');
  const flows=frames.findLast(b=>b.flows)?.flows;
  $('flows').innerHTML=flows?stats([['As of',flows.asOf],['FII net · ₹ Cr',fmt(flows.fii)],
    ['DII net · ₹ Cr',fmt(flows.dii)],['Combined · ₹ Cr',fmt(flows.fii+flows.dii)]])+
    '<p>Prior-session cash activity from the replay. It cannot identify the owner of a futures trade.</p>':
    empty('No institutional data uploaded. Add prior-session FII and DII cash flows to a replay.');
  const items=frames.flatMap(b=>(b.news||[]).map(n=>({ ...n, time:b.time }))).reverse();
  $('news').innerHTML=items.length?'<div class="scroll">'+items.map(n=>
    '<article><b>'+n.time+' · '+(n.kind==='news'?'News':'Calendar')+'</b><p>'+escapeText(n.title)+
    '</p><small>'+escapeText(n.source)+'</small></article>').join('')+'</div>':
    empty('No news or calendar events in this replay through the selected close.');
}

function render() {
  if(!data) return;
  const prefix=data.frames.slice(0,cursor+1), bar=prefix.at(-1);
  const frames=prefix.slice(), quotetime=hot()?live.observed.slice(11,19):null;
  if (quotetime) {
    // A missing live component must not inherit an older snapshot.
    frames[cursor]={time:bar.time,...live,close:live.spot};
  }
  const last=frames.at(-1), rule=$('rule').value;
  const c=chainStats({...data,frames},cursor,+$('period').value,+$('rate').value/100);
  const f=flow(frames);
  const signals=decisions({frames:prefix},rule), signal=signals.at(-1), stale=expired();
  const display=stale?'WAIT':signal.action;
  const liveMode=isKite()&&current();
  const state=liveMode?(stale?'Stale · no current signal':'Kite · closed candles'):
    data.synthetic?'Generated demo · SIMULATED data':source()==='archive'?'Archive · index only · REPLAY':'Historical replay · REPLAY';
  $('desk').hidden=false;
  $('stamp').textContent=state+' · '+data.day+' · '+bar.time+' IST';
  $('sync').textContent=(watch?'Watching every 20s · '+(audio?.state==='running'?'Sound on':'Sound unavailable')+' · ':'')+
    (quotetime?'Chain as of '+quotetime+' IST':liveMode?'Snapshot expired · refresh':'Only data through this candle');
  $('summaryStats').innerHTML=[['NIFTY 50',fmt(last.close)],['India VIX',fmt(last.vix)],['PCR',fmt(c?.pcr)],
    ['Put wall',whole(c?.putWall)],['Call wall',whole(c?.callWall)],['Max pain',whole(c?.pain)]]
    .map(([k,v])=>'<div><span>'+k+'</span><strong>'+v+'</strong></div>').join('');
  $('at').textContent=bar.time+' IST · 5 min';
  const s=structure(prefix),cur=s.at(-1);
  const p=signal.position, held=p?instrument(p):'No position';
  const info=stale?'Refresh for a recent completed candle':signal.reason;
  const pair=bar.chain?.find(r=>r.strike===p?.strike);
  const ref=pair&&data.expiry?data.expiry:'Unverified · indicative';
  $('decision').innerHTML='<h3 class="'+(display==='BUY'?'up':display==='SELL'?'down':'')+'">'+display+'</h3>'+
    '<strong>'+(stale?'No current signal':held)+'</strong><p>'+info+'</p>'+stats([
      ['Index close',fmt(bar.close)],['EMA 5 / 13',fmt(cur.fast)+' / '+fmt(cur.slow)],
      ['Structure',cur.trend>0?'Bullish':cur.trend<0?'Bearish':'Unconfirmed'],
      ['Option expiry',p?ref:'—'],['Entry ask / exit bid',fmt(signal.quote)],
      ['Model after close',signal.event==='exit'?'Flat':instrument(p)],['Exit by','15:15 IST']
    ]);
  plot(prefix,signals,c);
  options(c,last);
  pressure(f,last);
  context(frames);
  const events=signals.flatMap((a,i)=>a.event?[row([
    '<button class="link" data-i="'+i+'">'+a.time+'</button>','<b class="'+(a.action==='BUY'?'up':'down')+'">'+a.action+'</b>',
    instrument(a.position),fmt(a.close),fmt(a.quote),a.reason])]:[]).reverse();
  $('history').innerHTML=events.length?table(['IST','Action','Indicative option','Index','Ask / bid','Reason'],events):empty('No entry or exit through this candle.');
  const changes=s.flatMap((b,i)=>b.marks.map(m=>row([
    '<button class="link" data-i="'+i+'">'+b.time+'</button>',m.label,fmt(m.level),s[m.at].time]))).reverse();
  $('events').innerHTML=changes.length?table(['Known at','Event','Level','Bar'],changes):empty('No confirmed events yet.');
  const direct=display==='SELL'?'Close the same long option. SELL never opens a short option.':
    display==='BUY'?'A positive vote buys a call and a negative vote buys a put.':'';
  const explanations={
    signal:info+'. '+direct+' Signals use completed five-minute candles. The chart interval and OI display do not change the rule.',
    levels:c?.matched?'Over '+$('period').value+' minutes, matched call OI changed by '+signed(c.callChange)+
      ' units and put OI by '+signed(c.putChange)+'. Position growth alone cannot distinguish buying from writing.':
      'A comparison requires at least two matching snapshots at the requested interval.',
    gamma:c?.gex==null?'The signed model needs IV for every leg with open interest.':
      (c.gex>0?'Positive exposure may dampen moves. ':c.gex<0?'Negative exposure may amplify moves. ':'Modeled exposure is balanced. ')+
      'The sign assumes long calls and short puts. Actual dealer positions are unknown.',
    flow:!f.read?'Futures are unavailable.':f.alignment==='Flat'?'A directional comparison requires two distinct price observations.':
      'Since '+f.since+' the futures price moved '+fmt(f.price)+' points. '+(f.alignment==='Confirming'?
        'Spot and futures moved in the same direction.':'Spot and futures moved in opposite directions.')+' '+f.read+'.'
  };
  $('explain').textContent=explanations[$('topic').value];
  $('seek').max=data.frames.length-1;
  $('seek').value=cursor;
  $('clock').textContent=bar.time;
  $('prev').disabled=!cursor;
  $('play').disabled=data.frames.length<2;
  $('next').disabled=$('end').disabled=current();
  setControls();
}

function setControls(){
  $('watch').disabled=!watch&&(loading||!isKite()||!current()||expired()||!hot());
  $('watch').textContent=watch?'Stop watching':'Watch with sound';
  $('watch').setAttribute('aria-pressed',!!watch);
  $('save').disabled=$('csv').disabled=!data||loading;
  $('scan').disabled=loading;
  $('scan').textContent=loading?'Reading…':'Refresh';
  $('desk').inert=loading;
  for (const id of ['source','day','file','rule','period','rate']) $(id).disabled=loading;
}
function stop() {
  clearInterval(watch); watch=null;
  clearInterval(timer); timer=null;
  $('play').textContent='Play';
  setControls();
}
function seek(i) {
  if(!data||loading) return;
  stop();
  cursor=Math.max(0,Math.min(i,data.frames.length-1)); render();
}
$('prev').onclick=()=>seek(cursor-1);
$('next').onclick=()=>seek(cursor+1);
$('end').onclick=()=>seek(data.frames.length-1);
$('seek').oninput=e=>seek(+e.target.value);
$('play').onclick=()=>{
  if(timer){stop();return;}
  stop();
  if(current()) cursor=0;
  $('play').textContent='Pause';
  render();
  timer=setInterval(()=>{
    cursor++;
    if(current()) stop();
    render();
  },750);
};
$('history').onclick=$('events').onclick=e=>{
  const button=e.target.closest('[data-i]');
  if(button) seek(+button.dataset.i);
};
for(const id of ['period','overlay','tf','topic']) $(id).onchange=render;
$('rate').onchange=()=>{
  if(!$('rate').checkValidity()||$('rate').value==='') $('rate').value=6;
  render();
};
$('rule').onchange=()=>{stop();render();};
let resize;
window.addEventListener('resize',()=>{
  clearTimeout(resize);resize=setTimeout(render,150);
});

function chime(action) {
  if(audio?.state!=='running') return;
  const osc=audio.createOscillator(), volume=audio.createGain(), at=audio.currentTime;
  osc.frequency.value=action==='BUY'?680:390;
  volume.gain.setValueAtTime(.09,at);
  volume.gain.exponentialRampToValueAtTime(.0001,at+.45);
  osc.connect(volume).connect(audio.destination);
  osc.start(at);osc.stop(at+.46);
}
$('watch').onclick=async()=>{
  if(watch) {stop();render();return;}
  if(!hot()||loading||expired()) return;
  stop();
  try {audio??=new AudioContext();audio.resume().then(render).catch(()=>{});}catch {}
  lastAlert=data.day+data.frames.at(-1).time;
  watch=setInterval(()=>scan(true),20000);
  render();
};

async function api(path,kite=false){
  const response=await fetch('/api/structure'+path,{
    method:kite?'POST':'GET', headers:{'X-Workspace':sid},signal:AbortSignal.timeout(42000)
  });
  if (!response.headers.get('content-type')?.includes('application/json')) throw Error('Feed unavailable.');
  const body=await response.json();
  if(!response.ok) throw Error(body.error||'Could not read this session.');
  return body;
}

// A mid-candle chain belongs only to a later close. Never attach it to the prior candle.
function record(result) {
  const {day,expiry,lot,frames,live:quote}=result;
  const ms=Date.parse(quote.observed);
  const next=Math.floor(ms/300000)*300000+300000;
  if (next-ms<=60000) {
    const t=new Date(next+330*60000).toISOString().slice(11,16);
    snapshots.set(day+expiry+t,quote);
  }
  return {day,expiry,lot,frames:frames.map(b=>({...b,...snapshots.get(day+expiry+b.time)}))};
}
async function scan(auto=false){
  if(loading) return;
  if (!auto) stop();
  loading=true; setControls();
  const start=performance.now(), previous=live;
  live=null;
  if(!auto) note('Reading session…');
  try {
    let result;
    if(source()==='sample') {
      result=sample();
    } else if(source()==='archive') {
      result=await api($('day').value?'?day='+encodeURIComponent($('day').value):'');
      $('day').innerHTML=result.dates.map(d=>'<option>'+d+'</option>').join('');
      $('day').value=result.day;
    } else if(source()==='file') {
      const file=$('file').files[0];
      if (!file || file.size>10_000_000) throw Error('Choose a JSON replay up to 10 MB.');
      result=JSON.parse(await file.text());
    } else {
      const feed=await api('/kite',true);
      if(previous&&feed.live.observed<previous.observed) throw Error('Quote timestamps moved backwards.');
      result=record(feed);
      live=feed.live; signalAge=feed.age; observedAt=start;
    }
    data=validate(result);
    cursor=data.frames.length-1;
    if (live) {
      const last=data.frames.at(-1);
      validate({...data,frames:[...data.frames.slice(0,-1),{...last,...live}]});
      const key=data.day+last.time, event=decisions(data,$('rule').value).at(-1);
      if (auto&&watch&&event.event&&key>lastAlert&&age()<60) chime(event.action);
      if(key>lastAlert) lastAlert=key;
    }
    note(data.synthetic?'Generated example · prices, trades and signals are simulated.':
      source()==='archive'?'Historical NIFTY index candles. Option strikes are indicative. No historical chain or futures observations are inferred.':
      isKite()?'Kite quotes update separately from closed-bar signals. Keep this tab open to collect snapshots.':'Imported replay · no live alerts.');
    render();
  }catch(e){
    data=null;live=null;stop();$('desk').hidden=true;
    note(e.message+(auto?' Watching paused. Refresh to retry.':''),true);
  } finally {
    loading=false;setControls();
  }
}
$('source').onchange=()=>{
  stop();data=null;live=null;snapshots.clear();$('desk').hidden=true;
  $('fileBox').hidden=source()!=='file';
  $('dateBox').hidden=source()!=='archive';
  if(source()==='file'||isKite()) {
    note(isKite()?'Select Refresh to read Kite market data. No orders are sent.':'Choose a saved replay JSON.');
    setControls();
  } else scan();
};
$('day').onchange=$('file').onchange=$('scan').onclick=()=>scan();
function save(name,body,type) {
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([body],{type}));
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),3000);
}
$('save').onclick=()=>save('nifty-'+data.day+'.json',JSON.stringify({
  day:data.day,lot:data.lot,expiry:data.expiry,synthetic:!!data.synthetic,frames:data.frames.slice(0,cursor+1)
}),'application/json');
$('csv').onclick=()=>{
  const session={frames:data.frames.slice(0,cursor+1)};
  const lines=['day,source,rule,time_ist,signal,contract_side,strike,expiry,index_close,reference_quote,reason'];
  for (const a of decisions(session,$('rule').value)) {
    if(!a.event) continue;
    const p=a.position;
    lines.push([data.day,data.synthetic?'demo':source(),$('rule').value,a.time,a.action,p.right,p.strike,
      data.expiry||'',a.close,a.quote??'','"'+a.reason+'"'].join(','));
  }
  save('signals-'+data.day+'.csv',lines.join('\r\n'),'text/csv');
};
setInterval(()=>{
  if(!loading&&isKite()&&current()&&(
      (expired()&&!$('stamp').textContent.startsWith('Stale'))||
      (!hot()&&$('sync').textContent.includes('Chain as of')))) render();
},1000);
window.addEventListener('pagehide',stop);
scan();

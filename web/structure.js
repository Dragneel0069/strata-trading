// NIFTY desk computations. Every function accepts a prefix ending at the observation time.
const sum = xs => xs.reduce((a,b) => a + b, 0);
const maxBy = (xs, key) => xs.reduce((a,b) => !a || key(b) > key(a) ? b : a, null);
const finite = Number.isFinite;
const pos = v => finite(v) && v > 0;
const natural = v => Number.isSafeInteger(v) && v >= 0;
const minutes = t => 60 * Number(t.slice(0,2)) + Number(t.slice(3));
const timeOf = t => [Math.floor(t/60),t%60].map(v => String(v).padStart(2,'0')).join(':');
const validDate = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) &&
  finite(Date.parse(d)) && new Date(d).toISOString().slice(0,10) === d;
const msYear = 365 * 86400000;
const normal = x => Math.exp(-x*x/2) / Math.sqrt(2*Math.PI);
function cdf(x) {
  const a = Math.abs(x), t = 1/(1+0.2316419*a);
  const tail = normal(a)*t*(0.31938153+t*(-0.356563782+t*(1.781477937+t*(-1.821255978+1.330274429*t))));
  return x >= 0 ? 1-tail : tail;
}

// European option approximation, continuous interest, zero dividends. IV is a fraction.
export function greeks(s,k,t,v,call=true,rate=0.06) {
  const root = Math.sqrt(t), disc = Math.exp(-rate*t), sign = call ? 1 : -1;
  const d = (Math.log(s/k)+(rate+v*v/2)*t)/(v*root), e = d-v*root;
  const delta = sign*cdf(sign*d), adj = sign*disc*cdf(sign*e);
  return {
    price: s*delta-k*adj, delta, gamma: normal(d)/(s*v*root),
    theta: (-s*normal(d)*v/(2*root)-rate*k*adj)/365,
    vega: s*normal(d)*root/100
  };
}

function priceOf(leg) {
  if (pos(leg.bid) && leg.ask >= leg.bid) return (leg.bid+leg.ask)/2;
  return leg.price;
}
function model(leg,s,k,t,call,rate) {
  if (!(t > 0)) return {};
  let iv = leg.iv;
  if (!iv) {
    const price = priceOf(leg);
    let low = .005, high = 4;
    const value = v => greeks(s,k,t,v,call,rate).price;
    if (!pos(price) || price <= value(low) || price >= value(high)) return {};
    for (let j=0; j<28; j++) {
      const mid = (low+high)/2;
      if (value(mid) < price) low = mid;
      else high = mid;
    }
    iv = (low+high)/2;
  }
  return { ...greeks(s,k,t,iv,call,rate), iv };
}

export function validate(session) {
  const fail = msg => { throw Error(msg); };
  const {day, expiry, frames, lot} = session || {};
  if (!validDate(day) || (expiry != null && (!validDate(expiry) || expiry < day)))
    fail('Invalid session date or expired series.');
  if (!Array.isArray(frames) || !frames.length || frames.length>72)
    fail('Supply one session of 1–72 completed five-minute bars.');
  for (const [i,b] of frames.entries()) {
    const at = timeOf(560+i*5);
    if (b?.time !== at || ![b.open,b.high,b.low,b.close].every(pos) ||
        b.low>Math.min(b.open,b.close) || b.high<Math.max(b.open,b.close))
      fail('Check the continuous five-minute OHLC series at '+at+' IST.');
    if (b.vix != null && !pos(b.vix)) fail('Invalid VIX at '+at);
    if (b.future && (!pos(b.future.price) || !natural(b.future.oi) ||
        [b.future.bidSize,b.future.askSize].some(v=>v!=null&&!natural(v))))
      fail('Invalid futures snapshot at '+at);
    if (b.prints != null && (!Array.isArray(b.prints) || b.prints.length>5000 ||
        !b.prints.every(p=>pos(p.price)&&natural(p.size)&&p.size>0&&['buy','sell','unknown'].includes(p.side))))
      fail('Invalid futures prints at '+at);
    if (b.sectors != null && (!Array.isArray(b.sectors) || b.sectors.length>50 ||
        !b.sectors.every(r=>typeof r.name==='string' && r.name.length<=48 && finite(r.change))))
      fail('Invalid sector returns at '+at);
    if (b.flows && (!validDate(b.flows.asOf) || b.flows.asOf>=day ||
        !finite(b.flows.fii) || !finite(b.flows.dii)))
      fail('Use institutional net flows published before this session.');
    if (b.news != null && (!Array.isArray(b.news)||b.news.length>40||
        !b.news.every(n=>typeof n.title==='string'&&n.title.length<=240&&
          typeof n.source==='string'&&n.source.length<=80 && ['news','calendar'].includes(n.kind))))
      fail('Invalid session news or event at '+at);
    if (b.chain == null) continue;
    if (!expiry || !natural(lot) || !lot || !Array.isArray(b.chain) || !b.chain.length || b.chain.length>250)
      fail('A chain needs one expiry, lot size and 1–250 strikes.');
    const seen = new Set();
    for (const r of b.chain) {
      if (!pos(r.strike)||seen.has(r.strike)) fail('Check for duplicate or invalid strikes at '+at);
      seen.add(r.strike);
      for (const leg of [r.call,r.put]) {
        if (!natural(leg?.oi) || [leg.price,leg.bid,leg.ask].some(x=>x!=null&&!pos(x)) ||
            (leg.iv!=null&&(!pos(leg.iv)||leg.iv>4)) || (leg.ask!=null&&leg.bid>leg.ask) ||
            (leg.volume!=null&&!natural(leg.volume))) fail('Invalid option quote or OI at '+at);
      }
    }
  }
  return session;
}

export function chainStats(session, i, lookback=5, rate=.06) {
  const b = session.frames[i], s=b.close;
  if (!b.chain?.length) return null;
  const prev = session.frames[i-lookback/5]?.chain;
  const old = new Map((prev||[]).map(r=>[r.strike,r]));
  const t = (Date.parse(session.expiry+'T15:30:00+05:30') -
    Date.parse(session.day+'T'+b.time+':00+05:30'))/msYear;
  const rows = b.chain.map(r=>{
    const k = r.strike, earlier = old.get(k);
    const side = name => {
      const leg = r[name];
      return { ...leg, ...model(leg,s,k,t,name==='call',rate),
        change: earlier ? leg.oi - earlier[name].oi : null };
    };
    return {strike:k, call:side('call'), put:side('put')};
  }).sort((a,b)=>a.strike-b.strike);
  const calls = sum(rows.map(r=>r.call.oi)), puts = sum(rows.map(r=>r.put.oi));
  const atm = maxBy(rows, r=>-Math.abs(s-r.strike)+(r.strike>=s ? 1e-8 : 0));
  const wall = (name,above) => maxBy(rows.filter(r=>r[name].oi>0 &&
    (above ? r.strike>=s : r.strike<=s)), r=>r[name].oi)?.strike;
  const pain = calls+puts ? maxBy(rows, p=>-sum(rows.map(r=>
    r.call.oi*Math.max(0,p.strike-r.strike)+r.put.oi*Math.max(0,r.strike-p.strike))))?.strike : null;
  const both = r=>pos(r.call.iv)&&pos(r.put.iv);
  const complete = rows.every(r=>(r.call.oi===0 || pos(r.call.iv)) && (r.put.oi===0 || pos(r.put.iv)));
  // OI counts underlying units. Signed scenario: long calls, short puts. INR per 1% move.
  function exposure(r,x) {
    const g = leg=>leg.oi ? greeks(x,r.strike,t,leg.iv,true,rate).gamma*leg.oi : 0;
    return (g(r.call)-g(r.put))*x*x*.01;
  }
  for (const r of rows) r.gex = finite(exposure(r,s)) ? exposure(r,s) : null;
  const total = x=>sum(rows.map(r=>exposure(r,x)));
  const gex = complete && calls+puts ? total(s) : null;
  let flip = null;
  if (finite(gex)) {
    let lo=s*.95, left=total(lo);
    for (let j=1;j<=80;j++) {
      const hi=s*(.95+.1*j/80), right=total(hi);
      if (left*right<0 || (right===0&&left!==0)) {
        let a=lo,c=hi;
        for(let m=0;m<18;m++) {
          const mid=(a+c)/2;
          if(total(mid)*left>0) a=mid; else c=mid;
        }
        if (flip===null || Math.abs(c-s)<Math.abs(flip-s)) flip=c;
      }
      lo=hi; left=right;
    }
  }
  const iv=both(atm)?(atm.call.iv+atm.put.iv)/2:null;
  const otmPut=maxBy(rows.filter(r=>r.strike<s && pos(r.put.iv)), r=>r.strike);
  const otmCall=maxBy(rows.filter(r=>r.strike>s && pos(r.call.iv)), r=>-r.strike);
  const matched=rows.filter(r=>r.call.change!=null);
  const changes = name=>matched.length?sum(matched.map(r=>r[name].change)):null;
  const movers=matched.flatMap(r=>['call','put'].map(name=>({
    strike:r.strike, side:name==='call'?'CE':'PE', change:r[name].change
  }))).filter(r=>r.change).sort((a,b)=>Math.abs(b.change)-Math.abs(a.change));
  return {rows, calls, puts, pcr:calls?puts/calls:null, atm, pain, gex, flip, iv,
    putWall:wall('put',false), callWall:wall('call',true), movers,
    callChange:changes('call'), putChange:changes('put'), matched:matched.length,
    key:finite(gex)?maxBy(rows,r=>Math.abs(r.gex))?.strike:null,
    skew:otmPut&&otmCall?otmPut.put.iv-otmCall.call.iv:null,
    move:iv?s*iv*Math.sqrt(t):null};
}

export function flow(frames) {
  const last = frames.at(-1), f=last.future;
  const first=frames.find(b=>b.future);
  const prints=frames.flatMap(b=>b.prints||[]);
  const levels=new Map();
  let delta=0, unknown=0;
  for (const p of prints) {
    const k=5*Math.floor(p.price/5);
    levels.set(k,(levels.get(k)||0)+p.size);
    if (p.side==='unknown') unknown+=p.size;
    else delta+=p.size*(p.side==='buy'?1:-1);
  }
  const poc=maxBy([...levels],x=>x[1])?.[0];
  const mean=prints.length?sum(prints.map(p=>p.size))/prints.length:0;
  const big=prints.filter(p=>p.size>=3*mean);
  const clusters=new Map();
  for (const p of big) {
    const k=10*Math.floor(p.price/10);
    const c=clusters.get(k)||{level:k,buy:0,sell:0,unknown:0,count:0};
    c[p.side]+=p.size; c.count++;
    clusters.set(k,c);
  }
  const out={poc,delta:prints.length?delta:null,unknown,prints:prints.length,
    coverage:frames.filter(b=>b.prints!=null).length,
    clusters:[...clusters.values()].sort((a,b)=>(b.buy+b.sell+b.unknown)-(a.buy+a.sell+a.unknown))};
  if (!f) return out;
  const oi=f.oi-first.future.oi, price=f.price-first.future.price;
  const spot=last.close-first.close, total=f.bidSize+f.askSize;
  const read=!price||!oi?'Neutral':price>0 ?
    (oi>0?'Long buildup':'Short covering'):(oi>0?'Short buildup':'Long unwinding');
  return {...out, basis:f.price-last.close, price, oi, read, since:first.time,
    alignment:!price||!spot?'Flat':price*spot>0?'Confirming':'Diverging',
    imbalance:total?(f.bidSize-f.askSize)/total:null};
}

export function aggregate(frames, interval=5) {
  const n=interval/5, bars=[];
  if (![1,3,6,12].includes(n)) throw Error('Invalid interval.');
  for (let i=0;i+n<=frames.length;i+=n) {
    const part=frames.slice(i,i+n);
    bars.push({open:part[0].open,close:part.at(-1).close,time:part.at(-1).time,
      high:Math.max(...part.map(b=>b.high)),low:Math.min(...part.map(b=>b.low))});
  }
  return bars;
}

function ema(bars,n) {
  let value=0;
  return bars.map((b,i)=>{
    if (i<n) value+=b.close/n;
    else value+=2*(b.close-value)/(n+1);
    return i<n-1?null:value;
  });
}

// A pivot is available at i, three completed candles after the candidate.
// Structure breaks need a close through a confirmed pivot. Wicks alone are sweeps.
export function structure(bars) {
  let high=null, low=null, trend=0;
  const fast=ema(bars,5), slow=ema(bars,13);
  return bars.map((b,i)=>{
    const at=i-3, pivot=bars[at], marks=[];
    if (i>=6) {
      const rest=bars.slice(i-6,i+1).filter((_,j)=>j!==3);
      if (rest.every(r=>r.high<pivot.high)) {
        high=pivot.high;
        marks.push({label:'High',level:high,at});
      }
      if (rest.every(r=>r.low>pivot.low)) {
        low=pivot.low;
        marks.push({label:'Low',level:low,at});
      }
    }
    let shift=0;
    if(high!=null && b.close>high) shift=1;
    else if(low!=null && b.close<low) shift=-1;
    if(shift) {
      const label=trend && shift!==trend?'CHoCH':'BOS';
      marks.push({label:label+(shift===1?' ↑':' ↓'),level:shift>0?high:low,at:i});
      trend=shift;
      if(shift>0) high=null; else low=null;
    } else {
      if(high!=null&&b.high>high&&b.close<high) marks.push({label:'Sweep ↓',level:high,at:i});
      if(low!=null&&b.low<low&&b.close>low) marks.push({label:'Sweep ↑',level:low,at:i});
    }
    const prev=bars[i-2];
    if (prev && (prev.high<b.low||prev.low>b.high)) {
      const up=prev.high<b.low;
      marks.push({label:up?'FVG ↑':'FVG ↓',level:up?b.low:b.high,at:i});
    }
    return {...b,marks,trend,shift,highLevel:high,lowLevel:low,fast:fast[i],slow:slow[i],
      vote:slow[i]==null?0:Math.sign(fast[i]-slow[i])};
  });
}

export function decisions(session, rule='ema') {
  if (!['ema','break','flow'].includes(rule)) throw Error('Invalid rule.');
  const bars=structure(session.frames);
  let open=null;
  return bars.map((b,i)=>{
    const prev=session.frames[i-1], f=session.frames[i].future;
    let vote=b.vote, reason='EMA 5 / 13';
    if (rule==='break') {
      vote=b.shift;
      reason='Confirmed structure break';
    }
    if (rule==='flow') {
      const dir=prev?.future && f && f.oi>prev.future.oi ? Math.sign(f.price-prev.future.price):0;
      vote=dir && b.vote===dir && b.trend===dir?dir:0;
      reason='EMA, structure and five-minute futures buildup';
    }
    const end=b.time==='15:15';
    let action=open?'HOLD':'WAIT', position=open, event=null;
    if(open&&(end||vote===-open.side)) {
      action='SELL'; event='exit'; open=null;
      reason=end?'15:15 session exit':'Opposite signal';
    } else if (!open&&!end&&vote) {
      action='BUY'; event='entry';
      open=position={side:vote, strike:Math.floor((b.close+25)/50)*50, right:vote===1?'CE':'PE',entry:b.time};
    } else if (end) reason='Session closed';
    else if (open) reason='No opposite signal';
    else if (rule==='flow'&&(!prev?.future||!f)) reason='Needs consecutive futures snapshots';
    else reason=rule!=='break'&&b.slow===null?'EMA warm-up':'No qualifying signal';
    const row=session.frames[i].chain?.find(r=>r.strike===position?.strike);
    const leg=position?.side===1?row?.call:row?.put;
    return {time:b.time, action, position, event, reason, vote, close:b.close,
      quote:event==='entry'?leg?.ask:event==='exit'?leg?.bid:null};
  });
}

export function sample() {
  const day='2026-12-18',expiry='2026-12-22',frames=[];
  let close=25640;
  for(let i=0;i<72;i++) {
    const time=timeOf(560+i*5),open=close;
    close=25640+Math.round(60*Math.sin(i/5)+19*Math.sin(i/1.5)+i*1.5);
    const t=(Date.parse(expiry+'T15:30:00+05:30')-Date.parse(day+'T'+time+':00+05:30'))/msYear;
    const price=close+14+Math.round(4*Math.sin(i/2));
    const chain=Array.from({length:17},(_,j)=>{
      const strike=25300+j*50;
      const side=(call)=>{
        const iv=.146+(strike-close)**2/10000000+(call?0:.012);
        const mid=greeks(close,strike,t,iv,call).price;
        const strength=call?j===11?7:1:j===6?6:1;
        return {oi:65*Math.round(strength*(5200+1600*Math.cos(i/7+j+(call?0:2)))),
          bid:Math.max(.05,mid-.45),ask:mid+.45,iv};
      };
      return {strike,call:side(true),put:side(false)};
    });
    const prints=Array.from({length:9},(_,j)=>({price:price+j-5,size:65*(j===2&&i%3===0?25:j%3+1),
      side:(i+j)%5< (close>open?4:1)?'buy':'sell'}));
    frames.push({time,open,high:Math.max(open,close)+2+i%5,low:Math.min(open,close)-3-i%4,close,
      future:{price,oi:2650000+650*i+Math.round(4500*Math.cos(i/3)),bidSize:910+i,askSize:845},
      sectors:['Bank','IT','Pharma','Auto','Metal','FMCG','Realty','Energy'].map((name,n)=>({
        name,change:1.2*Math.sin(i/9+n)
      })),
      flows:{asOf:'2026-12-17',fii:-843.25,dii:1062.66},
      news:i===4?[{kind:'calendar',title:'Example event · 11:00 economic release',source:'Demo calendar'}]:
        i===20?[{kind:'news',title:'Example release · manufacturing survey published',source:'Demo wire'}]:[],
      vix:14.3+Math.cos(i/7),chain,prints});
  }
  return {day,expiry,lot:65,frames,synthetic:true};
}

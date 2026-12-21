// Run with node --experimental-default-type=module qa/structure.mjs
import * as desk from '../web/structure.js';

function check(value, label) {
  if (!value) throw Error(label);
  console.log('PASS', label);
}
function rejects(change) {
  const d=desk.sample();
  change(d);
  try { desk.validate(d); return false; } catch { return true; }
}
const d=desk.validate(desk.sample());
const closeTo=(a,b)=>Math.abs(a-b)<1e-4;
const g=desk.greeks(100,100,1,.2,true,.05);
check(closeTo(g.price,10.45058)&&closeTo(g.delta,.63683)&&closeTo(g.gamma,.018762),'European call benchmark');
const c=desk.chainStats(d,48,5);
check(c.rows.length===17&&c.callWall===25850&&c.putWall===25600,'Separate call and put walls');
check(closeTo(c.pcr,.87767487)&&c.pain!=null&&c.matched===17,'PCR, matched chain and max pain');
check(c.gex>0&&closeTo(c.flip,25255.22994),'Signed GEX and flip search');
const j=desk.sample();
const atm=j.frames[48].chain.find(r=>r.strike===c.atm.strike);
delete atm.call.iv;
check(closeTo(desk.chainStats(j,48).atm.call.iv,c.atm.call.iv),'IV inversion using midpoint');
delete atm.call.ask;
check(desk.chainStats(j,48).gex===null,'Unknown IV disables aggregate exposure');
check(desk.chainStats(d,1,15).callChange===null,'No invented prior snapshot');
check(desk.aggregate(d.frames.slice(0,8),15).length===2,'Only completed aggregates');
check(!desk.structure(d.frames.slice(0,7)).some(b=>b.marks.some(m=>m.label==='High')),'Pivot not visible before confirmation');
check(desk.structure(d.frames.slice(0,8)).at(-1).marks[0].label==='High','Swing published three candles later');
for(const rule of ['ema','break','flow']) {
  const all=desk.decisions(d,rule);
  const events=all.filter(b=>b.event);
  check(events.length>=2 && events.length%2===0,rule+' · '+events.length+' signal events');
  check(events.every((b,i)=>i%2?b.action==='SELL'&&b.position===events[i-1].position:b.action==='BUY'),
    rule+' · closes the original long option');
  let same=true;
  for(let n=1;n<=d.frames.length;n++) {
    const prefix=desk.decisions({frames:d.frames.slice(0,n)},rule);
    same=same&&JSON.stringify(prefix)===JSON.stringify(all.slice(0,n));
  }
  check(same,rule+' · all 72 prefixes match');
  check(!all.at(-1).position||all.at(-1).event==='exit',rule+' · flat at 15:15');
}
const demo=desk.decisions(d);
check(demo[12].action==='BUY'&&demo[12].position.right==='CE'&&demo.at(-1).action==='SELL','EMA entry and clock exit');
const missing={frames:d.frames.map(({time,open,high,low,close})=>({time,open,high,low,close}))};
check(desk.chainStats(missing,4)===null&&!desk.decisions(missing,'flow').some(a=>a.event),'No derivatives invented from OHLC');
const flow=desk.flow([{prints:[{price:100,size:8,side:'buy'},{price:101,size:3,side:'sell'},{price:120,size:5,side:'unknown'}]}]);
check(flow.poc===100&&flow.delta===5&&flow.unknown===5,'POC, classified delta and unknown trades');
check(desk.flow(missing.frames).delta===null,'Missing tape is unavailable');
check(rejects(x=>x.frames.splice(1,1)),'Reject a missing candle');
check(rejects(x=>x.frames[0].chain.push(x.frames[0].chain[0])),'Reject duplicate strikes');
check(rejects(x=>x.frames[0].chain[0].call.oi=-2),'Reject negative OI');
check(rejects(x=>x.frames[0].chain[0].put.bid=1e6),'Reject crossed book');
check(rejects(x=>x.expiry='2025-01-01'),'Reject expired chain');
check(rejects(x=>x.frames[1].flows.asOf=x.day),'Reject same-day institutional totals');
check(rejects(x=>x.frames[0].news=[{kind:'unknown'}]),'Reject malformed event');

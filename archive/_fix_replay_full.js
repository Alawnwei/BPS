// ============================================================
// BPS 2026-09-03 修复端到端验证 — 81靴全量重放 + Side 迁移按钮全流程
// 运行: node _fix_replay_full.js
// 断言: ①rebuildObservedSideData 全量补齐后 mainSide/双侧命中率与审计值一致
//       ②verdict 按主押侧分线(打闲天下第一押闲 50% 线) ③展示文案存在
// ============================================================
var fs = require('fs');
var path = require('path');
var html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
var match = html.match(/<script>([\s\S]*)<\/script>/);
if (!match) { console.error('No script tag'); process.exit(1); }

var results = { pass: 0, fail: 0, bugs: [] };
function test(name, fn) {
  try { fn(); results.pass++; console.log('  PASS: ' + name); }
  catch(e) { results.fail++; results.bugs.push({ name: name, error: e.message }); console.log('  FAIL: ' + name + ' — ' + e.message); }
}
function assert(c, msg) { if (!c) throw new Error(msg || 'assertion failed'); }
function assertNear(a, b, tol, msg) { if (Math.abs(a - b) > tol) throw new Error((msg||'') + ' expected ~' + b + ' got ' + a); }
function assertEquals(a, b, msg) { if (a !== b) throw new Error((msg||'') + ' expected '+JSON.stringify(b)+' got '+JSON.stringify(a)); }

function mkEl() { return { style:{}, textContent:'', innerHTML:'', value:'', className:'', checked:false, scrollTop:0, scrollLeft:0, scrollHeight:0, scrollWidth:0, display:'', href:'', download:'', type:'', accept:'', files:null, classList:{add:function(){},remove:function(){},toggle:function(){},contains:function(){return false}}, addEventListener:function(){},removeEventListener:function(){},querySelectorAll:function(){return[]},querySelector:function(){return null},appendChild:function(){},setAttribute:function(){},getAttribute:function(){return null},closest:function(){return null},focus:function(){},blur:function(){},insertAdjacentHTML:function(){},replaceChildren:function(){},click:function(){} }; }
global.document = { getElementById: mkEl, querySelector: function(){return null}, querySelectorAll: function(){return[]}, createElement: mkEl, createTextNode: function(t){return{textContent:t,nodeType:3}}, body: {appendChild:function(){},style:{},scrollTop:0}, addEventListener:function(){}, head:{appendChild:function(){}} };
global.localStorage = { getItem:function(k){return this._d?this._d[k]||null:null}, setItem:function(k,v){if(!this._d)this._d={};this._d[k]=v}, removeItem:function(k){if(this._d)delete this._d[k]}, _d:{} };
var mw = { addEventListener:function(){},removeEventListener:function(){},showSaveFilePicker:null,showOpenFilePicker:null,location:{href:'',reload:function(){}},navigator:{},performance:{now:function(){return Date.now()}},requestAnimationFrame:function(fn){return setTimeout(fn,0)},cancelAnimationFrame:function(id){clearTimeout(id)},alert:function(){},confirm:function(){return true},Blob:function(){},URL:{createObjectURL:function(){return''},revokeObjectURL:function(){}},fetch:function(){return Promise.reject(new Error())},indexedDB:null,localStorage:global.localStorage,document:global.document };
mw.self=mw; global.window=mw;
for(var k in mw){if(!global[k])global[k]=mw[k];}
global.setTimeout=setTimeout;global.setInterval=setInterval;global.clearInterval=clearInterval;
global.showSaveFilePicker=null;global.showOpenFilePicker=null;
var _l=console.log,_w=console.warn,_e=console.error;
console.log=function(){};console.warn=function(){};console.error=function(){};
var jsCode = match[1];
jsCode = jsCode.replace(/\blet\b/g, 'var').replace(/\bconst\b/g, 'var');
eval(jsCode);
console.log=_l;console.warn=_w;console.error=_e;

var BACKUP = process.argv[2] || path.join(__dirname, 'data', 'obs-backup-2026-08-31-靴81.json');
console.log('=== 2026-09-03 端到端验证 (81靴) ===');
initState();
state.observationMode = true;
for (var sk in state.strategyEnabled) state.strategyEnabled[sk] = true;

// 构造与 importObservedData 相同的观察靴结构
var data = JSON.parse(fs.readFileSync(BACKUP, 'utf8'));
var shoes = (data.shoes || []).map(function(s) {
  var road = Array.isArray(s.road) ? s.road : (Array.isArray(s.roadSummary) ? s.roadSummary : []);
  return { id: s.id, date: s.date || '', rounds: s.rounds != null ? s.rounds : road.length, road: road.slice(0, 200),
    threeRoadState: {}, strategyStats: {}, analysis: Array.isArray(s.analysis) ? s.analysis : [], sessionLog: [] };
});
console.log('shoes loaded: ' + shoes.length);

function findStrat(stats, name) {
  for (var i = 0; i < stats.strategies.length; i++) if (stats.strategies[i].strategy === name) return stats.strategies[i];
  return null;
}

console.log('--- E: rebuildObservedSideData 全量重放 (需1-3分钟) ---');
test('E1 迁移后每靴 analysis 均含 side 字段', function() {
  state.observedShoes = shoes;
  state._obsAutoBackup = false;
  rebuildObservedSideData();
  var missing = 0, totalAnalysis = 0;
  for (var i = 0; i < state.observedShoes.length; i++) {
    var al = state.observedShoes[i].analysis || [];
    totalAnalysis += al.length;
    for (var j = 0; j < al.length; j++) if (al[j].bTotal === undefined || al[j].pTotal === undefined) missing++;
  }
  console.log('   靴=' + state.observedShoes.length + ' 分析条目=' + totalAnalysis + ' 缺side=' + missing);
  assertEquals(missing, 0);
});
test('E2 打闲天下第一 100%押闲, 总命中≈50.07, mainSide=P', function() {
  var stats = compileAllObservedStats();
  var s = findStrat(stats, '打闲天下第一');
  assert(s, '策略缺失');
  assertEquals(s.mainSide, 'P');
  assertEquals(s.bTotal, 0);
  assertNear(s.hitRate, 50.07, 0.2, 'hitRate ');
  assertNear(s.pHitRate, 50.07, 0.2, 'pHitRate ');
});
test('E3 三珠跳式 ≈57.5%/421, 双侧均过各自盈亏线(观察中)', function() {
  var stats = compileAllObservedStats();
  var s = findStrat(stats, '三珠跳式');
  assert(s, '策略缺失');
  assertNear(s.hitRate, 57.48, 0.3, 'hitRate ');
  assert(s.bHitRate > 51.28 && s.pHitRate > 50, '单侧未超盈亏线 b=' + s.bHitRate + ' p=' + s.pHitRate);
  var v = getObsStrategyVerdict(s);
  console.log('   三珠跳式 verdict: ' + v.label + ' | ' + v.title);
});
test('E4 排排连 庄向46.8%(拉垮) vs 闲向58.8% 被 side 口径暴露', function() {
  var stats = compileAllObservedStats();
  var s = findStrat(stats, '排排连高端玩法');
  assert(s, '策略缺失');
  assertNear(s.bHitRate, 46.84, 1.5, 'bHitRate ');
  assertNear(s.pHitRate, 58.79, 1.5, 'pHitRate ');
  assertEquals(s.mainSide, 'P');
});
test('E5 打闲天下第一 verdict 按押闲线(50%)判定', function() {
  var stats = compileAllObservedStats();
  var s = findStrat(stats, '打闲天下第一');
  var v = getObsStrategyVerdict(s);
  assert(v.title.indexOf('押闲口径') !== -1, 'title=' + v.title);
});
test('E6 双跳追踪庄向 39.7% 接近单侧定论无效(总命中率不再掩盖)', function() {
  var stats = compileAllObservedStats();
  var s = findStrat(stats, '双跳追踪');
  assert(s, '策略缺失');
  assertNear(s.bHitRate, 39.66, 1.5, 'bHitRate ');
  assertNear(s.pHitRate, 55.33, 1.5, 'pHitRate ');
});
test('E7 UI 展示文案/标记存在(马丁缆/重放按钮/三路验证不计票)', function() {
  assert(html.indexOf('重放补 Side 数据') !== -1);
  assert(html.indexOf('⚠️马丁缆') !== -1);
  assert(html.indexOf('辅助·不计票') !== -1);
  assert(html.indexOf('押闲口径(无佣金)') !== -1);
  assert(html.indexOf('主押侧盈亏线') !== -1);
});
test('E8 引擎建议流未被仲裁改动影响(37策略总量与审计一致)', function() {
  var stats = compileAllObservedStats();
  assertEquals(stats.strategies.length, 37);
  assert(stats.totalRounds >= 4976, 'totalRounds=' + stats.totalRounds);
});

console.log('\n=== 结果: Pass:' + results.pass + ' Fail:' + results.fail + ' ===');
results.bugs.forEach(function(b) { console.log('BUG: ' + b.name + ': ' + b.error); });
process.exit(results.fail > 0 ? 1 : 0);

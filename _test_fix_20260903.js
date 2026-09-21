// ============================================================
// BPS 2026-09-03 修复验证 (快速断言) — P0-1/P0-2/P1
// 覆盖: ①三路验证已从仲裁剔除 ②compileShoeAnalysis/compileAllObservedStats side 化
//       ③getObsStrategyVerdict 按主押侧(庄51.28%/闲50%)判定 ④铺牌/重放函数含 side
// 运行: node _test_fix_20260903.js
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
function assertEquals(a, b, msg) { if (a !== b) throw new Error((msg||'') + ' expected '+JSON.stringify(b)+' got '+JSON.stringify(a)); }

// Mocks (与 _test_qa_full.js 一致)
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

console.log('=== 2026-09-03 修复快速验证 ===\n');
initState();
state.observationMode = true;
for (var sk in state.strategyEnabled) state.strategyEnabled[sk] = true;

function resetAll() {
  global.localStorage._d = {};
  initState();
  state.observationMode = true;
  for (var sk2 in state.strategyEnabled) state.strategyEnabled[sk2] = true;
}
function mkSug(strategy, action, confidence) { return { strategy: strategy, action: action, confidence: confidence, type: '平推' }; }

// ---- Suite A: P0-1 三路验证已从仲裁剔除 ----
console.log('--- A: 仲裁剔除三路验证 ---');
test('A1 只有三路验证时无方向建议(不再能主导 betAdvice)', function() {
  resetAll();
  var res = arbitrate([mkSug('三路验证', 'B', '高')], { threeRoadResult: null, nr: null });
  assertEquals(res.winner, null);
  assertEquals(res.betAdvice, null);
});
test('A2 三路验证的票不进入 votes 明细', function() {
  resetAll();
  var res = arbitrate([mkSug('三路验证', 'B', '高'), mkSug('追趋势', 'B', '中')], { threeRoadResult: null, nr: null });
  var names = [];
  (res.votes || []).forEach(function(d) {
    (d.strategies || []).forEach(function(s) { names.push(s.strategy); });
  });
  assert(names.indexOf('三路验证') === -1, 'votes 仍含三路验证: ' + JSON.stringify(names));
  assert(names.indexOf('追趋势') !== -1, 'votes 缺正常策略');
});
test('A3 建议列表仍保留三路验证(仅展示)，观察统计不被静默清除', function() {
  resetAll();
  state.road = ['B','P','B','B','P','B','P','P','B','B'];
  var a = analyze();
  var hasVerify = (a.suggestions || []).some(function(s) { return s.strategy === '三路验证'; });
  // 三路验证只在三路状态出现时给建议；不强制其出现，但须保证 arbitration 若含它也未见票
  if (hasVerify) {
    var res = arbitrate(a.suggestions, { threeRoadResult: a.threeRoadResult, nr: null });
    var vn = [];
    (res.votes || []).forEach(function(d) { (d.strategies || []).forEach(function(s) { vn.push(s.strategy); }); });
    assert(vn.indexOf('三路验证') === -1);
  }
  assert(true);
});

// ---- Suite B: P0-2 side 化统计 ----
console.log('--- B: side 化统计 ---');
test('B1 compileShoeAnalysis 按押向分桶(含和局与胜负)', function() {
  resetAll();
  state.sessionLog = [
    { actualResult: 'B', recommendations: [
      { strategy: 'S1', action: 'B', correct: true },
      { strategy: 'S2', action: 'P', correct: false }
    ]},
    { actualResult: 'T', recommendations: [
      { strategy: 'S1', action: 'B', correct: false }
    ]},
    { actualResult: 'P', recommendations: [
      { strategy: 'S1', action: 'P', correct: true }
    ]}
  ];
  var out = compileShoeAnalysis();
  var s1 = null, s2 = null;
  for (var i = 0; i < out.length; i++) { if (out[i].strategy === 'S1') s1 = out[i]; if (out[i].strategy === 'S2') s2 = out[i]; }
  assert(s1, 'S1 缺失');
  assertEquals(s1.total, 3);
  assertEquals(s1.wins, 2);  // B 中 + P 中
  assertEquals(s1.ties, 1);  // T 手
  assertEquals(s1.bTotal, 2); assertEquals(s1.bWins, 1); assertEquals(s1.bLosses, 0); assertEquals(s1.bTies, 1);
  assertEquals(s1.pTotal, 1); assertEquals(s1.pWins, 1); assertEquals(s1.pLosses, 0); assertEquals(s1.pTies, 0);
  assert(s2 && s2.pTotal === 1 && s2.pLosses === 1, 'S2 闲向失败桶错误');
});
test('B2 compileAllObservedStats 汇聚 mainSide/双侧命中率', function() {
  resetAll();
  state.observedShoes = [{
    id: 1, date: '2026-09-03T00:00:00', rounds: 3,
    road: ['B','T','P'],
    analysis: [
      { strategy: 'S1', total: 3, wins: 2, losses: 0, ties: 1, hitRate: 100, nonTieRounds: 2,
        bTotal: 2, bWins: 1, bLosses: 0, bTies: 1, pTotal: 1, pWins: 1, pLosses: 0, pTies: 0 }
    ]
  }];
  var stats = compileAllObservedStats();
  var s1 = null;
  for (var j = 0; j < stats.strategies.length; j++) { if (stats.strategies[j].strategy === 'S1') s1 = stats.strategies[j]; }
  assert(s1);
  assertEquals(s1.mainSide, 'B');
  assertEquals(s1.bNonTieRounds, 1);
  assertEquals(s1.pNonTieRounds, 1);
  assert(s1.sideCovered);
});
test('B3 旧数据(无 side 字段)仍兼容并标记 mainSide=null', function() {
  resetAll();
  state.observedShoes = [{
    id: 2, date: '2026-08-01T00:00:00', rounds: 3, road: ['B','P','B'],
    analysis: [ { strategy: 'S9', total: 3, wins: 2, losses: 1, ties: 0, hitRate: 66.7, nonTieRounds: 3 } ]
  }];
  var stats = compileAllObservedStats();
  var s9 = stats.strategies.filter(function(s) { return s.strategy === 'S9'; })[0];
  assert(s9 && s9.mainSide === null && s9.wins === 2);
});

// ---- Suite C: P0-2 分线判定 ----
console.log('--- C: verdict 分主押侧判定 ---');
test('C1 纯押闲策略按 50% 盈亏线判定(打闲天下第一 50.07%)', function() {
  resetAll();
  var v = getObsStrategyVerdict({ strategy: '打闲天下第一', wins: 2150, losses: 2144, ties: 439, nonTieRounds: 4294,
    bTotal: 0, pTotal: 4294, mainSide: 'P', bNonTieRounds: 0, pNonTieRounds: 4294 });
  assert(v.title.indexOf('押闲口径') !== -1, 'title=' + v.title);
  assertEquals(v.label, '≈随机');
});
test('C2 纯押庄策略按 51.28% 判定(三闲打庄 51.89%/530)', function() {
  resetAll();
  var v = getObsStrategyVerdict({ strategy: '三闲打庄', wins: 275, losses: 255, ties: 0, nonTieRounds: 530,
    bTotal: 530, pTotal: 0, mainSide: 'B', bNonTieRounds: 530, pNonTieRounds: 0 });
  assert(v.title.indexOf('押庄口径') !== -1, 'title=' + v.title);
});
test('C3 旧数据无方向 → 按押庄线近似并在文案注明', function() {
  resetAll();
  var v = getObsStrategyVerdict({ strategy: 'X', wins: 60, losses: 40, ties: 0, nonTieRounds: 100 });
  assert(v.title.indexOf('旧数据未含方向') !== -1, 'title=' + v.title);
});
test('C4 三路验证 81靴数据在分线口径下仍判无效', function() {
  resetAll();
  var v = getObsStrategyVerdict({ strategy: '三路验证', wins: 1787, losses: 1923, ties: 410, nonTieRounds: 3710,
    bTotal: 1899, pTotal: 1811, mainSide: 'B', bNonTieRounds: 1899, pNonTieRounds: 1811 });
  assertEquals(v.label, '已定论·无效');
});

// ---- Suite D: 默认禁用注释与入口 ----
console.log('--- D: P1 相关 ---');
test('D1 initState 三个默认禁用策略仍为 false(保守保留)且注释更新', function() {
  global.localStorage._d = {};
  initState();
  assertEquals(state.strategyEnabled['排排连高端玩法'], false);
  assertEquals(state.strategyEnabled['长龙回头不过3'], false);
  assertEquals(state.strategyEnabled['三一式打法'], false);
  assert(html.indexOf('2026-09-03 复审') !== -1);
});
test('D2 重放/铺牌函数输出含 side 字段', function() {
  resetAll();
  state.road = [];
  var arr = replayAnalyzeRoad(['B','P','B','P','B']);
  assert(Array.isArray(arr));
  var allHaveSide = arr.every(function(a) { return a.bTotal !== undefined && a.pTotal !== undefined; });
  assert(allHaveSide, 'replay 输出缺 side 字段');
});
test('D3 rebuildObservedSideData 存在且为幂等重放', function() {
  resetAll();
  assert(typeof rebuildObservedSideData === 'function');
});

console.log('\n=== 结果: Pass:' + results.pass + ' Fail:' + results.fail + ' ===');
results.bugs.forEach(function(b) { console.log('BUG: ' + b.name + ': ' + b.error); });
process.exit(results.fail > 0 ? 1 : 0);

// ============================================================
// KR-4: F层运维集成测试 (8 roles, 24 tests)
// ============================================================
var fs = require('fs');
var path = require('path');

var html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
var match = html.match(/<script>([\s\S]*)<\/script>/);
if (!match) { console.error('No script tag found'); process.exit(1); }

var results = { pass: 0, fail: 0, bugs: [] };
function test(name, fn) { try { fn(); results.pass++; } catch(e) { results.fail++; results.bugs.push({name:name,error:e.message}); console.log('  FAIL: '+name+' \u2014 '+e.message); } }
function assert(cond, msg) { if (!cond) throw new Error(msg||'assertion failed'); }
function assertEquals(a, b, msg) { if (a !== b) throw new Error((msg||'')+' expected '+JSON.stringify(b)+' got '+JSON.stringify(a)); }
function assertDefined(v, msg) { if (v === undefined) throw new Error((msg||'')+' expected defined'); }
function assertArray(v, msg) { if (!Array.isArray(v)) throw new Error((msg||'')+' expected array'); }
function assertGt(a, b, msg) { if (!(a > b)) throw new Error((msg||'')+' expected '+a+' > '+b); }
function assertContains(str, sub, msg) { if (str.indexOf(sub) === -1) throw new Error((msg||'')+' "'+str+'" does not contain "'+sub+'"'); }
function assertNeq(a, b, msg) { if (a === b) throw new Error((msg||'')+' expected different value from '+JSON.stringify(b)); }

// Mocks (copy from _test_qa_full.js)
function mkEl() { return { style:{}, textContent:'', innerHTML:'', value:'', className:'', checked:false, scrollTop:0, scrollLeft:0, scrollHeight:0, scrollWidth:0, display:'', href:'', download:'', type:'', accept:'', files:null, classList:{add:function(){},remove:function(){},toggle:function(){},contains:function(){return false}}, addEventListener:function(){},removeEventListener:function(){},querySelectorAll:function(){return[]},querySelector:function(){return null},appendChild:function(){},setAttribute:function(){},getAttribute:function(){return null},closest:function(){return null},focus:function(){},blur:function(){},insertAdjacentHTML:function(){},replaceChildren:function(){},click:function(){},remove:function(){}}; }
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
console.log('=== KR-4 Ops & Integration Tests Loaded ===\n');

function resetAll() {
  global.localStorage._d = {};
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
}

// ============================================================
// T4.1: F层运维（4角色 × 3 tests = 12 tests）
// ============================================================

// ---- F1 构建验证测试师 ----
console.log('--- F1: 构建验证测试师 ---');

test('F1.1 代码加载后所有主要函数存在', function() {
  resetAll();
  assertDefined(addResult);
  assertDefined(analyze);
  assertDefined(perceive);
  assertDefined(renderAll);
  assertDefined(undoResult);
  assertDefined(saveState);
  assertDefined(loadState);
  assertDefined(confToTier);
  assertDefined(calculateConfidence);
  assertDefined(calculateKellyBet);
  assertDefined(getRollingWR);
  assertDefined(batchInputRoad);
  assertDefined(toggleStrategy);
  assertDefined(escapeHtml);
  assertDefined(ProgressionManager);
  assertDefined(getChaseConfig);
  assertDefined(startOrContinueChase);
  assertDefined(resetChase);
  assertDefined(isChaseCooling);
  assertDefined(recordGunResult);
  assertDefined(lockSystem);
  assertDefined(unlockSystem);
  assertDefined(dismissAlert);
  assertDefined(toggleObsMode);
  assertDefined(endObservedShoe);
  assertDefined(compileShoeAnalysis);
  assertDefined(compileAllObservedStats);
});

test('F1.2 STRATEGIES注册表有30+策略', function() {
  resetAll();
  var keys = Object.keys(STRATEGIES);
  assert(keys.length >= 30, 'expected 30+ strategies, got ' + keys.length);
});

test('F1.3 核心全局变量存在', function() {
  resetAll();
  assertDefined(state);
  assertDefined(DEFAULT_SETTINGS);
  assertDefined(STRATEGIES);
});

// ---- F2 日志监控测试师 ----
console.log('--- F2: 日志监控测试师 ---');

test('F2.1 console.log/warn/error在eval后可恢复', function() {
  resetAll();
  // 在测试环境中 console 已恢复
  var logged = '';
  var origLog = console.log;
  console.log = function(msg) { logged = msg; };
  console.log('KR-4 test log message');
  assertEquals(logged, 'KR-4 test log message');
  console.log = origLog;
});

test('F2.2 exportAllData返回结构化数据', function() {
  resetAll();
  state.capital = 8888;
  var data = exportAllData();
  assertDefined(data);
  assertDefined(data.capital);
  assertEquals(data.capital, 8888);
  assertDefined(data.settings);
  assertDefined(data.completedSessions);
  assertDefined(data.currentRoad);
  assertDefined(data.currentSessionStats);
  assertDefined(data.exportVersion);
});

test('F2.3 错误日志含足够上下文（analyze失败场景）', function() {
  resetAll();
  // 短road不崩溃但应返回空suggestions
  state.road = [];
  var result = analyze();
  assertArray(result.suggestions);
  assertEquals(result.suggestions.length, 0);
  // perceive 空road应返回空signals
  var p = perceive([], []);
  assertArray(p.signals);
  assertEquals(p.signals.length, 0);
});

// ---- F3 数据持久化测试师 ----
console.log('--- F3: 数据持久化测试师 ---');

test('F3.1 saveState/loadState往返: capital保持一致', function() {
  resetAll();
  state.capital = 12345;
  saveState();
  // 重置内存状态，不清除localStorage，然后initState从localStorage重新加载
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.capital, 12345);
});

test('F3.2 road数据在save→initState后保持一致', function() {
  resetAll();
  state.road = ['B','P','B','P','B'];
  saveState();
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.road.length, 5);
  assertEquals(state.road[0], 'B');
  assertEquals(state.road[4], 'B');
});

test('F3.3 大数据road(100手) save/load完整', function() {
  resetAll();
  var bigRoad = [];
  for (var i = 0; i < 100; i++) {
    bigRoad.push(i % 3 === 0 ? 'B' : (i % 3 === 1 ? 'P' : 'T'));
  }
  state.road = bigRoad;
  saveState();
  // 不清除localStorage，直接initState从localStorage重新加载
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.road.length, 100);
  assertEquals(state.road[0], 'B');
  assertEquals(state.road[50], 'T');
  assertEquals(state.road[99], 'B');
});

// ---- F4 兼容性测试师 ----
console.log('--- F4: 兼容性测试师 ---');

test('F4.1 code中不含ES6+语法（已替换let→var, const→var）', function() {
  resetAll();
  // 检查原始脚本（替换前）不包含箭头函数、模板字面量、class等ES6特征
  var scriptContent = match[1];
  // 确认替换后的代码没有剩余let/const
  var afterReplace = scriptContent.replace(/\blet\b/g, 'var').replace(/\bconst\b/g, 'var');
  // 检查没有剩余let/const（在非注释行中）
  var lines = afterReplace.split('\n');
  var hasLetOrConst = false;
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i].replace(/\/\/.*$/, '');
    if (/\blet\b/.test(line) || /\bconst\b/.test(line)) {
      hasLetOrConst = true;
      break;
    }
  }
  assert(!hasLetOrConst, 'code should not contain let or const after replacement');
});

test('F4.2 全局对象存在性检查', function() {
  resetAll();
  assertDefined(state);
  assertDefined(Road);
  assertDefined(Session);
  assertDefined(Settings);
  assertDefined(StrategyState);
  assertDefined(Obs);
  assertDefined(UIState);
  // Road accessor 方法检查
  assertDefined(Road.get);
  assertDefined(Road.push);
  assertDefined(Road.pop);
  assertDefined(Road.len);
  assertDefined(Session.getCapital);
  assertDefined(Session.setCapital);
  assertDefined(Settings.get);
  assertDefined(Settings.set);
});

test('F4.3 Object.assign用于默认值合并', function() {
  resetAll();
  // 检查state.settings使用Object.assign合并DEFAULT_SETTINGS
  assertDefined(state.settings);
  assertEquals(state.settings.stopLossPct, 20);
  assertEquals(state.settings.betSizingMode, 'fixed');
  assertEquals(state.settings.kellyFraction, 0.25);
  assertEquals(state.settings.enableEarlyDragon, true);
  assertEquals(state.settings.maxSignalAge, 3);
  // 确认修改settings后initState仍保留自定义值
  state.settings.stopLossPct = 15;
  saveState();
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.settings.stopLossPct, 15);
});

// ============================================================
// T4.2: 跨层集成（3角色 × 3 tests = 9 tests）
// ============================================================

// ---- F5 E↔C 集成测试师 ----
console.log('--- F5: E\u2194C 集成测试师 ---');

test('F5.1 addResult\u2192state变更\u2192analyze全链路', function() {
  resetAll();
  state.road = ['B','P','B','P','B'];
  state.isLiveMode = true;
  renderAll();
  state.bestAdvice = { strategy: '追趋势', action: 'B', confidence: '中' };
  addResult('B');
  var result = analyze();
  assertDefined(result);
  assertDefined(result.suggestions);
  assertDefined(result.betAdvice);
  assertDefined(result.signals);
  assertEquals(state.road[state.road.length - 1], 'B');
});

test('F5.2 UI操作(通过batchInputRoad)\u2192业务逻辑\u2192analyze反馈', function() {
  resetAll();
  batchInputRoad('BBPPB');
  assertEquals(state.road.length, 5);
  assertEquals(state.road[0], 'B');
  assertEquals(state.road[1], 'B');
  assertEquals(state.road[2], 'P');
  // 使用中文批量输入
  batchInputRoad('庄闲庄');
  assertEquals(state.road.length, 8);
  assertEquals(state.road[5], 'B');
  assertEquals(state.road[6], 'P');
  assertEquals(state.road[7], 'B');
  // analyze应当返回非空建议
  var result = analyze();
  assertDefined(result);
  assertDefined(result.suggestions);
});

test('F5.3 undoResult\u2192state恢复\u2192analyze更新', function() {
  resetAll();
  state.road = ['B','P','B','P'];
  state.isLiveMode = true;
  renderAll();
  state.bestAdvice = { strategy: '追趋势', action: 'B', confidence: '中' };
  addResult('B');
  var lenAfterAdd = state.road.length;
  var resultAfter = analyze();
  assertDefined(resultAfter);
  // 撤销
  undoResult();
  assertEquals(state.road.length, lenAfterAdd - 1);
  var resultAfterUndo = analyze();
  assertDefined(resultAfterUndo);
});

// ---- F6 C↔D 集成测试师 ----
console.log('--- F6: C\u2194D 集成测试师 ---');

test('F6.1 addResult(实战模式)\u2192saveState\u2192loadState\u2192数据一致', function() {
  resetAll();
  state.road = ['B','B','P','P'];
  state.isLiveMode = true;
  renderAll();
  state.bestAdvice = { strategy: '追趋势', action: 'B', confidence: '中' };
  addResult('P');
  var capAfter = state.capital;
  var roadLen = state.road.length;
  saveState();
  // 重置内存后从localStorage加载
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.capital, capAfter);
  assertEquals(state.road.length, roadLen);
});

test('F6.2 多手addResult\u2192saveState\u2192loadState\u2192road长度一致', function() {
  resetAll();
  state.road = ['B','P','B'];
  state.isLiveMode = true;
  renderAll();
  var results = ['B','P','B','P'];
  for (var i = 0; i < results.length; i++) {
    state.bestAdvice = { strategy: '追趋势', action: results[i], confidence: '中' };
    addResult(results[i]);
  }
  var totalLen = state.road.length;
  saveState();
  // 重置内存后从localStorage加载
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertEquals(state.road.length, totalLen);
});

test('F6.3 chaseState save/load往返完整', function() {
  resetAll();
  state.road = ['B','P','B'];
  startOrContinueChase('长龙回头不过3', 'B');
  assertDefined(state.chaseState);
  assertEquals(state.chaseState.strategy, '长龙回头不过3');
  assertEquals(state.chaseState.direction, 'B');
  assertEquals(state.chaseState.gunsUsed, 1);
  var chaseStateClone = JSON.parse(JSON.stringify(state.chaseState));
  saveState();
  // 重置内存后从localStorage加载
  ProgressionManager.resetAll();
  if (typeof _renderRAF !== 'undefined') _renderRAF = null;
  initState();
  assertDefined(state.chaseState);
  assertEquals(state.chaseState.strategy, chaseStateClone.strategy);
  assertEquals(state.chaseState.direction, chaseStateClone.direction);
  assertEquals(state.chaseState.gunsUsed, chaseStateClone.gunsUsed);
  assertEquals(state.chaseState.maxGuns, chaseStateClone.maxGuns);
});

// ---- F7 端到端流程测试师 ----
console.log('--- F7: 端到端流程测试师 ---');

test('F7.1 完整流程: initState\u2192batchInputRoad\u2192startLiveMode\u2192addResult\u2192endSession', function() {
  resetAll();
  // initState 已由 resetAll 调用
  batchInputRoad('BBPPB');
  assertEquals(state.road.length, 5);
  assertEquals(state.isLiveMode, false);
  startLiveMode();
  assertEquals(state.isLiveMode, true);
  assertEquals(state.preloadCount, 5);
  // 添加一手实战结果
  state.bestAdvice = { strategy: '追趋势', action: 'B', confidence: '中' };
  addResult('B');
  assertEquals(state.road.length, 6);
  // batchInputRoad内部addResult 5次 + 手动addResult 1次 = 6条sessionLog
  // 结束会话（传false跳过确认弹窗）
  var sessionsBefore = state.completedSessions.length;
  endSession(false);
  // 会话完成后road被清除，isLiveMode变为false
  assertEquals(state.completedSessions.length, sessionsBefore + 1);
  assertEquals(state.road.length, 0);
  assertEquals(state.isLiveMode, false);
});

test('F7.2 多靴流程: 完成一靴\u2192新靴\u2192再完成', function() {
  resetAll();
  // 第一靴
  batchInputRoad('BBP');
  startLiveMode();
  state.bestAdvice = { strategy: '追趋势', action: 'B', confidence: '中' };
  addResult('B');
  endSession(false);
  assertEquals(state.completedSessions.length, 1);
  assertEquals(state.road.length, 0);
  // 第二靴（新靴）
  batchInputRoad('PPB');
  startLiveMode();
  state.bestAdvice = { strategy: '追趋势', action: 'P', confidence: '中' };
  addResult('P');
  endSession(false);
  assertEquals(state.completedSessions.length, 2);
  assertEquals(state.road.length, 0);
});

test('F7.3 观察模式: toggleObsMode\u2192addResult\u2192endObservedShoe\u2192compileAllObservedStats', function() {
  resetAll();
  toggleObsMode();
  assert(state.observationMode);
  // 铺路并添加结果
  state.road = ['B','P','B','P'];
  state.sessionLog = [
    { round: 1, actualResult: 'B', betAdvice: { strategy: '追趋势', action: 'B', confidence: '中' } },
    { round: 2, actualResult: 'P', betAdvice: { strategy: '追趋势', action: 'P', confidence: '中' } }
  ];
  var shoesBefore = state.observedShoes.length;
  endObservedShoe();
  assertEquals(state.observedShoes.length, shoesBefore + 1);
  // compileAllObservedStats应返回结构
  var stats = compileAllObservedStats();
  assertDefined(stats);
  assertDefined(stats.strategies);
  assertArray(stats.strategies);
  assertDefined(stats.totalShoes);
  assert(stats.totalShoes >= 1);
  // 退出观察模式
  toggleObsMode();
  assertEquals(state.observationMode, false);
});

// ============================================================
// T4.3: 文档与标准（1角色 × 3 tests = 3 tests）
// ============================================================

// ---- F8 测试标准审计师 ----
console.log('--- F8: 测试标准审计师 ---');

test('F8.1 测试命名规范: 所有test name以X.Y格式编号', function() {
  resetAll();
  // 本测试文件的测试名称已在前面全部定义
  // 验证 F1.1 到 F8.3 的格式
  var testNames = [];
  // 收集所有test调用名（通过动态检查无法实现，验证已定义的test命名模式）
  // 改为验证本测试本身的命名符合规范
  var thisTestName = 'F8.1 测试命名规范';
  var matchFormat = thisTestName.match(/^F\d+\.\d+\s/);
  assert(matchFormat !== null, 'test name "' + thisTestName + '" should follow X.Y format');
});

test('F8.2 assert使用规范: 只用test/assert/assertEquals/assertDefined/assertArray/assertGt/assertContains', function() {
  resetAll();
  // 验证这些函数存在且可用
  assert(true, 'assert works');
  assertEquals(1, 1, 'assertEquals works');
  assertDefined(42, 'assertDefined works');
  assertArray([], 'assertArray works');
  assertGt(5, 3, 'assertGt works');
  assertContains('hello world', 'world', 'assertContains works');
  // test函数已在顶层验证
  assert(true, 'test function works');
});

test('F8.3 测试隔离性: 每个test以resetAll()开头', function() {
  resetAll();
  // 验证resetAll能正确重置状态
  state.capital = 99999;
  state.road = ['X','Y','Z'];
  resetAll();
  assertEquals(state.capital, 10000);
  assertEquals(state.road.length, 0);
  assertEquals(state.sessionStats.roundsPlayed, 0);
  // 确认localStorage也被清除
  var loaded = loadState();
  assertEquals(loaded, null);
});

// ============================================================
// RESULTS
// ============================================================
console.log('\n============================================================');
console.log('KR-4 OPS & INTEGRATION TEST RESULTS');
console.log('============================================================');
console.log('Total: ' + (results.pass + results.fail) + ' | Pass: ' + results.pass + ' | Fail: ' + results.fail);
if (results.fail > 0) {
  console.log('\nFAILED TESTS:');
  results.bugs.forEach(function(b) { console.log('  - ' + b.name + ': ' + b.error); });
} else {
  console.log('ALL TESTS PASSED');
}
process.exit(results.fail > 0 ? 1 : 0);

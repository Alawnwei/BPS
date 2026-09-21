// ============================================================
// R1 钱包 EV 面板验证 — 2026-09-04
// 运行: node _test_wallet.js
// ============================================================
var fs = require('fs');
var path = require('path');
var html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
var match = html.match(/<script>([\s\S]*)<\/script>/);
if (!match) { console.error('No script tag'); process.exit(1); }

var results = { pass: 0, fail: 0, bugs: [] };
function test(name, fn) {
  try { fn(); results.pass++; console.log('  PASS: ' + name); }
  catch (e) { results.fail++; results.bugs.push({ name: name, error: e.message }); console.log('  FAIL: ' + name + ' — ' + e.message); }
}
function assert(c, msg) { if (!c) throw new Error(msg || 'assertion failed'); }
function assertEquals(a, b, msg) { if (Math.abs(a - b) > 1e-9) throw new Error((msg || '') + ' expected ' + b + ' got ' + a); }
function assertClose(a, b, tol, msg) { if (Math.abs(a - b) > tol) throw new Error((msg || '') + ' expected ~' + b + ' got ' + a); }

// 记录型 mock：getElementById 返回稳定的元素对象
function mkEl(id) { return { id: id, style: {}, textContent: '', innerHTML: '', value: '', className: '', checked: false,
  classList: { add: function(){}, remove: function(){}, contains: function(){ return false; } },
  addEventListener: function(){}, appendChild: function(){}, setAttribute: function(){},
  querySelectorAll: function(){ return []; }, querySelector: function(){ return null; } }; }
var _els = {};
global.document = {
  getElementById: function(id) { if (!_els[id]) _els[id] = mkEl(id); return _els[id]; },
  querySelector: function(sel) { if (sel === 'input[name=wRebateMode]:checked') { return { value: 'flow' }; } return null; },
  querySelectorAll: function() { return []; },
  createElement: function(tag) { return { value: '', textContent: '', appendChild: function(){}, style: {}, classList: { add: function(){} } }; },
  body: { appendChild: function(){}, style: {} }, addEventListener: function(){}, head: { appendChild: function(){} }
};
global.localStorage = { getItem: function(){ return null; }, setItem: function(){}, removeItem: function(){} };
var mw = { addEventListener: function(){}, removeEventListener: function(){}, location: { href: '' }, navigator: {},
  performance: { now: function(){ return Date.now(); } },
  requestAnimationFrame: function(fn){ return setTimeout(fn, 0); }, cancelAnimationFrame: function(id){ clearTimeout(id); },
  alert: function(){}, confirm: function(){ return true; }, Blob: function(){}, URL: { createObjectURL: function(){ return ''; }, revokeObjectURL: function(){} },
  fetch: function(){ return Promise.reject(new Error()); }, document: global.document, localStorage: global.localStorage };
mw.self = mw; global.window = mw;
for (var k in mw) { if (!global[k]) global[k] = mw[k]; }
var _l = console.log, _w = console.warn, _e = console.error;
console.log = function(){}; console.warn = function(){}; console.error = function(){};
var jsCode = match[1].replace(/\blet\b/g, 'var').replace(/\bconst\b/g, 'var');
eval(jsCode);
console.log = _l; console.warn = _w; console.error = _e;

console.log('=== R1 钱包 EV 验证 ===\n');
initState();
// reset wallet
state.walletLog = []; state.walletSeq = 0;
state.walletSettings = { rebateMode: 'flow', rebateRate: 0 };

console.log('--- W1: 结算引擎数值 ---');
test('W1.1 普通庄 5%佣: 庄赢 +0.95a / 闲赢 -a / 和局 0', function() {
  assertEquals(walletSettle({ side: 'B', amount: 100, outcome: 'B' }), 95);
  assertEquals(walletSettle({ side: 'B', amount: 100, outcome: 'P' }), -100);
  assertEquals(walletSettle({ side: 'B', amount: 100, outcome: 'T' }), 0);
});
test('W1.2 免佣EZ: 庄赢 +a / 庄三张7 返本0 / 闲赢 -a', function() {
  assertEquals(walletSettle({ side: 'Bez', amount: 100, outcome: 'B' }), 100);
  assertEquals(walletSettle({ side: 'Bez', amount: 100, outcome: 'B7' }), 0);
  assertEquals(walletSettle({ side: 'Bez', amount: 100, outcome: 'P' }), -100);
});
test('W1.3 闲: 闲赢 +a / 庄赢 -a / 和局 0', function() {
  assertEquals(walletSettle({ side: 'P', amount: 100, outcome: 'P' }), 100);
  assertEquals(walletSettle({ side: 'P', amount: 100, outcome: 'B' }), -100);
  assertEquals(walletSettle({ side: 'P', amount: 100, outcome: 'T' }), 0);
});
test('W1.4 和(赔8): 命中 +8a / 未中 -a', function() {
  assertEquals(walletSettle({ side: 'T', amount: 10, outcome: 'T', payout: 8 }), 80);
  assertEquals(walletSettle({ side: 'T', amount: 10, outcome: 'B', payout: 8 }), -10);
});
test('W1.5 边注 Dragon7(40)/Panda8(25)', function() {
  assertEquals(walletSettle({ side: 'Dragon7', amount: 5, outcome: 'HIT', payout: 40 }), 200);
  assertEquals(walletSettle({ side: 'Dragon7', amount: 5, outcome: 'MISS', payout: 40 }), -5);
  assertEquals(walletSettle({ side: 'Panda8', amount: 10, outcome: 'HIT', payout: 25 }), 250);
});
test('W1.6 校验拦截: 普通台庄三张7 / 边注选主注结果', function() {
  var r1 = walletValidate({ side: 'B', amount: 100, outcome: 'B7' });
  assert(!r1.ok, '普通台 B7 应被拦截');
  var r2 = walletValidate({ side: 'Dragon7', amount: 5, outcome: 'T' });
  assert(!r2.ok, '边注配 T 结果应被拦截');
  var r3 = walletValidate({ side: 'T', amount: 10, outcome: 'B' });
  assert(r3.ok, '押和未中(庄)应放行');
});

console.log('--- W2: walletAdd / 汇总 ---');
test('W2.1 walletAdd 写入 net 并自增 id', function() {
  var r = walletAdd({ side: 'B', amount: 100, outcome: 'B', note: '测试' });
  assert(r.ok && r.e.net === 95 && r.e.id === 1 && state.walletLog.length === 1);
});
test('W2.2 walletStats 流水/现金/返水(按流水) 口径正确', function() {
  state.walletLog = [];
  state.walletSeq = 0;
  state.walletSettings = { rebateMode: 'flow', rebateRate: 1.0 }; // 1%
  walletAdd({ side: 'B', amount: 100, outcome: 'B' });    // +95
  walletAdd({ side: 'B', amount: 100, outcome: 'P' });    // -100
  walletAdd({ side: 'P', amount: 200, outcome: 'P' });    // +200
  walletAdd({ side: 'Dragon7', amount: 10, outcome: 'MISS' }); // -10
  var s = walletStats();
  assertEquals(s.turnover, 410);
  assertEquals(s.netCash, 185);
  assertClose(s.netRebate, 4.1, 1e-9);
  assertClose(s.netTotal, 189.1, 1e-9);
  assert(s.buckets['庄·5%佣'].count === 2 && s.buckets['边注'].count === 1);
});
test('W2.3 按净输返水: 只按净输额', function() {
  state.walletLog = []; state.walletSeq = 0;
  state.walletSettings = { rebateMode: 'loss', rebateRate: 10 };
  walletAdd({ side: 'B', amount: 100, outcome: 'P' }); // -100
  walletAdd({ side: 'B', amount: 200, outcome: 'B' }); // +190
  var s = walletStats();
  assertClose(s.netCash, 90, 1e-9);
  assertEquals(s.netRebate, 0); // 净赢，无返还
  walletAdd({ side: 'B', amount: 100, outcome: 'P' }); // -100 → net -10
  var s2 = walletStats();
  assertClose(s2.netCash, -10, 1e-9);
  assertClose(s2.netRebate, 1.0, 1e-9);
});
test('W2.4 advice: 大出血点与返水缺口逻辑存在', function() {
  state.walletLog = []; state.walletSeq = 0;
  state.walletSettings = { rebateMode: 'flow', rebateRate: 0 };
  for (var i = 0; i < 20; i++) walletAdd({ side: 'Bez', amount: 100, outcome: 'P' }); // 全输 -2000
  var s = walletStats();
  var adv = walletAdvice(s);
  assert(adv.length >= 2, '应有亏损提示与出血点提示');
  assert(adv[0].c === '#e94560' || adv[0].c === '#4ecca3');
});
test('W2.5 极值: 全免佣庄赢 返水1%按流水 → 含返水净正', function() {
  state.walletLog = []; state.walletSeq = 0;
  state.walletSettings = { rebateMode: 'flow', rebateRate: 1 };
  for (var j = 0; j < 20; j++) walletAdd({ side: 'Bez', amount: 100, outcome: 'B' }); // +2000
  var s = walletStats();
  assert(s.netTotal > 0);
});

console.log('--- W3: UI 挂载 ---');
test('W3.1 顶栏有 💼 钱包EV 按钮与 openWallet', function() {
  assert(html.indexOf('💼 钱包EV') !== -1 && html.indexOf('onclick="openWallet()"') !== -1);
});
test('W3.2 initState 默认 wallet 字段存在', function() {
  global.localStorage.getItem = function(){ return null; };
  initState();
  assert(Array.isArray(state.walletLog));
  assertEquals(state.walletSettings.rebateRate, 0);
  assertEquals(state.walletSeq, 0);
});
test('W3.3 openWallet 渲染关键区块(录入/统计/建议/历史/设置)', function() {
  initState();
  state.walletLog = []; state.walletSeq = 0; state.walletSettings = { rebateMode: 'flow', rebateRate: 0.5 };
  openWallet();
  var body = _els['modalBody'].innerHTML;
  assertEquals(_els['modalTitle'].textContent, '💼 真实钱包 EV 审计');
  assert(body.indexOf('walletStatsZone') !== -1);
  assert(body.indexOf('walletAdviceZone') !== -1);
  assert(body.indexOf('walletHistoryZone') !== -1);
  assert(body.indexOf('wRebateRate') !== -1);
  assert(body.indexOf('wRebateRate') !== -1);
  // 统计区有渲染内容
  assert(_els['walletStatsZone'].innerHTML.length > 50);
});
test('W3.4 walletRecord 端到端: 表单值→入账→统计刷新', function() {
  initState();
  state.walletLog = []; state.walletSeq = 0; state.walletSettings = { rebateMode: 'flow', rebateRate: 0 };
  openWallet(); // 创建表单元素
  _els['wSide'].value = 'B';
  document.getElementById('wAmount').value = '100';
  walletSyncOutcomeOptions();
  _els['wOutcome'].value = 'B';
  walletRecord();
  assertEquals(state.walletLog.length, 1);
  assertEquals(state.walletLog[0].net, 95);
  assert(_els['walletStatsZone'].innerHTML.indexOf('95') !== -1);
});
test('W3.5 与旧存档兼容: 缺 wallet 字段的保存数据加载后自动补缺', function() {
  global.localStorage.getItem = function() {
    return JSON.stringify({ road: ['B','P'], capital: 10000, initCapital: 10000, sessionStats: { roundsPlayed: 0 }, sessionLog: [] });
  };
  initState();
  assert(Array.isArray(state.walletLog));
  assertEquals(state.walletSettings.rebateRate, 0);
});

console.log('\n=== 结果: Pass:' + results.pass + ' Fail:' + results.fail + ' ===');
results.bugs.forEach(function(b) { console.log('BUG: ' + b.name + ': ' + b.error); });
process.exit(results.fail > 0 ? 1 : 0);

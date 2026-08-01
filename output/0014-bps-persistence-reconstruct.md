# 🎯 BPS 百家乐辅助系统 - Goaltree 数据持久化重构

> **文档编号**: 0014-bps-persistence-reconstruct  
> **创建时间**: 2026-07-29  
> **系统**: BPS 百家乐实战系统 v2.0  
> **目标**: 从 localStorage 迁移到企业级持久化方案，设计 30+ 专业角色

---

## 一、百家乐系统特性分析

### 1.1 系统现状

| 特性 | 描述 | 影响 |
|-----|------|------|
| **架构** | 单文件 HTML (index.html) | 代码耦合高，约 366KB JS |
| **存储** | localStorage (5MB 限制) | 数据易丢失，容量受限 |
| **数据量** | 平均 1-3MB/用户 | 接近存储限制 |
| **写入频率** | 每次操作 (addResult 等) | 高频 JSON 序列化 |
| **用户** | 个人/小团队 | 跨设备需求 |

### 1.2 核心数据实体

```
┌─────────────────────────────────────────────────────────────────────┐
│                        BPS 数据模型                                  │
├─────────────────────────────────────────────────────────────────────┤
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  1. 会话数据 (Session)                                       │   │
│  │  ├─ id: string (唯一标识)                                    │   │
│  │  ├─ startTime / endTime: Date                                │   │
│  │  ├─ road: string[] (路单记录)                                │   │
│  │  │   └─ ['B','P','B','B','T',...]                            │   │
│  │  ├─ sessionLog: LogEntry[] (操作日志)                        │   │
│  │  │   ├─ timestamp, action                                    │   │
│  │  │   ├─ result, betAmount                                    │   │
│  │  │   └─ recommendation: {strategy, dir, conf}                │   │
│  │  ├─ sessionStats: SessionStats (统计)                        │   │
│  │  │   ├─ roundsPlayed / Won / Lost / Tied                    │   │
│  │  │   ├─ profitLoss, turnover                                 │   │
│  │  │   └─ strategyStats: {name: {wins, losses, count}}        │   │
│  │  └─ isLiveMode: boolean                                      │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                            │                                        │
│                            ▼                                        │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  2. 策略数据 (Strategy)                                      │   │
│  │  ├─ strategyEnabled: {name: boolean}                         │   │
│  │  ├─ customStrategies: CustomStrategy[]                       │   │
│  │  │   ├─ id, name, description                                │   │
│  │  │   ├─ direction: 'B'|'P'                                  │   │
│  │  │   └─ confidence: string                                   │   │
│  │  ├─ strategyHistory: {name: Result[]}                        │   │
│  │  │   └─ [{timestamp, won, conf, actualDir}]                 │   │
│  │  └─ strategyCharts: {name: ChartData}                        │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                            │                                        │
│                            ▼                                        │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  3. 用户数据 (User)                                          │   │
│  │  ├─ settings: Settings (用户偏好)                            │   │
│  │  │   ├─ timeLimit, breakInterval                             │   │
│  │  │   ├─ betSizingMode, kellyFraction                         │   │
│  │  │   ├─ enableEarlyDragon, maxSignalAge                      │   │
│  │  │   └─ strategyMaxPct: {name: number}                       │   │
│  │  ├─ financial: FinancialState                                │   │
│  │  │   ├─ initCapital, currentCapital                          │   │
│  │  │   ├─ dailyStats: DailyStat[]                               │   │
│  │  │   └─ history: Transaction[]                               │   │
│  │  └─ analytics: AnalyticsState                                 │   │
│  │      ├─ perfsByStrategy                                      │   │
│  │      └─ trendsAndPatterns                                    │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  4. 实时状态 (Runtime)                                       │   │
│  │  ├─ currentSession: Session (进行中)                          │   │
│  │  ├─ currentBet: {strategy, direction, amount}                 │   │
│  │  ├─ signalCache: Signal[]                                    │   │
│  │  └─ displayState: {currentTab, modalOpen}                    │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
```

### 1.3 性能瓶颈分析

| 操作 | 当前耗时 | 期望耗时 | 瓶颈原因 |
|-----|---------|---------|---------|
| 保存会话 | ~50-100ms | <10ms | 全量 JSON 序列化 + localStorage |
| 查询历史 | ~100ms | <5ms | localStorage 扫描 |
| 更新统计 | ~30ms | <3ms | 内存对象 + 全量保存 |
| 导出数据 | 1-3s | <200ms | 大对象 JSON 化 |

---

## 二、Goaltree 目标分解

### 2.1 顶层目标树

```
🎯 BPS 数据持久化重构
│
├── ─── 目标 A: 技术选型 ───
│   ├─ A1. 评估现有 localStorage 方案
│   ├─ A2. 调研 IndexedDB 替代方案
│   ├─ A3. 设计混合架构
│   └─ A4. 输出《技术选型报告》
│
├── ─── 目标 B: 架构设计 ───
│   ├─ B1. 设计分层架构
│   ├─ B2. 定义存储接口
│   ├─ B3. 设计数据模型
│   └─ B4. 输出《架构设计文档》
│
├── ─── 目标 C: 核心实现 ───
│   ├─ C1. 实现 IndexedDB 适配层
│   ├─ C2. 实现缓存策略
│   ├─ C3. 实现查询引擎
│   └─ C4. 输出《核心库代码》
│
├── ─── 目标 D: 数据迁移 ───
│   ├─ D1. 开发迁移工具
│   ├─ D2. 设计回滚机制
│   ├─ D3. 验证数据一致性
│   └─ D4. 输出《迁移指南》
│
├── ─── 目标 E: 系统集成 ───
│   ├─ E1. 改造 saveState/loadState
│   ├─ E2. 集成到现有功能
│   ├─ E3. 性能优化
│   └─ E4. 输出《集成指南》
│
└── ─── 目标 F: 测试验证 ───
    ├─ F1. 单元测试
    ├─ F2. 集成测试
    ├─ F3. 压力测试
    └─ F4. 输出《测试报告》
```

### 2.2 实现路线图

```
Phase 1: 准备与设计 (1周)
├── Day 1-2: 数据分析与架构设计
├── Day 3-4: 技术选型验证
├── Day 5: 设计评审
└── 输出: 架构文档、技术选型报告

Phase 2: 核心开发 (2周)
├── Week 2: 存储引擎 + 迁移工具
├── Week 3: 缓存层 + 查询优化
└── 输出: IndexedDB 适配层、迁移脚本

Phase 3: 集成与测试 (1周)
├── Day 1-3: 系统集成
├── Day 4-5: 测试与修复
└── 输出: 可测试版本、测试报告

Phase 4: 上线与运维
├── 灰度发布
├── 监控告警
├── 文档完善
└── 输出: v3.0 正式版
```

---

## 三、30 个角色详细设计

### 第一组：架构与设计（6个角色）

#### R01 - 🏛️ BPS 系统架构师

```yaml
角色标识: R01
角色名称: BPS 系统架构师
方法论: Goaltree 全视角分析
核心职责: 
  - 制定 BPS 持久化重构的整体路线
  - 定义系统边界与非功能性需求
  - 主导技术选型决策

输入:
  - 现有系统代码 (index.html)
  - 用户需求分析
  - 技术栈评估

输出:
  - 《架构设计文档》
  - 技术选型决策
  - 里程碑计划

能力要求:
  - 5年+前端架构经验
  - 熟悉 IndexedDB / Web Storage
  - 了解 BPS 业务逻辑

关键产出模板:
  1. 系统架构图 (Mermaid)
  2. 技术选型对比矩阵
  3. 风险评估清单
```

#### R02 - 📊 数据模型设计师

```yaml
角色标识: R02
角色名称: 数据模型设计师
方法论: ER Model + Domain Driven Design
核心职责:
  - 分析 BPS 现有数据结构
  - 设计规范化的数据库 Schema
  - 定义数据关系与约束

输入:
  - BPS 状态对象结构
  - 查询模式分析
  - 业务规则文档

输出:
  - 《数据模型设计文档》
  - IndexedDB Schema 定义
  - 数据字典

数据实体清单 (BPS 特有):
  1. Session (会话)
  2. SessionLog (操作日志)
  3. StrategyStats (策略统计)
  4. FinancialRecord (财务记录)
  5. UserSettings (用户设置)
  6. Analytics (分析数据)
```

#### R03 - 🔌 存储接口设计师

```yaml
角色标识: R03
角色名称: 存储接口设计师
方法论: Interface Segregation Principle
核心职责:
  - 设计统一的存储抽象层
  - 定义 CRUD + 高级查询接口
  - 确保接口可测试、可扩展

接口设计原则:
  - 单一职责
  - 依赖倒置
  - 接口隔离

核心接口:
  StorageAdapter: {
    connect(), disconnect(),
    save(), get(), list(), 
    update(), delete(),
    query(), aggregate()
  }
```

#### R04 - 🏗️ 模块拆分架构师

```yaml
角色标识: R04
角色名称: 模块拆分架构师
方法论: Modular Monolith Pattern
核心职责:
  - 将单文件 index.html 拆分为模块
  - 设计清晰的模块边界
  - 确保拆分后功能不变

目标模块结构:
  src/
  ├── storage/          # 持久化层 (新增)
  │   ├── index.js
  │   ├── adapter.js
  │   ├── indexeddb.js
  │   └── migration.js
  ├── core/             # 核心逻辑 (现有)
  │   ├── state.js
  │   ├── logic.js
  │   └── strategy.js
  ├── ui/               # 界面层 (现有)
  │   ├── render.js
  │   ├── modal.js
  │   └── chart.js
  └── utils/            # 工具函数
      ├── format.js
      └── validate.js

拆分策略:
  1. 保持全局兼容 (window.xxx)
  2. 渐进式拆分
  3. 每个模块可独立测试
```

#### R05 - 📐 索引策略工程师

```yaml
角色标识: R05
角色名称: 索引策略工程师
方法论: Query Pattern Analysis
核心职责:
  - 分析 BPS 查询模式
  - 设计 IndexedDB 索引
  - 优化查询性能

BPS 高频查询场景:
  1. 按时间范围查询历史会话
  2. 按策略查询统计数据
  3. 按金额范围查询财务记录
  4. 实时查询当前会话状态

索引设计:
  sessions: [startTime, endTime, profitLoss]
  session_logs: [sessionId, timestamp, strategy]
  strategy_stats: [strategyName, sessionId]
  financial_records: [date, type]
```

#### R06 - 🔄 兼容性设计师

```yaml
角色标识: R06
角色名称: 向后兼容性设计师
方法论: Feature Detection + Graceful Degradation
核心职责:
  - 确保新旧数据格式兼容
  - 设计优雅降级方案
  - 处理浏览器差异

兼容性矩阵:
| 浏览器 | IndexedDB | File API | 推荐方案 |
|--------|-----------|----------|---------|
| Chrome 80+ | ✓ | ✓ | IndexedDB |
| Firefox 75+ | ✓ | ✓ | IndexedDB |
| Safari 14+ | ✓ | ✗ | IndexedDB |
| Edge 80+ | ✓ | ✓ | IndexedDB |
| 移动端 | ✓ | ✗ | IndexedDB |
```

---

### 第二组：存储引擎实现（6个角色）

#### R07 - 🗄️ IndexedDB 核心工程师

```yaml
角色标识: R07
角色名称: IndexedDB 核心工程师
方法论: Low-Level API Mastery
核心职责:
  - 实现 BPS 专用 IndexedDB 适配层
  - 优化 BPS 数据访问模式
  - 处理 IndexedDB 特性限制

关键技术点 (BPS 相关):
  - 批量写入性能 (保存会话日志)
  - 实时状态同步 (进行中的会话)
  - 大量记录分页查询 (历史分析)
  - 事务隔离 (并发操作保护)

性能要求:
  - 写入 < 5ms/批 (100条)
  - 查询 < 10ms (有索引)
  - 启动 < 500ms (1万条数据)
```

#### R08 - 💾 缓存策略工程师

```yaml
角色标识: R08
角色名称: 多级缓存策略工程师
方法论: LRU + Write Through Pattern
核心职责:
  - 设计内存 + IndexedDB 二级缓存
  - 实现缓存失效机制
  - 确保数据一致性

缓存层级:
  L1: 内存对象 (实时数据)
      ↕ 实时读写
  L2: IndexedDB (持久数据)
      ↕ 异步同步
  L3: localStorage (备份)

缓存策略:
  - Write Through: 实时写内存，异步写 IndexedDB
  - Read Through: 优先读内存，缺失则读 IndexedDB
  - TTL: 内存缓存 5 分钟
  - Invalidaton: 数据变更时自动失效
```

#### R09 - 🔍 查询引擎工程师

```yaml
角色标识: R09
角色名称: 类 SQL 查询引擎工程师
方法论: Query Builder Pattern
核心职责:
  - 实现 BPS 专用查询构建器
  - 支持复杂筛选和聚合
  - 优化查询计划

查询示例 (BPS 特有):
  // 查询某策略近7天的胜率
  query('session_logs')
    .where('strategy', '==', '追趋势')
    .where('timestamp', '>', Date.now() - 7*24*3600*1000)
    .aggregate('avg', 'winRate')
    .execute()

  // 查询连续盈利的会话
  query('sessions')
    .where('profitLoss', '>', 0)
    .sort('endTime', 'desc')
    .limit(10)
    .execute()
```

#### R10 - ⚡ 异步任务调度工程师

```yaml
角色标识: R10
角色名称: 异步任务调度工程师
方法论: Task Queue + Priority Pattern
核心职责:
  - 实现后台数据同步队列
  - 处理大量写入不阻塞 UI
  - 管理任务优先级

任务类型 (BPS 相关):
  HIGH: 保存当前会话状态 (实时)
  NORMAL: 更新统计数据 (低频)
  LOW: 导出备份、生成报表 (后台)

调度策略:
  - requestIdleCallback: 低优先级任务
  - setTimeout: 批量合并写入
  - Promise: 保持接口一致性
```

#### R11 - 📊 数据序列化优化工程师

```yaml
角色标识: R11
角色名称: 数据序列化优化工程师
方法论: Protobuf / FlatBuffers Evaluation
核心职责:
  - 优化 BPS 数据存储格式
  - 减小存储体积
  - 加快序列化速度

优化前:
  JSON.stringify(session) → 10-50KB/会话
  全量保存 → 每次 ~50-100ms

优化后:
  IndexedDB 直接存储对象 → 无需 JSON 化
  增量保存 → 仅变更字段
  预估: 提速 5-10x

BPS 特有优化:
  - road 数组: 'B','P','T' 压缩为 0,1,2
  - sessionLog: 批量数组存储
  - 统计数据: 预计算 + 增量更新
```

#### R12 - 🔒 数据完整性工程师

```yaml
角色标识: R12
角色名称: 数据完整性保障工程师
方法论: Transaction + Validation Pattern
核心职责:
  - 实现数据校验机制
  - 处理部分写入失败
  - 确保跨表一致性

校验场景 (BPS 相关):
  1. 会话数据完整性: road 与 sessionLog 对应
  2. 财务数据平衡: 入出金额匹配
  3. 统计数据一致性: 统计与明细相符
  4. 外键约束: sessionLog.sessionId 存在

故障恢复:
  - 部分写入成功 → 标记 + 修复任务
  - 事务回滚 → IndexedDB transaction
  - 版本冲突 → 乐观锁 + 重试
```

---

### 第三组：数据迁移与兼容（4个角色）

#### R13 - 🛠️ 迁移工具首席工程师

```yaml
角色标识: R13
角色名称: BPS 数据迁移工具首席工程师
方法论: Strangler Fig + Feature Flag Pattern
核心职责:
  - 开发从 localStorage 到 IndexedDB 的迁移工具
  - 设计零停机迁移流程
  - 处理迁移异常

迁移流程:
  ┌─────────────────────────────────────────┐
  │ Phase 1: 准备                            │
  │  - 检测存储类型                          │
  │  - 备份现有数据                          │
  └─────────────────────────────────────────┘
                      ↓
  ┌─────────────────────────────────────────┐
  │ Phase 2: 同步 (Feature Flag)            │
  │  - 双写: 同时写入 localStorage + IndexDB │
  │  - 验证: 数据一致性校验                  │
  └─────────────────────────────────────────┘
                      ↓
  ┌─────────────────────────────────────────┐
  │ Phase 3: 切换                            │
  │  - 设置 flag: useIndexedDB = true       │
  │  - 新数据仅写 IndexedDB                  │
  └─────────────────────────────────────────┘
                      ↓
  ┌─────────────────────────────────────────┐
  │ Phase 4: 清理                            │
  │  - 关闭双写                              │
  │  - 清理 localStorage                    │
  └─────────────────────────────────────────┘
```

#### R14 - 🔄 回滚机制工程师

```yaml
角色标识: R14
角色名称: 回滚机制工程师
方法论: Rollback + Snapshot Pattern
核心职责:
  - 设计数据快照机制
  - 实现一键回滚功能
  - 确保回滚数据完整

回滚场景:
  1. 迁移失败 → 回退到旧版本
  2. 数据损坏 → 恢复到快照
  3. 用户误操作 → 撤销 (已有 undo 功能扩展)

实现方案:
  localStorage (旧) ←→ IndexedDB (新)
        ↓                    ↓
     快照 1-10            快照 1-10
        ↓                    ↓
     手动触发             自动触发 (每次迁移前)
```

#### R15 - 📋 数据格式转换工程师

```yaml
角色标识: R15
角色名称: 数据格式转换工程师
方法论: Adapter + Mapper Pattern
核心职责:
  - 设计旧格式 → 新格式的转换逻辑
  - 处理字段映射与默认值
  - 验证转换结果正确性

格式映射表 (BPS 特有):
| 旧字段 (localStorage) | 新字段 (IndexedDB) | 转换规则 |
|----------------------|-------------------|---------|
| state.completedSessions | sessions 表 | 数组拆分 |
| state.sessionLog | session_logs 表 | 关联 sessionId |
| state.settings | settings 表 | JSON → 对象存储 |
| state.dailyStats | daily_stats 表 | 按日期索引 |

默认值处理:
  - 缺失字段: 使用 DEFAULT_SETTINGS 默认值
  - 类型变更: 自动转换 (string → number)
  - 废弃字段: 标记 + 迁移日志
```

#### R16 - ✅ 迁移验证工程师

```yaml
角色标识: R16
角色名称: 迁移验证工程师
方法论: Golden Test + Property Based Testing
核心职责:
  - 编写迁移正确性验证测试
  - 对比新旧数据一致性
  - 处理边角案例

验证清单:
  ✓ 会话数量匹配
  ✓ 路单记录完整
  ✓ 财务数据一致
  ✓ 统计结果相同
  ✓ 设置项保留
  ✓ 特殊字符处理
  ✓ 空值处理
  ✓ 时间精度保留

测试数据生成:
  - 随机生成 1000 条会话
  - 包含各种边界条件
  - 覆盖所有数据类型
```

---

### 第四组：集成与优化（4个角色）

#### R17 - 🔌 saveState/loadState 重构工程师

```yaml
角色标识: R17
角色名称: 核心函数重构工程师
方法论: Dependency Injection + Adapter Pattern
核心职责:
  - 重构 saveState/loadState 使用新接口
  - 保持函数签名兼容
  - 添加异步支持

重构前:
  function saveState() {
    localStorage.setItem('baccarat_state', JSON.stringify(state));
  }

重构后:
  async function saveState() {
    await storage.save('app_state', state);  // IndexedDB
    if (useBackup) {
      localStorage.setItem('backup', JSON.stringify(state));  // 可选备份
    }
  }

调用方式兼容:
  // 旧代码 (仍可工作)
  saveState();
  // 新代码
  await saveState();
```

#### R18 - 🚀 性能优化工程师

```yaml
角色标识: R18
角色名称: BPS 专项性能优化工程师
方法论: Profiling + Bottleneck Analysis
核心职责:
  - 分析 BPS 性能瓶颈
  - 实施针对性优化
  - 验证优化效果

BPS 性能热点:
  1. 保存会话 (addResult 触发)
  2. 加载历史 (复盘功能)
  3. 统计计算 (策略胜率)
  4. UI 渲染 (大量数据)

优化措施:
  1. 数据层: 索引 + 批量写入
  2. 计算层: 预计算 + 缓存
  3. UI 层: 虚拟滚动 + 分页

目标指标:
  - 保存: 50ms → 5ms (10x)
  - 加载历史: 100ms → 20ms (5x)
  - 首次渲染: 1s → 300ms (3x)
```

#### R19 - 🎯 实时状态管理工程师

```yaml
角色标识: R19
角色名称: 实时状态同步工程师
方法论: Event Sourcing + Broadcast Pattern
核心职责:
  - 处理进行中会话的实时保存
  - 支持多标签页同步
  - 实现自动恢复机制

BPS 实时场景:
  1. 每次 addResult 操作
  2. 资金变化
  3. 设置变更
  4. 信号更新

实现方案:
  // 使用 BroadcastChannel 同步
  const channel = new BroadcastChannel('bps-sync');
  
  function onStateChange(changes) {
    storage.save('runtime_state', state).then(() => {
      channel.postMessage({ type: 'update', changes });
    });
  }
  
  channel.onmessage = (e) => {
    if (e.data.type === 'update') {
      mergeChanges(e.data.changes);
      renderAll();
    }
  };
```

#### R20 - 🔔 自动保存与恢复工程师

```yaml
角色标识: R20
角色名称: 自动保存与崩溃恢复工程师
方法论: Periodic Snapshot + Crash Recovery Pattern
核心职责:
  - 实现智能自动保存
  - 处理浏览器崩溃恢复
  - 防止数据丢失

保存策略 (BPS 专用):
  1. 每次操作后: 仅保存变更字段 (差量)
  2. 定时器: 每 30 秒完整快照
  3. 页面卸载: beforeunload 强制保存
  4. 内存警告: 优先保存

恢复流程:
  启动 → 检测未完成会话 → 询问恢复 → 加载保存点
```

---

### 第五组：测试与质量（4个角色）

#### R21 - ✅ 单元测试工程师

```yaml
角色标识: R21
角色名称: 存储层单元测试工程师
方法论: TDD + Mock + Contract Test
核心职责:
  - 编写存储引擎单元测试
  - Mock IndexedDB API
  - 覆盖边界条件

测试框架:
  - Node.js: Jest + fake-indexeddb
  - 浏览器: QUnit (BPS 现有框架)

测试用例清单 (BPS 相关):
  ✓ Session CRUD
  ✓ SessionLog 批量写入
  ✓ 时间范围查询
  ✓ 策略统计聚合
  ✓ 并发写入保护
  ✓ 大数据量性能
```

#### R22 - 🔗 集成测试工程师

```yaml
角色标识: R22
角色名称: BPS 集成测试工程师
方法论: End-to-End + Real Browser Test
核心职责:
  - 编写端到端测试
  - 在真实浏览器环境运行
  - 验证用户场景

关键用户流程:
  1. 完整一局: 路单 → 策略 → 下注 → 结算 → 保存
  2. 多会话: 开启 → 关闭 → 复盘 → 对比
  3. 数据迁移: 导入 → 转换 → 验证
  4. 崩溃恢复: 操作 → 模拟崩溃 → 恢复

测试工具:
  - Playwright / Puppeteer
  - 无头浏览器
  - CI/CD 集成
```

#### R23 - 🔥 压力测试工程师

```yaml
角色标识: R23
角色名称: 大数据量压力测试工程师
方法论: Load Test + Stress Test + Soak Test
核心职责:
  - 测试极限数据量性能
  - 发现内存泄漏
  - 验证稳定性

测试场景:
| 场景 | 数据量 | 持续时间 | 指标 |
|-----|-------|---------|------|
| 典型用户 | 100 会话/5000 记录 | 即时 | 延迟 |
| 重度用户 | 1000 会话/5万记录 | 1小时 | 吞吐 |
| 极限测试 | 1万 会话/50万记录 | 24小时 | 稳定性 |
| 内存测试 | 持续增长 | 7天 | 泄漏检测 |

工具: IndexedDB 性能测试框架
```

#### R24 - 🛡️ 安全测试工程师

```yaml
角色标识: R24
角色名称: 安全与隐私测试工程师
方法论: Security Audit + Vulnerability Scan
核心职责:
  - 检测数据泄露风险
  - 验证加密有效性
  - 隐私合规检查

安全清单:
  ✓ localStorage 明文存储风险 (已有)
  ✓ IndexedDB XSS 注入风险
  ✓ 敏感信息泄露 (资金、策略)
  ✓ 跨域访问保护
  ✓ 数据导出脱敏

加密方案评估:
  - Web Crypto API: AES-GCM-256
  - 密钥存储: Password-Based Key Derivation
  - 可选加密: 用户选择开启
```

---

### 第六组：UI 与用户体验（3个角色）

#### R25 - 🎨 数据管理 UI 设计师

```yaml
角色标识: R25
角色名称: 数据管理界面设计师
方法论: Progressive Disclosure + Wizard Pattern
核心职责:
  - 设计数据管理新界面
  - 迁移向导 UI
  - 备份/恢复 UI

新增功能入口 (BPS 特有):
  1. 设置 → 数据 → 存储管理
  2. 一键迁移向导
  3. 实时数据量展示
  4. 备份/恢复管理
```

#### R26 - 📊 可视化分析工程师

```yaml
角色标识: R26
角色名称: 数据可视化工程师
方法论: Dashboard + Analytics Pattern
核心职责:
  - 利用 IndexedDB 查询能力增强分析
  - 实现实时统计刷新
  - 多维度数据透视

增强功能 (依赖 IndexedDB):
  1. 按时间段筛选历史
  2. 策略表现趋势图
  3. 资金曲线分析
  4. 分布热力图
```

#### R27 - 🔔 通知与告警工程师

```yaml
角色标识: R27
角色名称: 智能通知与告警工程师
方法论: Event Driven + Conditional Alert
核心职责:
  - 存储状态通知
  - 数据量告警
  - 迁移进度提示

告警场景 (BPS 相关):
  - localStorage 接近满 (4.5/5MB)
  - IndexedDB 迁移中
  - 迁移失败 (需回滚)
  - 自动保存完成
  - 发现旧格式数据
```

---

### 第七组：文档与运维（3个角色）

#### R28 - 📚 技术文档工程师

```yaml
角色标识: R28
角色名称: 技术文档维护工程师
方法论: Docs-as-Code + RFC Pattern
核心职责:
  - 维护 API 文档
  - 编写开发指南
  - 维护架构决策记录

文档清单:
  1. API 参考 (Storage Adapter)
  2. 架构设计文档 (更新)
  3. 迁移指南 (用户 + 开发者)
  4. 数据字典
  5. FAQ (常见问题)
```

#### R29 - 👨‍💼 版本发布工程师

```yaml
角色标识: R29
角色名称: 版本发布与变更管理工程师
方法论: Semantic Versioning + Change Log Pattern
核心职责:
  - 管理版本迭代
  - 发布说明编写
  - 灰度发布策略

版本规划:
  v2.1: 模块拆分 (代码重组)
  v2.2: 存储层抽象 (接口设计)
  v2.3: IndexedDB 适配 (核心实现)
  v3.0: 正式发布 (完整功能)

每个版本:
  - CHANGELOG.md
  - 迁移说明 (如有破坏性变更)
  - 测试报告
```

#### R30 - 📝 用户体验研究员

```yaml
角色标识: R30
角色名称: 用户体验研究员
方法论: User Testing + A/B Testing
核心职责:
  - 收集用户反馈
  - 发现使用痛点
  - 验证改进效果

研究场景:
  1. 迁移体验是否顺畅
  2. 性能改进感知
  3. 新功能发现率
  4. 文档可读性
```

---

## 四、角色协作矩阵

### 4.1 角色分组与依赖

```
阶段依赖关系:

Phase 1: 设计 (Week 1)
├── R01 (架构师) → 所有角色
├── R02 (数据模型) → R05, R15
├── R03 (接口设计) → R07, R17
└── R04 (模块拆分) → R17

Phase 2: 核心开发 (Week 2-3)
├── R07 (IndexedDB) ← R03, R05
├── R08 (缓存) ← R03
├── R09 (查询引擎) ← R02
├── R10 (任务调度) ← R07
├── R11 (序列化) ← R02
├── R12 (完整性) ← R07
├── R13 (迁移工具) ← R02, R15
├── R14 (回滚) ← R13
└── R17 (重构) ← R04, R07

Phase 3: 测试与集成 (Week 4)
├── R21 (单元测试) ← R07-R12
├── R22 (集成测试) ← R17, R07
├── R23 (压力测试) ← R07
├── R24 (安全测试) ← R07
├── R25 (UI) ← R13, R14
├── R26 (可视化) ← R09
└── R27 (通知) ← R10

持续:
├── R28 (文档) ← 所有阶段
├── R29 (发布) ← Phase 3
└── R30 (UX) ← 所有阶段
```

### 4.2 交付物清单

| 角色 | 交付物 | 阶段 |
|-----|-------|------|
| R01 | 架构设计文档 | Week 1 |
| R02 | 数据模型文档 | Week 1 |
| R03 | 接口定义文档 | Week 1 |
| R04 | 模块拆分方案 | Week 1 |
| R05 | 索引设计文档 | Week 2 |
| R06 | 兼容性矩阵 | Week 1 |
| R07 | IndexedDB 适配层 | Week 2 |
| R08 | 缓存层实现 | Week 2 |
| R09 | 查询引擎 | Week 2 |
| R10 | 任务调度器 | Week 2 |
| R11 | 序列化优化 | Week 3 |
| R12 | 完整性校验 | Week 3 |
| R13 | 迁移工具 | Week 2 |
| R14 | 回滚机制 | Week 2 |
| R15 | 格式转换器 | Week 2 |
| R16 | 迁移验证测试 | Week 3 |
| R17 | 重构 save/load | Week 3 |
| R18 | 性能优化 | Week 3 |
| R19 | 实时同步 | Week 3 |
| R20 | 自动保存恢复 | Week 3 |
| R21 | 单元测试 | Week 4 |
| R22 | 集成测试 | Week 4 |
| R23 | 压力测试 | Week 4 |
| R24 | 安全测试 | Week 4 |
| R25 | 数据管理 UI | Week 4 |
| R26 | 可视化增强 | Week 4 |
| R27 | 通知系统 | Week 4 |
| R28 | 技术文档 | 持续 |
| R29 | 版本发布 | Week 4 |
| R30 | UX 报告 | Week 4 |

---

## 五、风险与应对

### 5.1 技术风险

| 风险 | 概率 | 影响 | 应对 |
|-----|-----|-----|------|
| IndexedDB 性能不达预期 | 低 | 高 | 提前性能测试 (R23) |
| 数据迁移失败 | 低 | 高 | 双写 + 回滚 (R13, R14) |
| 浏览器兼容性问题 | 中 | 中 | 特性检测 + 降级 (R06) |
| 内存泄漏 | 低 | 中 | 压力测试 (R23) |
| 并发写入问题 | 中 | 中 | 事务保护 (R12) |

### 5.2 项目风险

| 风险 | 概率 | 影响 | 应对 |
|-----|-----|-----|------|
| 单文件拆分分心 | 中 | 中 | 先接口后实现 (R04) |
| 用户不接受新功能 | 低 | 低 | 渐进式 + 可选 (R25, R30) |
| 时间不足 | 中 | 中 | MVP 优先 (Phase 1-2) |

---

## 六、下一步行动

### 立即可开始（今天）

1. **确认目标**: 是否同意上述 30 角色分工？
2. **Phase 1 启动**: R01-R06 开始架构设计
3. **技术验证**: 运行 IndexedDB 性能测试脚本

### 本周任务

1. 完成架构设计文档
2. 完成数据模型设计
3. 实现 IndexedDB 原型
4. 准备迁移工具

### 交付节点

- **Week 1 末**: 架构评审通过
- **Week 3 末**: 核心库完成
- **Week 4 末**: 集成测试通过
- **Week 5 初**: v3.0 发布

---

> **文档版本**: v1.0  
> **状态**: 待确认  
> **下一步**: 确认后启动 Phase 1

# 📊 百家乐/足球预测系统数据持久化重构 - 实施方案

> **文档编号**: 0013-implementation-plan  
> **创建时间**: 2026-07-29  
> **基于**: 0012 文档的细化实施方案

---

## 一、立即执行：Phase 1 详细任务清单

### 1.1 现有数据模型分析（2天）

#### 任务 1.1.1: 数据结构审计

**负责人**: R09 数据分析师

**输入**: index.html 源码

**输出**: 《数据结构分析报告》

需要审计的数据结构：

```javascript
// 1. 会话数据 (Session)
{
  id: timestamp,
  startTime: Date,
  endTime: Date,
  road: ['B', 'P', 'B', 'T', ...],  // 路单记录
  sessionLog: [
    {
      timestamp,
      action: 'add_result',
      result: 'B',
      recommendation: { strategy, direction, confidence },
      betAmount,
      won,
      balance
    }
  ],
  sessionStats: {
    roundsPlayed,
    roundsWon,
    roundsLost,
    roundsTied,
    profitLoss,
    strategyStats: {
      '追趋势': { wins, losses, count },
      ...
    }
  },
  // ... 其他字段
}

// 2. 用户设置 (Settings)
{
  timeLimit,
  stopLossPct,
  takeProfitPct,
  betSizingMode,
  // ... 其他设置
}

// 3. 策略数据 (Strategies)
{
  strategyEnabled: {},
  customStrategies: [],
  strategyHistory: {}
}

// 4. 统计数据 (Statistics)
{
  dailyStats: { date, totalPL, sessionsCount },
  strategyPerformance: {},
  systemPerformance: {}
}
```

**需要回答的问题**:
1. 数据量级预估（单用户/单会话）
2. 查询模式分析（高频查询 vs 低频查询）
3. 数据关联性分析（哪些数据需要关联查询）

---

### 1.2 技术选型验证（1天）

#### 任务 1.2.1: IndexedDB 可行性验证

**负责人**: R15 IndexedDB 专家

**验证清单**:
- [ ] IndexedDB 版本兼容性检测
- [ ] 5万条记录插入性能测试
- [ ] 复杂查询性能测试
- [ ] 事务处理正确性验证

**快速验证脚本** (可立即运行):
```javascript
// indexeddb-test.js
const DB_NAME = 'baccarat_test';
const DB_VERSION = 1;

// 创建测试数据
function createTestData(count = 10000) {
  const data = [];
  for (let i = 0; i < count; i++) {
    data.push({
      id: i,
      timestamp: Date.now() - (count - i) * 1000,
      result: ['B', 'P', 'T'][Math.floor(Math.random() * 3)],
      bet: Math.floor(Math.random() * 1000) + 100,
      won: Math.random() > 0.5,
      strategy: ['trend', 'jump', 'dragon'][Math.floor(Math.random() * 3)]
    });
  }
  return data;
}

// 性能测试
async function performanceTest() {
  console.log('=== IndexedDB 性能测试 ===');
  
  const start = Date.now();
  const db = await openDB();
  const openTime = Date.now() - start;
  console.log(`数据库打开: ${openTime}ms`);
  
  const testData = createTestData(10000);
  
  const insertStart = Date.now();
  await bulkInsert(db, testData);
  const insertTime = Date.now() - insertStart;
  console.log(`10000条插入: ${insertTime}ms (${10000/insertTime*1000}/s)`);
  
  const queryStart = Date.now();
  const results = await queryByStrategy(db, 'trend');
  const queryTime = Date.now() - queryStart;
  console.log(`查询耗时: ${queryTime}ms, 结果: ${results.length}条`);
  
  const rangeStart = Date.now();
  const rangeResults = await queryByTimeRange(db, Date.now() - 86400000, Date.now());
  const rangeTime = Date.now() - rangeStart;
  console.log(`范围查询: ${rangeTime}ms, 结果: ${rangeResults.length}条`);
  
  return { openTime, insertTime, queryTime, rangeTime };
}
```

---

### 1.3 最小可行原型（MVP）（3天）

#### 任务 1.3.1: 统一存储接口实现

**负责人**: R18 适配器设计师

**需要创建的文件结构**:
```
/storage/
├── index.js              // 统一入口
├── interface.js          // 存储接口定义
├── local-adapter.js      // LocalStorage 适配器
├── indexeddb-adapter.js  // IndexedDB 适配器
├── cache.js              // 缓存层
├── migration.js          // 迁移工具
└── utils.js              // 工具函数
```

**存储接口设计**:
```javascript
// /storage/interface.js

/**
 * 统一存储接口
 */
class StorageAdapter {
  /**
   * 保存数据
   * @param {string} collection - 集合名称
   * @param {Object} data - 数据对象
   * @param {Object} [options] - 选项 { ttl, overwrite }
   * @returns {Promise<string>} - 记录ID
   */
  async save(collection, data, options) { throw new Error('Not implemented'); }
  
  /**
   * 批量保存
   * @param {string} collection
   * @param {Array} items
   */
  async bulkSave(collection, items) { throw new Error('Not implemented'); }
  
  /**
   * 查询单条记录
   * @param {string} collection
   * @param {string} id
   */
  async get(collection, id) { throw new Error('Not implemented'); }
  
  /**
   * 查询列表
   * @param {string} collection
   * @param {Object} [filter] - 过滤条件
   * @param {Object} [options] - { limit, offset, sort }
   */
  async list(collection, filter, options) { throw new Error('Not implemented'); }
  
  /**
   * 更新记录
   * @param {string} collection
   * @param {string} id
   * @param {Object} updates
   */
  async update(collection, id, updates) { throw new Error('Not implemented'); }
  
  /**
   * 删除记录
   * @param {string} collection
   * @param {string} id
   */
  async delete(collection, id) { throw new Error('Not implemented'); }
  
  /**
   * 批量删除
   * @param {string} collection
   * @param {Array} ids
   */
  async bulkDelete(collection, ids) { throw new Error('Not implemented'); }
  
  /**
   * 统计数量
   * @param {string} collection
   * @param {Object} [filter]
   */
  async count(collection, filter) { throw new Error('Not implemented'); }
  
  /**
   * 关闭连接
   */
  async close() { throw new Error('Not implemented'); }
}

module.exports = StorageAdapter;
```

#### 任务 1.3.2: IndexedDB 适配器实现

**负责人**: R15 IndexedDB 专家

**IndexedDB Schema 设计**:
```javascript
// /storage/indexeddb-adapter.js

const DB_CONFIG = {
  name: 'baccarat_storage',
  version: 1,
  stores: {
    sessions: {
      keyPath: 'id',
      indexes: [
        { name: 'startTime', keyPath: 'startTime' },
        { name: 'endTime', keyPath: 'endTime' },
        { name: 'profitLoss', keyPath: 'profitLoss' }
      ]
    },
    session_logs: {
      keyPath: 'id',
      indexes: [
        { name: 'sessionId', keyPath: 'sessionId' },
        { name: 'timestamp', keyPath: 'timestamp' },
        { name: 'strategy', keyPath: 'strategy' }
      ]
    },
    settings: {
      keyPath: 'key',
      indexes: []
    },
    stats: {
      keyPath: 'key',
      indexes: [
        { name: 'date', keyPath: 'date' }
      ]
    }
  }
};

class IndexedDBAdapter extends StorageAdapter {
  constructor(config = {}) {
    super();
    this.config = { ...DB_CONFIG, ...config };
    this.db = null;
  }
  
  async connect() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(this.config.name, this.config.version);
      
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        this.db = request.result;
        resolve(this.db);
      };
      
      request.onupgradeneeded = (event) => {
        const db = event.target.result;
        
        Object.entries(this.config.stores).forEach(([name, config]) => {
          if (!db.objectStoreNames.contains(name)) {
            const store = db.createObjectStore(name, { keyPath: config.keyPath });
            config.indexes.forEach(index => {
              store.createIndex(index.name, index.keyPath, { unique: index.unique || false });
            });
          }
        });
      };
    });
  }
  
  async save(collection, data, options = {}) {
    if (!this.db) await this.connect();
    
    return new Promise((resolve, reject) => {
      const transaction = this.db.transaction(collection, 'readwrite');
      const store = transaction.objectStore(collection);
      const request = store.put(data);
      
      request.onerror = () => reject(request.error);
      request.onsuccess = () => resolve(request.result);
    });
  }
  
  async list(collection, filter = {}, options = {}) {
    if (!this.db) await this.connect();
    
    return new Promise((resolve, reject) => {
      const transaction = this.db.transaction(collection, 'readonly');
      const store = transaction.objectStore(collection);
      const results = [];
      
      let request;
      if (filter.index) {
        const index = store.index(filter.index);
        request = index.getAll(filter.value);
      } else {
        request = store.getAll();
      }
      
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        let data = request.result || [];
        
        // 应用额外过滤
        if (filter.additional) {
          data = data.filter(item => {
            return Object.entries(filter.additional).every(([key, value]) => {
              return item[key] === value;
            });
          });
        }
        
        // 排序
        if (options.sort) {
          const { field, order = 'asc' } = options.sort;
          data.sort((a, b) => {
            const va = a[field], vb = b[field];
            return order === 'asc' ? va - vb : vb - va;
          });
        }
        
        // 分页
        if (options.offset || options.limit) {
          data = data.slice(options.offset || 0, (options.offset || 0) + (options.limit || data.length));
        }
        
        resolve(data);
      };
    });
  }
  
  async close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }
}

module.exports = IndexedDBAdapter;
```

---

### 1.4 迁移工具开发（2天）

#### 任务 1.4.1: LocalStorage → IndexedDB 迁移器

**负责人**: R06 迁移架构师

**迁移流程设计**:
```javascript
// /storage/migration.js

class DataMigrator {
  constructor(oldStorage, newStorage) {
    this.oldStorage = oldStorage;
    this.newStorage = newStorage;
    this.progress = 0;
    this.errors = [];
  }
  
  async migrate() {
    console.log('开始数据迁移...');
    
    // 1. 读取旧数据
    const oldData = this.oldStorage.readAll();
    console.log(`读取到 ${Object.keys(oldData).length} 个数据项`);
    
    // 2. 转换数据格式
    const convertedData = this.convertData(oldData);
    console.log('数据格式转换完成');
    
    // 3. 写入新存储
    await this.writeToNewStorage(convertedData);
    console.log(`迁移完成, 成功率: ${(this.progress / Object.keys(oldData).length * 100).toFixed(1)}%`);
    
    // 4. 验证数据
    const verificationResult = await this.verifyData();
    console.log(`验证结果: ${verificationResult.valid ? '通过' : '失败'}`);
    
    // 5. 备份旧数据
    await this.backupOldData();
    
    return {
      success: this.errors.length === 0,
      migrated: this.progress,
      errors: this.errors,
      verification: verificationResult
    };
  }
  
  convertData(oldData) {
    return {
      settings: {
        key: 'global',
        ...oldData.settings
      },
      sessions: oldData.completedSessions || [],
      currentSession: oldData.currentSession || null,
      // ... 其他数据转换
    };
  }
  
  async writeToNewStorage(data) {
    for (const [collection, items] of Object.entries(data)) {
      if (Array.isArray(items)) {
        await this.newStorage.bulkSave(collection, items);
      } else {
        await this.newStorage.save(collection, items);
      }
      this.progress++;
    }
  }
  
  async verifyData() {
    // 抽样验证数据完整性
    const sessions = await this.newStorage.list('sessions');
    const settings = await this.newStorage.get('settings', 'global');
    
    return {
      valid: sessions.length > 0 && settings !== null,
      sessionsCount: sessions.length,
      hasSettings: settings !== null
    };
  }
  
  async backupOldData() {
    const backup = this.oldStorage.readAll();
    const blob = new Blob([JSON.stringify(backup)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    
    // 提供下载
    const a = document.createElement('a');
    a.href = url;
    a.download = `backup-before-migration-${Date.now()}.json`;
    a.click();
    
    URL.revokeObjectURL(url);
  }
}

module.exports = DataMigrator;
```

---

## 二、立即可以运行的验证脚本

### 脚本 1: 当前数据量检查

```javascript
// check-current-data.js
function checkCurrentData() {
  console.log('=== 当前数据状态检查 ===\n');
  
  const state = JSON.parse(localStorage.getItem('baccarat_state') || '{}');
  
  // 检查各数据量
  const checks = {
    sessions: (state.completedSessions || []).length,
    totalSessionLogs: (state.completedSessions || []).reduce((sum, s) => sum + (s.sessionLog?.length || 0), 0),
    currentLog: (state.sessionLog || []).length,
    settings: Object.keys(state.settings || {}).length,
    customStrategies: (state.customStrategies || []).length
  };
  
  console.table(checks);
  
  // 计算数据大小
  const dataSize = new Blob([JSON.stringify(state)]).size;
  console.log(`\n总数据大小: ${(dataSize / 1024).toFixed(2)} KB (${(dataSize / 1024 / 1024).toFixed(2)} MB)`);
  
  // 估算 IndexedDB 容量需求
  const estimatedIDBSize = dataSize * 1.5; // IndexedDB 存储效率稍低
  console.log(`IndexedDB 估算需求: ${(estimatedIDBSize / 1024).toFixed(2)} KB`);
  
  // localStorage 剩余空间
  console.log(`\nlocalStorage 限制: 5 MB`);
  console.log(`剩余空间估算: ${(5 - dataSize / 1024 / 1024).toFixed(2)} MB`);
  
  return { checks, dataSize };
}

checkCurrentData();
```

### 脚本 2: IndexedDB 兼容性测试

```javascript
// check-idb-compatibility.js
function checkCompatibility() {
  console.log('=== 浏览器兼容性检查 ===\n');
  
  const features = {
    indexeddb: !!window.indexedDB,
    indexeddb_ver: window.indexedDB ? 'IndexedDB 3.0' : '不支持',
    file_system_api: !!window.showSaveFilePicker,
    web_sql: !!window.openDatabase,
    storage_estimate: !!navigator.storage?.estimate
  };
  
  console.table(features);
  
  // IndexedDB 版本检测
  if (window.indexedDB) {
    console.log('\nIndexedDB 详细信息:');
    console.log('- 支持对象存储: ✓');
    console.log('- 支持索引: ✓');
    console.log('- 支持事务: ✓');
    console.log('- 最大存储限制: 无硬限制（通常数GB）');
  }
  
  // 存储空间估算
  if (navigator.storage?.estimate) {
    navigator.storage.estimate().then(estimate => {
      console.log(`\n当前存储使用: ${(estimate.usage / 1024 / 1024).toFixed(2)} MB`);
      console.log(`可用存储估计: ${(estimate.quota / 1024 / 1024).toFixed(2)} MB`);
    });
  }
  
  return features;
}

checkCompatibility();
```

---

## 三、下一步行动

### 立即可做（今天）

1. ✅ 创建技术选型文档 - **已完成**
2. ⏳ 运行数据量检查脚本
3. ⏳ 运行兼容性测试脚本
4. ⏳ 创建 MVP 原型仓库结构

### 本周任务

1. 完成数据结构审计（R09）
2. 实现 IndexedDB 适配器（R15）
3. 实现统一存储接口（R18）
4. 开发迁移工具（R06）

### 下周任务

1. 集成测试（R28）
2. 性能测试（R29）
3. 安全性检查（R30）
4. 灰度发布

---

## 四、资源需求

| 角色 | 时间投入 | 优先级 |
|-----|---------|--------|
| R09 数据分析师 | 2天 | P0 |
| R15 IndexedDB 专家 | 3天 | P0 |
| R18 适配器设计师 | 2天 | P0 |
| R06 迁移架构师 | 2天 | P1 |
| R28 集成测试师 | 2天 | P1 |
| R29 压力测试师 | 1天 | P2 |

**总计**: 约 12 人天

---

> **执行状态**: 就绪  
> **下一步**: 运行验证脚本 → 创建 MVP


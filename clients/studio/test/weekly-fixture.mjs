// One issue as GET /v1/research/weekly/{id} returns it, with the shape and size of a real week.
const M = (key, label, tier) => ({ key, label, tier, goal: 'max' })
const cell = (value, delta, top = false) => ({ value, top, ...(delta == null ? {} : { delta, level: delta > 2 ? 3 : delta < 0 ? -1 : 1 }) })
export const scope = 'user:alice/domain:research/project:vision'
export const issue = (more = {}) => ({
  id: 'w2', scope_id: scope, period_start: '2026-12-22T09:00:00Z', period_end: '2026-12-29T09:00:00Z', state: 'done', task_id: 't',
  stats: { runs: 61, experiments: 34, left: 27, findings: 18, running: 2, queued: 18 },
  metrics: [M('mr', 'mR@50 triplet', 'main'), M('tail', 'tail Acc@1', 'target'), M('zs', 'zero-shot R@50', 'target'), M('obj', 'R@1 obj', 'guard')],
  baselines: [{ code: 'B-01', name: 'OCRL', values: { mr: 61.2, tail: 40.5, zs: 25.1 } }],
  picks: {
    'obj-encoder/locenc-s2020': { variant_id: 'v1', step: 46, values: { mr: cell(71.2, 10, true), tail: cell(43, 2.5), zs: cell(32, 6.9), obj: cell(60.1, null, true) } },
    'c2c-hyp/hyp-e2e': { variant_id: 'v2', step: 45, values: { mr: cell(66.5, 5.3), tail: cell(39.4, -1.1), zs: cell(33.4, 8.3, true), obj: cell(55.3) } },
    'role-borrow/bench': { variant_id: 'v3', step: null, values: {} },
  },
  left: ['geo/a<b>', 'geo/b'], documents: [],
  parts: {
    summary: { headline: '物体识别是当前上限，局部编码器先把它抬高了', points: [{ text: '六成错误的三元组卡在物体对的排名上，换谓词头解决不了' }, { text: '局部编码器在两个种子上都有效' }], next: [{ text: '用严格 128 点重做局部编码器', why: '现在用 512 点，和别的方法比不公平' }, { text: '在整模里接上反向核验', why: '离线已经有效，还没有训练过' }] },
    experiments: { items: [
      { ref: 'obj-encoder/locenc-s2020', role: 'lead', title: '局部几何编码器', why: '三元组的分数不会超过物体对的分数，物体猜错就没有机会', design: '把整体池化的点云编码器换成按邻域聚合的，邻域大小用米制', result: '物体更准带动三元组和零样本一起提升，两个种子都重复了', metrics: ['mr', 'tail', 'zs', 'obj'], next: '' },
      { ref: 'c2c-hyp/hyp-e2e', role: 'edge', title: '按物体对假设打分', why: '没见过的组合两端都是少见物体', design: '对前几个物体对假设分别预测谓词，再合起来排序', result: '零样本是项目最好，尾部略降；只有一个种子', metrics: ['mr', 'tail', 'zs'], next: '和局部编码器合在一起训练' },
      { ref: 'role-borrow/bench', role: 'clue', title: '按角色借用几何', why: '想让少见类别借用同类角色的几何', design: '离线比较按角色借、按类名借和不借', result: '按角色借和不借一样，说明同角色的几何并不相近', metrics: [], next: '改为只在同一次扫描里借用' }] },
    figures: { items: [
      { ref: 'obj-encoder/locenc-s2020', caption: '局部编码器放在哪里', nodes: [{ id: 'pts', label: '物体点云', kind: 'input', note: '每个物体 512 点' }, { id: 'box', label: '包围盒', kind: 'input' }, { id: 'loc', label: '局部几何编码器', kind: 'new', note: '米制邻域，三种尺度' }, { id: 'edge', label: '关系编码器' }, { id: 'gnn', label: '图网络', note: '物体和关系互相更新' }, { id: 'head', label: '物体和谓词分类' }, { id: 'out', label: '三元组排序', kind: 'output' }],
        edges: [{ from: 'pts', to: 'loc' }, { from: 'box', to: 'edge' }, { from: 'loc', to: 'edge' }, { from: 'loc', to: 'gnn', label: '物体特征' }, { from: 'edge', to: 'gnn' }, { from: 'gnn', to: 'head' }, { from: 'head', to: 'out' }] }] },
    findings: { items: [{ ref: 'F-44', id: 'f44', kind: 'problem', say: '三元组永远排在它的物体对之后，物体猜错就没有机会', so: '先提高物体识别' }, { ref: 'F-54', id: 'f54', kind: 'phenomenon', say: '按中心距离找不到支撑物，按表面间隙排第一', so: '注意力改用表面间隙' }] },
    paper: { say: '主线改为“物体上限”，方法一节重写', items: ['新增上限的证明和测量'], gap: '严格 128 点的对照' },
  },
  table: { metrics: ['mr', 'tail', 'zs'], best: [[71.2, 66.5], [43, 40.5], [33.4, 32]], rows: [{ label: 'OCRL', ref: null, values: [61.2, 40.5, 25.1] }, { label: 'obj-encoder/locenc-s2020', ref: 'obj-encoder/locenc-s2020', values: [71.2, 43, 32] }, { label: 'c2c-hyp/hyp-e2e', ref: 'c2c-hyp/hyp-e2e', values: [66.5, 39.4, 33.4] }], latex: '\\begin{table}[t]\n\\textbf{71.20}\n\\end{table}\n', markdown: '| a |' },
  markdown: '# 周报\n', ...more,
})
export const entries = [{ id: 'w2', period_start: '2026-12-22T09:00:00Z', period_end: '2026-12-29T09:00:00Z', state: 'done', headline: '' }, { id: 'w1', period_start: '2026-12-15T09:00:00Z', period_end: '2026-12-22T09:00:00Z', state: 'done', headline: '' }]

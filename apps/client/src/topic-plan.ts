export type Language = 'zh' | 'en' | 'auto';
export type Intent = 'general' | 'facts' | 'experience';
export const domains = {
  general: '通用', game: '游戏', software: '软件与技术', product: '消费产品', research: '学术研究',
};
export type Domain = keyof typeof domains;

export function detectDomain(subject: string): Domain {
  if (/游戏|手游|端游|原神|黑神话|星穹铁道|鸣潮|\b(game[s]?|gameplay|genshin impact|minecraft|rpg)\b/i.test(subject)) return 'game';
  if (/论文|学术|研究|实验|\b(study|research|paper)\b/i.test(subject)) return 'research';
  if (/软件|开源|框架|数据库|编程|\b(api|sdk|python|react|postgresql|software)\b/i.test(subject)) return 'software';
  if (/手机|耳机|相机|笔记本电脑|汽车|\b(iphone|headphones|camera|laptop)\b/i.test(subject)) return 'product';
  return 'general';
}

type Direction = [intent: Intent, label: string, zh: string, en: string];
const directions: Record<Domain, Direction[]> = {
  general: [
    ['general', '背景概览', '介绍 资料', 'overview'],
    ['facts', '一手资料', '官方资料 公告', 'official announcements'],
    ['experience', '各方反馈', '口碑 亲历评价', 'reviews firsthand accounts'],
    ['facts', '交叉核对', '独立报道 事实核查', 'independent reporting fact check'],
  ],
  game: [
    ['general', '玩法概览', '玩法 机制 新手指南', 'gameplay mechanics guide'],
    ['facts', '版本变动', '官方 更新公告', 'official patch notes'],
    ['experience', '玩家评价', '玩家口碑 游戏体验 评测', 'player reviews gameplay'],
    ['experience', '长期体验', '长期游玩 付费 平衡性 讨论', 'long term player feedback monetization balance'],
  ],
  software: [
    ['general', '入门与用例', '入门教程 应用场景', 'tutorial use cases'],
    ['facts', '版本兼容', '官方文档 版本 兼容性', 'official documentation compatibility'],
    ['experience', '实践反馈', '使用经验 常见问题', 'user reviews common issues'],
    ['facts', '性能验证', '基准测试 测试环境', 'benchmarks test environment'],
  ],
  product: [
    ['general', '型号对比', '型号 功能 对比', 'model comparison features'],
    ['facts', '产品规格', '官网 参数 说明书', 'official specifications manual'],
    ['experience', '使用口碑', '用户口碑 长期使用 评测', 'long term owner reviews'],
    ['facts', '独立实测', '第三方 实测 数据', 'independent test results'],
  ],
  research: [
    ['general', '研究综述', '文献综述 研究进展', 'literature review'],
    ['facts', '原始证据', '原始论文 方法 数据集', 'original paper methods dataset'],
    ['experience', '实践与局限', '应用案例 实践反馈 局限', 'case studies practical limitations'],
    ['facts', '重复验证', '复现研究 系统评价', 'replication studies systematic review'],
  ],
};

export function topicPlan(topic: string, domain: Domain, language: Language, intent: Intent) {
  const english = language === 'en' || (language === 'auto' && /[a-z]/i.test(topic) && !/\p{Script=Han}/u.test(topic));
  return directions[domain].map(([goal, label, zh, en]) => ({
    intent: goal, label, query: topic ? topic + ' ' + (english ? en : zh) : '',
  })).sort((a, b) => Number(b.intent === intent) - Number(a.intent === intent));
}

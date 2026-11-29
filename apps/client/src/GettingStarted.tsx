import { useId, useState } from 'react';

const steps = [
  {
    title: '建立或选择主题',
    content: <p>在主题目录点击“创建主题”，取一个便于辨认的名称，例如“旅行资料”。也可以直接打开已有主题。主题目录在宽屏左侧、窄屏上方。</p>,
  },
  {
    title: '上传文件或采集指定网页',
    content: <><p>打开主题的“资料与检索”，在“采集资料”中选择本地文件，填写来源 ID，再提交。支持 TXT、Markdown、静态 HTML 和文本 PDF；第一次可以先试一份短文。</p><p>导入 Obsidian 时，选择“Obsidian vault 文件夹”。只导入 .md/.markdown；.obsidian、.trash 和附件会忽略。目录路径仅用于本机筛选和生成来源 ID，不会发送；笔记文件名和正文会发送至本机 API，正文中的路径文字也会保留。双链、Frontmatter 和嵌入语法按原文保留，不解析。每批为完整快照，最多16篇、原文和归一化文本各64 KiB、64块；更新主题时须包含所有尚未移除的来源，不支持增量追加。</p><p>需要网页时，先在采集授权中明确允许的 HTTPS 主机和期限，再提交指定网址。网页采集授权与模型外发授权分别设置。</p></>,
  },
  {
    title: '等待索引完成',
    content: <><p>提交后查看采集进度，等到“索引已完成，可检索本次资料”，再开始检索。采集成功或任务已排队，都不代表索引已经就绪。</p><p>“最近任务”可查看索引任务；成功结果还需是当前有效索引。若长时间排队，请核对本机 Worker 是否运行；结果未知时先用原恢复 key 查询，不要重复提交。</p></>,
  },
  {
    title: '检索并核验原文',
    content: <><p>在“资料与检索”的“从原文寻找证据”中输入问题或关键词，点击“检索候选”。找到相关片段后，点击“核验并选用此证据”，对照本次回传的原文与来源位置。</p><p>候选相关不等于结论正确。资料变更后需重新检索、核验；没有合适证据时，可以先补充资料。</p></>,
  },
  {
    title: '需要模型回答时，先配置与授权',
    content: <><p>网页不接收模型密钥。使用本机 launcher 时，在数据根目录的 <code>text-model.json</code> 配置已审核的模型与密钥，再重新启动服务；手工启动服务才使用服务端 <code>.env</code>。</p><p>打开“模型与授权”，核对模型与端点，设置月度、主题、单次预算及到期时间，再逐项选择允许外发的数据并明确同意。配置密钥不等于授权，个人记忆也不会默认外发。</p></>,
  },
  {
    title: '开始对话，按需补充资料',
    content: <><p>配置并授权后，在“会话与聊天”创建会话、手动发送问题，并核对回答中的引用。证据不足时，到“问题补采”明确问题和指定网址，或回“资料与检索”上传文件。</p><p>“自动补采”也需事先明确网址、次数、请求上限和期限，不会全网搜索。补采索引完成后，返回会话手动重新提问，不会自动收费重答。</p></>,
  },
  {
    title: '管理记忆与删除范围',
    content: <><p>在“记忆管理”明确保存、更正或忘记主题记忆、个人记忆；聊天内容不会自动成为个人记忆。</p><p>仅移除某份资料，用“资料与检索”的资料移除；会话也可单独移除。普通移除会保留原件或历史，不等于彻底删除。</p><p>需要清除整个主题时，打开“主题隐私清除”，先预览范围再明确确认。清除不可逆，会永久封存主题 ID；必要费用记录、跨主题个人偏好和外部备份仍保留，备份须另行清理。</p></>,
  },
];

export function GettingStarted() {
  const id = useId();
  const [expanded, setExpanded] = useState<number | null>(0);
  return <section className="getting-started" aria-labelledby={`${id}-title`}>
    <p className="eyebrow">你的资料，一处工作</p>
    <h1 id={`${id}-title`}>从一个主题开始</h1>
    <p className="getting-started-intro">先放入一份资料，找到并核验一条原文证据，再按需开启对话。</p>
    <p className="getting-started-note">没有模型 key 也能上传资料、建立本机索引并检索核验，无需先配置聊天模型。</p>
    <ol className="getting-started-steps" aria-label="首次使用步骤">
      {steps.map((step, index) => <li key={step.title}>
        <h2><button type="button" id={`${id}-step-${index}`} aria-expanded={expanded === index} aria-controls={`${id}-content-${index}`} onClick={() => setExpanded(current => current === index ? null : index)}>
          <span className="getting-started-number" aria-hidden="true">{String(index + 1).padStart(2, '0')}</span>
          <span>{step.title}</span><span className="getting-started-toggle" aria-hidden="true">{expanded === index ? '−' : '+'}</span>
        </button></h2>
        <div id={`${id}-content-${index}`} role="region" aria-labelledby={`${id}-step-${index}`} hidden={expanded !== index} className="getting-started-content">{step.content}</div>
      </li>)}
    </ol>
    <p className="getting-started-footnote">这是操作说明；实际进度以主题中的任务、索引与授权回执为准。</p>
  </section>;
}

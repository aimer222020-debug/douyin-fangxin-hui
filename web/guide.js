import { channels, button } from './views.js';

const guides = {
  bark: {
    audience: 'iPhone · 需要 Apple ID 和通知权限',
    steps: [
      ['安装 Bark', '在 App Store 搜索 Bark，打开后允许发送通知。', 'bark-step1-install.png'],
      [
        '复制专属地址',
        '在首页复制 https://api.day.app/你的密钥，只保留地址和设备密钥，不含示例消息。',
        'bark-step2-copy-url.png',
      ],
    ],
    faq: '没有收到？检查 iOS 的通知权限、专注模式和设备密钥。仅支持官方 api.day.app。',
  },
  ntfy: {
    audience: 'Android · 需要能访问 ntfy.sh 的网络',
    steps: [
      ['安装 ntfy', '打开应用，允许通知，按需允许后台运行。', 'ntfy-step1-install.png'],
      [
        '订阅随机主题',
        '点 +，使用长随机英文、数字、短横线组成的主题名。复制 https://ntfy.sh/主题名。公开服务中知道主题名的人也能订阅，请勿使用姓名或手机号。',
        'ntfy-step2-topic.png',
      ],
    ],
    faq: '国内网络收不到？确认主题大小写和后台权限，网络不稳定可改用 Server酱。',
  },
  serverchan: {
    audience: '微信 · 需要微信账号并关注对应服务号',
    steps: [
      [
        '微信扫码登录',
        '在 sct.ftqq.com 扫码登录，按官方页面提示绑定微信接收通道。',
        'serverchan-step1-login.png',
      ],
      [
        '复制 SendKey',
        '打开个人 SendKey 页面，复制完整的 SCT 开头的值，不需要拼接 URL。',
        'serverchan-step2-key.png',
      ],
    ],
    faq: '提示限额？免费版可能每天只有 5 条，以官方当前额度为准。测试消息也可能占用额度。',
  },
  pushplus: {
    audience: '微信 · 需要绑定 PushPlus 公众号',
    steps: [
      [
        '登录 PushPlus',
        '在 www.pushplus.plus 扫码登录，关注公众号并开启提醒。',
        'pushplus-step1-login.png',
      ],
      ['获取 token', '在一对一推送页复制个人 token，不要复制整个示例地址。', 'pushplus-step2-token.png'],
    ],
    faq: '已受理却没有消息？检查公众号绑定、接收设置及服务商额度。',
  },
};
export function guide(key = 'bark') {
  const g = guides[key];
  const steps = [
    ...g.steps,
    [
      '填入任务',
      `新建或编辑自己的任务，在「手机通知」中选择 ${channels[key]}，粘贴上一步的值并保存。不要把密钥发给其他人。`,
      'task-notification.png',
    ],
    [
      '测试推送',
      '进入「接入状态检查」，找到自己的任务，点击「测试推送」，以手机实际收到为准。演示模式不会联系服务商。',
      'test-push-result.png',
    ],
  ];
  return (
    `<nav>${Object.entries(channels)
      .map(([v, name]) => button('tutorial', name, key === v ? 'active' : '', v))
      .join('')}</nav><p>${g.audience}</p>` +
    steps
      .map(
        ([name, desc, file], i) =>
          `<h3>${i + 1}. ${name}</h3><p>${desc}</p><div class="shot"><span>示意图待补充 · ${file}</span><img hidden alt="${name}示意图" src="/static/tutorial/${file}"></div>`,
      )
      .join('') +
    `<details open><summary>常见问题</summary><p>${g.faq}</p></details>`
  );
}

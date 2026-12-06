// 抖音单条视频抓取脚本（自包含于 scripts/douyin_js/）：
// 使用 Playwright 持久化 context 打开作品页（自动按 Chrome → Edge → Playwright Chromium 降级），
// 拦截 aweme/v1/web/aweme/detail 获取 play_addr / download_addr，
// 再交给 douyin-media-download.js 下载并经 ffprobe 校验音视频轨。
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');
const { resolveDouyinShortUrl } = require('./douyin-link-resolver');
const { downloadDouyinMedia } = require('./douyin-media-download');

// 补齐 macOS / Linux GUI Agent 常见的 PATH 缺失
if (process.platform !== 'win32') {
  const extra = ['/opt/homebrew/bin', '/usr/local/bin', path.join(os.homedir(), '.local/bin')];
  const cur = (process.env.PATH || '').split(':').filter(Boolean);
  for (const dir of extra.reverse()) {
    if (fs.existsSync(dir) && !cur.includes(dir)) cur.unshift(dir);
  }
  process.env.PATH = cur.join(':');
}

const profileDir =
  process.env.DOUYIN_BROWSER_PROFILE ||
  path.join(os.homedir(), '.local/share/baize-media-download/douyin-browser-profile');

async function launchBrowserContext() {
  fs.mkdirSync(profileDir, { recursive: true, mode: 0o700 });
  const baseOpts = {
    headless: true,
    args: ['--disable-blink-features=AutomationControlled']
  };
  const attempts = [
    { label: 'chrome', opts: { ...baseOpts, channel: 'chrome' } },
    { label: 'msedge', opts: { ...baseOpts, channel: 'msedge' } },
    { label: 'chromium', opts: { ...baseOpts } }
  ];
  const errors = [];
  for (const { label, opts } of attempts) {
    try {
      return await chromium.launchPersistentContext(profileDir, opts);
    } catch (err) {
      errors.push(`${label}: ${String(err.message || err).split('\n')[0]}`);
    }
  }
  throw new Error(
    `未找到可用浏览器（已依次尝试 Chrome / Edge / Playwright Chromium），请安装 Google Chrome 或运行 ./setup.sh。详情：${errors.join(' | ')}`
  );
}

async function getVideo(videoId) {
  const context = await launchBrowserContext();
  try {
    const page = context.pages()[0] || await context.newPage();
    const responses = [];
    page.on('response', response => {
      let url;
      try {
        url = new URL(response.url());
      } catch {
        return;
      }
      if (!url.hostname.endsWith('.douyin.com') || url.pathname !== '/aweme/v1/web/aweme/detail/' ||
          url.searchParams.get('aweme_id') !== videoId) return;
      response.json().then(data => responses.push(data)).catch(() => {});
    });
    const navigation = await page.goto('https://www.douyin.com/video/' + videoId, {
      waitUntil: 'domcontentloaded', timeout: 26000
    });
    if (navigation?.status() === 403) throw new Error('作品页面 HTTP 403');
    const until = Date.now() + 12000;
    let index = 0;
    while (Date.now() < until) {
      if (responses[index]) {
        const data = responses[index++];
        if (data?.status_code === 0 && String(data.aweme_detail?.aweme_id) === videoId) return data.aweme_detail;
      } else {
        await new Promise(resolve => setTimeout(resolve, 250));
      }
    }
    const dialog = (await page.locator('[role="dialog"]').allTextContents()).join(' ');
    if (/验证码|安全验证|滑块/.test(dialog)) throw new Error('作品页面要求安全验证');
    if (/扫码登录|请先登录/.test(dialog)) throw new Error('作品页面要求登录');
    throw new Error('浏览器没有取得与目标 ID 匹配的作品数据');
  } finally {
    await context.close();
  }
}

function safeName(value, limit, fallback) {
  return Array.from(String(value || '').replace(/[\\/:*?"<>|#@]/g, '').trim().replace(/\s+/g, '_'))
    .slice(0, limit).join('') || fallback;
}

async function main() {
  const [input, outputDir] = process.argv.slice(2);
  if (!input || !outputDir) throw new Error('用法：node scripts/download-douyin-video.js <抖音链接或视频ID> <输出目录>');
  let videoId = input;
  if (!/^\d{18,20}$/.test(videoId)) {
    const resolved = await resolveDouyinShortUrl(input);
    const url = new URL(resolved);
    if (url.protocol !== 'https:' || (!url.hostname.endsWith('.douyin.com') && !url.hostname.endsWith('.iesdouyin.com'))) {
      throw new Error('需要抖音视频链接');
    }
    videoId =
      url.searchParams.get('modal_id')?.match(/^(\d{18,20})$/)?.[1] ||
      url.pathname.match(/\/(?:video|note)\/(\d{18,20})/)?.[1] ||
      url.pathname.match(/\/share\/(?:video|note)\/(\d{18,20})/)?.[1];
  }
  if (!videoId) throw new Error('未取得抖音视频 ID');
  const item = await getVideo(videoId);
  if (item.images?.length || item.image_post_info?.images?.length || !item.video) {
    throw new Error('此作品不是视频');
  }
  const addresses = [...new Set([...(item.video.play_addr?.url_list || []), ...(item.video.download_addr?.url_list || [])])]
    .filter(url => typeof url === 'string' && url.startsWith('https://'));
  const author = safeName(item.author?.nickname, 20, '抖音作者');
  const rawTitle = String(item.desc || item.item_title || '').trim();
  const title = safeName(rawTitle.split(/[，,。.？?！!｜；;\n]/)[0], 24, '抖音作品');
  fs.mkdirSync(outputDir, { recursive: true });
  const output = path.resolve(outputDir, `${author}-${title}-${videoId}.mp4`);
  const result = await downloadDouyinMedia(addresses, output);
  if (!result) throw new Error('作品媒体地址未提供同时包含音视频轨的 MP4');
  const stats = item.statistics || {};
  console.log(JSON.stringify({
    videoId,
    videoPath: result.videoPath,
    source: 'project-browser',
    author: item.author?.nickname || '',
    title: rawTitle.split('\n')[0].slice(0, 80),
    desc: rawTitle,
    likes: stats.digg_count ?? null,
    comments: stats.comment_count ?? null,
    saves: stats.collect_count ?? null,
    shares: stats.share_count ?? null,
    createTime: item.create_time ?? null,
  }));
}

main().catch(error => {
  console.error(String(error.message).split('\n')[0].replace(/https?:\/\/\S+/g, '[链接省略]'));
  process.exitCode = 1;
});

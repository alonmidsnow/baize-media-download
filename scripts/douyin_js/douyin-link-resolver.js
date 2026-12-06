// 抖音短链多跳解析工具（支持 v.douyin.com → douyin.com / iesdouyin.com）
const http = require('http');
const https = require('https');

function isDouyinHost(hostname = '') {
  return /(^|\.)douyin\.com$/i.test(hostname) || /(^|\.)iesdouyin\.com$/i.test(hostname);
}

function isDouyinShortUrl(url = '') {
  try {
    const parsed = new URL(url);
    return /^v\.douyin\.com$/i.test(parsed.hostname);
  } catch {
    return false;
  }
}

function defaultRequestHead(url, options = {}) {
  const timeoutMs = options.timeoutMs || 8000;
  const parsed = new URL(url);
  const client = parsed.protocol === 'http:' ? http : https;

  return new Promise((resolve, reject) => {
    const request = client.request(url, {
      method: 'HEAD',
      headers: {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
      }
    }, response => {
      response.resume();
      resolve({
        statusCode: response.statusCode,
        headers: response.headers
      });
    });

    request.setTimeout(timeoutMs, () => {
      request.destroy(new Error('抖音短链解析超时'));
    });
    request.on('error', reject);
    request.end();
  });
}

async function resolveDouyinShortUrl(url = '', options = {}) {
  const originalUrl = String(url || '').trim();
  if (!isDouyinShortUrl(originalUrl)) return originalUrl;

  const requestHead = options.requestHead || defaultRequestHead;
  const maxRedirects = Number(options.maxRedirects || 5);
  let currentUrl = originalUrl;

  for (let index = 0; index < maxRedirects; index += 1) {
    const response = await requestHead(currentUrl, options);
    const statusCode = Number(response.statusCode || 0);
    const location = response.headers?.location;

    if (statusCode >= 300 && statusCode < 400 && location) {
      const nextUrl = new URL(location, currentUrl).toString();
      const nextHost = new URL(nextUrl).hostname;
      if (!isDouyinHost(nextHost)) return originalUrl;
      currentUrl = nextUrl;
      continue;
    }

    return currentUrl;
  }

  return currentUrl;
}

module.exports = {
  resolveDouyinShortUrl
};

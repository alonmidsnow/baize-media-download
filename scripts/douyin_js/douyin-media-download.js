// 抖音媒体直链下载与 ffprobe 音视频轨完整性校验工具
const fs = require('node:fs');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');

const runFile = promisify(execFile);

async function downloadDouyinMedia(addresses, videoPath) {
  const temporary = videoPath + '.' + process.pid + '.part';
  const curlBin = process.env.CURL_BIN || 'curl';
  const ffprobeBin = process.env.FFPROBE_BIN || 'ffprobe';
  let denied = false;
  for (const address of addresses?.slice(0, 3) || []) {
    try {
      await runFile(curlBin, ['-fsSL', '--proto', '=https', '--proto-redir', '=https',
        '--connect-timeout', '8', '--max-time', '65', '-e', 'https://www.douyin.com/', '-o', temporary, address], { timeout: 70000 });
      const probe = await runFile(ffprobeBin, ['-v', 'error', '-show_entries', 'stream=codec_type',
        '-of', 'csv=p=0', temporary], { timeout: 15000 });
      const codecs = probe.stdout.trim().split(/\r?\n/);
      if (codecs.includes('video') && codecs.includes('audio')) {
        fs.renameSync(temporary, videoPath);
        return { videoPath };
      }
    } catch (error) {
      if (/\b403\b/.test(error.stderr || '')) denied = true;
    } finally {
      fs.rmSync(temporary, { force: true });
    }
  }
  if (denied) throw new Error('视频媒体 HTTP 403');
  return null;
}

module.exports = { downloadDouyinMedia };

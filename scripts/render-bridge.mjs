#!/usr/bin/env node
/**
 * SciWeaver 排版桥接 —— 直接复用 doocs/md 官方渲染管线。
 *
 * 官方来源：
 *   仓库   https://github.com/doocs/md
 *   commit 29239cdbe9e41e564288b5091e372a51af0c0d00 (2026-12-13)
 *   许可   WTFPL v2
 *   复用点 packages/mcp-server/src/render-article.ts 的 buildRenderedOutput()
 *          —— 这是官方自己提供的「把 Markdown 变成公众号兼容 HTML」的入口。
 *
 * **官方源码零改动**：本脚本只做调用与文件读写，所有适配都在这一层完成。
 *
 * 用法：
 *   node --import <tsx-loader-url> scripts/render-bridge.mjs \
 *        --in 稿件.md --out 稿件.html [--theme grace]
 *
 * 只做渲染，不做任何内容改写：输入 Markdown 的正文原样进入渲染管线。
 */

import fs from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import { fileURLToPath, pathToFileURL } from 'node:url'

// Windows 下 import.meta.url 是 file:///E:/... ，必须用 fileURLToPath 转回本地路径，
// 否则会把 "E:" 当成 URL scheme（ERR_UNSUPPORTED_ESM_URL_SCHEME）。
const HERE = path.dirname(fileURLToPath(import.meta.url))
const PROJECT_ROOT = path.resolve(HERE, '..')
const VENDOR = path.join(PROJECT_ROOT, '.vendor', 'doocs-md')
const MCP_SRC = path.join(VENDOR, 'packages/mcp-server/src/render-article.ts')

function parseArgs(argv) {
  const out = { theme: 'default', primaryColor: '#0F4C81', fontSize: '16px', lineHeight: '1.75' }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--in') out.in = argv[++i]
    else if (a === '--out') out.out = argv[++i]
    else if (a === '--theme') out.theme = argv[++i]
    else if (a === '--primary') out.primaryColor = argv[++i]
    else if (a === '--font-size') out.fontSize = argv[++i]
    else if (a === '--line-height') out.lineHeight = argv[++i]
    else if (a === '--justify') out.isUseJustify = true
    else if (a === '--indent') out.isUseIndent = true
    // --config 传 JSON：品牌主题的完整参数（customCSS 等）
    else if (a === '--config') out.configPath = argv[++i]
  }
  return out
}

const args = parseArgs(process.argv.slice(2))
if (!args.in || !args.out) {
  console.error('用法：node --import tsx/esm render-bridge.mjs --in <md> --out <html> [--theme default|grace|simple] [--config <json>]')
  process.exit(2)
}

const { buildRenderedOutput } = await import(pathToFileURL(MCP_SRC).href)

const markdown = fs.readFileSync(args.in, 'utf-8')

// --config 里的参数覆盖命令行默认值（品牌主题用这条路传 customCSS 等完整参数）
let options = {
  markdown,
  theme: args.theme,
  primaryColor: args.primaryColor,
  fontSize: args.fontSize,
  lineHeight: args.lineHeight,
  isUseJustify: Boolean(args.isUseJustify),
  isUseIndent: Boolean(args.isUseIndent),
}
if (args.configPath) {
  const raw = JSON.parse(fs.readFileSync(args.configPath, 'utf-8'))
  options = { ...options, ...raw }
}

const result = await buildRenderedOutput(options)

const doc = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${path.basename(args.in, path.extname(args.in))}</title>
</head>
<body style="margin:0;padding:0;background:#fff;">
${result.html}
</body>
</html>
`

fs.mkdirSync(path.dirname(path.resolve(args.out)), { recursive: true })
fs.writeFileSync(args.out, doc, 'utf-8')

console.error(`[bridge] 渲染完成：${args.out}（${doc.length} 字节，阅读约 ${result.readingTime.minutes} 分钟）`)

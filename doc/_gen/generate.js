// RimCrow 用户使用说明生成脚本(docx-js)
// 运行: node generate.js   (在 doc/_gen 目录下)
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  Header, Footer, AlignmentType, HeadingLevel, PageNumber, PageBreak,
  BorderStyle, WidthType, TableLayoutType, ShadingType, TableOfContents,
  VerticalAlign,
} = require("docx");
const fs = require("fs");
const path = require("path");

// ── 常量与工具函数(来自 design-system.md R1 配方)─────────────────────────
const NB = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
const noBorders = { top: NB, bottom: NB, left: NB, right: NB };
const allNoBorders = { top: NB, bottom: NB, left: NB, right: NB, insideHorizontal: NB, insideVertical: NB };

// DM-1 Deep Cyan — AI/tech
const P = {
  bg: "162235", primary: "FFFFFF", accent: "37DCF2",
  cover: { titleColor: "FFFFFF", subtitleColor: "B0B8C0", metaColor: "90989F", footerColor: "687078" },
  table: { headerBg: "1B6B7A", headerText: "FFFFFF", accentLine: "1B6B7A", innerLine: "C8DDE2", surface: "EDF3F5" },
};
const c = (hex) => hex.replace("#", "");

function splitTitleLines(title, charsPerLine) {
  if (title.length <= charsPerLine) return [title];
  const breakAfter = new Set([...'，。、；：！？', ...'的与和及之在于为', ...'-_—–·/', ...' \t']);
  const lines = []; let remaining = title;
  while (remaining.length > charsPerLine) {
    let breakAt = -1;
    for (let i = charsPerLine; i >= Math.floor(charsPerLine * 0.6); i--) {
      if (i < remaining.length && breakAfter.has(remaining[i - 1])) { breakAt = i; break; }
    }
    if (breakAt === -1) {
      const limit = Math.min(remaining.length, Math.ceil(charsPerLine * 1.3));
      for (let i = charsPerLine + 1; i < limit; i++) {
        if (breakAfter.has(remaining[i - 1])) { breakAt = i; break; }
      }
    }
    if (breakAt === -1) {
      breakAt = charsPerLine;
      const prev = remaining[breakAt - 1], next = remaining[breakAt];
      if (prev && next && !breakAfter.has(prev) && !breakAfter.has(next) &&
          /[\u4e00-\u9fff]/.test(prev) && /[\u4e00-\u9fff]/.test(next)) breakAt -= 1;
    }
    lines.push(remaining.slice(0, breakAt).trim());
    remaining = remaining.slice(breakAt).trim();
  }
  if (remaining) lines.push(remaining);
  if (lines.length > 1 && lines[lines.length - 1].length <= 2) {
    const last = lines.pop(); lines[lines.length - 1] += last;
  }
  return lines;
}

function calcTitleLayout(title, maxWidthTwips, preferredPt = 40, minPt = 24) {
  const charWidth = (pt) => pt * 20;
  const charsPerLine = (pt) => Math.floor(maxWidthTwips / charWidth(pt));
  let titlePt = preferredPt, lines;
  while (titlePt >= minPt) {
    const cpl = charsPerLine(titlePt);
    if (cpl < 2) { titlePt -= 2; continue; }
    lines = splitTitleLines(title, cpl);
    if (lines.length <= 3) break;
    titlePt -= 2;
  }
  if (!lines || lines.length > 3) {
    const cpl = charsPerLine(minPt);
    lines = splitTitleLines(title, cpl);
    titlePt = minPt;
  }
  return { titlePt, titleLines: lines };
}

function calcCoverSpacing(params) {
  const { titleLineCount = 1, titlePt = 36, hasSubtitle = false, hasEnglishLabel = false,
    metaLineCount = 0, fixedHeight = 400, pageHeight = 16838, marginTop = 0, marginBottom = 0 } = params;
  const SAFETY = 1200;
  const usableHeight = pageHeight - marginTop - marginBottom - SAFETY;
  const titleHeight = titleLineCount * (titlePt * 23 + 200);
  const subtitleHeight = hasSubtitle ? (12 * 23 + 600) : 0;
  const englishLabelHeight = hasEnglishLabel ? (9 * 23 + 600) : 0;
  const metaHeight = metaLineCount * (10 * 23 + 100);
  const implicitParaHeight = 3 * 300;
  const contentHeight = titleHeight + subtitleHeight + englishLabelHeight + metaHeight + fixedHeight + implicitParaHeight;
  const remainingSpace = usableHeight - contentHeight;
  const safeRemaining = Math.max(remainingSpace, 400);
  const FOOTER_MIN = 800;
  const rawTop = Math.floor(safeRemaining * 0.45);
  const rawBottom = Math.floor(safeRemaining * 0.45);
  const bottomSpacing = Math.max(rawBottom, FOOTER_MIN);
  const topSpacing = Math.max(rawTop - Math.max(0, FOOTER_MIN - rawBottom), 400);
  const midSpacing = Math.max(safeRemaining - topSpacing - bottomSpacing, 0);
  return { topSpacing, midSpacing, bottomSpacing };
}

function buildCoverR1(config) {
  const padL = 1200, padR = 800;
  const availableWidth = 11906 - padL - padR - 300;
  const { titlePt, titleLines } = calcTitleLayout(config.title, availableWidth, 40, 24);
  const titleSize = titlePt * 2;
  const spacing = calcCoverSpacing({
    titleLineCount: titleLines.length, titlePt,
    hasSubtitle: !!config.subtitle, hasEnglishLabel: !!config.englishLabel,
    metaLineCount: (config.metaLines || []).length, fixedHeight: 400,
  });
  const accentLeft = { style: BorderStyle.SINGLE, size: 8, color: P.accent, space: 12 };
  const children = [];
  children.push(new Paragraph({ spacing: { before: spacing.topSpacing } }));
  if (config.englishLabel) {
    children.push(new Paragraph({
      indent: { left: padL, right: padR }, spacing: { after: 500 },
      border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: P.accent, space: 8 } },
      children: [new TextRun({ text: config.englishLabel.split("").join("  "),
        size: 18, color: P.accent, font: { ascii: "Calibri", eastAsia: "SimHei" }, characterSpacing: 40 })],
    }));
  }
  for (let i = 0; i < titleLines.length; i++) {
    children.push(new Paragraph({
      indent: { left: padL },
      spacing: { after: i < titleLines.length - 1 ? 100 : 300, line: Math.ceil(titlePt * 23), lineRule: "atLeast" },
      children: [new TextRun({ text: titleLines[i], size: titleSize, bold: true,
        color: P.cover.titleColor, font: { eastAsia: "SimHei", ascii: "Arial" } })],
    }));
  }
  if (config.subtitle) {
    children.push(new Paragraph({
      indent: { left: padL }, spacing: { after: 800 },
      children: [new TextRun({ text: config.subtitle, size: 24, color: P.cover.subtitleColor,
        font: { eastAsia: "Microsoft YaHei", ascii: "Arial" } })],
    }));
  }
  for (const line of (config.metaLines || [])) {
    children.push(new Paragraph({
      indent: { left: padL + 200 }, spacing: { after: 80 }, border: { left: accentLeft },
      children: [new TextRun({ text: line, size: 24, color: P.cover.metaColor,
        font: { eastAsia: "Microsoft YaHei", ascii: "Arial" } })],
    }));
  }
  children.push(new Paragraph({ spacing: { before: spacing.bottomSpacing } }));
  children.push(new Paragraph({
    indent: { left: padL, right: padR },
    border: { top: { style: BorderStyle.SINGLE, size: 2, color: P.accent, space: 8 } },
    spacing: { before: 200 },
    children: [
      new TextRun({ text: config.footerLeft || "", size: 16, color: P.cover.footerColor, font: { ascii: "Arial" } }),
      new TextRun({ text: "                                        " }),
      new TextRun({ text: config.footerRight || "", size: 16, color: P.cover.footerColor, font: { ascii: "Arial" } }),
    ],
  }));
  return [new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    layout: TableLayoutType.FIXED,
    borders: allNoBorders,
    rows: [new TableRow({
      height: { value: 16838, rule: "exact" },
      children: [new TableCell({
        shading: { type: ShadingType.CLEAR, fill: P.bg }, borders: noBorders, children,
      })],
    })],
  })];
}

// ── 正文构件 ─────────────────────────────────────────────────────────────
const FONT = { ascii: "Calibri", eastAsia: "Microsoft YaHei" };
const INK = "182030";

function h1(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_1,
    spacing: { before: 400, after: 160 },
    children: [new TextRun({ text, bold: true, size: 32, color: c(P.table.headerBg), font: FONT })],
  });
}
function h2(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_2,
    spacing: { before: 280, after: 120 },
    children: [new TextRun({ text, bold: true, size: 26, color: c(P.table.headerBg), font: FONT })],
  });
}
function body(text) {
  return new Paragraph({
    alignment: AlignmentType.JUSTIFIED,
    indent: { firstLine: 480 },
    spacing: { line: 312, after: 80 },
    children: [new TextRun({ text, size: 22, color: INK, font: FONT })],
  });
}
function bullet(text) {
  return new Paragraph({
    bullet: { level: 0 },
    spacing: { line: 312, after: 40 },
    children: [new TextRun({ text, size: 22, color: INK, font: FONT })],
  });
}
function codeBlock(text) {
  return new Paragraph({
    spacing: { line: 312, before: 80, after: 80 },
    indent: { left: 360 },
    shading: { type: ShadingType.CLEAR, fill: "F0F4F6" },
    border: { left: { style: BorderStyle.SINGLE, size: 6, color: P.table.accentLine, space: 8 } },
    children: [new TextRun({ text, size: 20, color: "1B6B7A", font: { ascii: "Consolas", eastAsia: "Microsoft YaHei" } })],
  });
}
function makeTable(headers, rows) {
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    layout: TableLayoutType.FIXED,
    borders: {
      top: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
      bottom: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
      left: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
      right: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
      insideHorizontal: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
      insideVertical: { style: BorderStyle.SINGLE, size: 4, color: P.table.innerLine },
    },
    rows: [
      new TableRow({
        tableHeader: true, cantSplit: true,
        children: headers.map((h) => new TableCell({
          shading: { type: ShadingType.CLEAR, fill: P.table.headerBg },
          margins: { top: 80, bottom: 80, left: 120, right: 120 },
          verticalAlign: VerticalAlign.CENTER,
          children: [new Paragraph({ children: [new TextRun({ text: h, bold: true, size: 21, color: "FFFFFF", font: FONT })] })],
        })),
      }),
      ...rows.map((r) => new TableRow({
        cantSplit: true,
        children: r.map((cell) => new TableCell({
          margins: { top: 80, bottom: 80, left: 120, right: 120 },
          shading: { type: ShadingType.CLEAR, fill: "FFFFFF" },
          verticalAlign: VerticalAlign.CENTER,
          children: [new Paragraph({ children: [new TextRun({ text: cell, size: 21, color: INK, font: FONT })] })],
        })),
      })),
    ],
  });
}

// ── 组装文档 ─────────────────────────────────────────────────────────────
const coverChildren = buildCoverR1({
  title: "RimCrow 使用说明",
  englishLabel: "R I M C R O W   U S E R   G U I D E",
  subtitle: "\u2014\u2014让 AI 帮你管理 RimWorld 模组",
  metaLines: ["版本:1.0", "日期:2026 年 9 月", "适用:RimCrow v0.24.x + MCP Server"],
  footerLeft: "RimCrow User Guide",
  footerRight: "v1.0",
});

const doc = new Document({
  styles: {
    default: { document: {
      run: { font: FONT, size: 22, color: INK },
      paragraph: { spacing: { line: 312 } },
    }},
  },
  sections: [
    // 封面(独立节,无页码)
    { properties: { page: { margin: { top: 0, bottom: 0, left: 0, right: 0 } } },
      children: coverChildren },
    // 目录 + 正文(页码从 1 开始)
    { properties: { page: { margin: { top: 1440, bottom: 1440, left: 1701, right: 1417 },
        pageNumbers: { start: 1, formatType: "decimal" } } },
      footers: { default: new Footer({ children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [new TextRun({ children: [PageNumber.CURRENT], size: 18, color: "687078" })],
      })] }) },
      children: [
        new Paragraph({
          alignment: AlignmentType.CENTER, spacing: { after: 200 },
          children: [new TextRun({ text: "\u76ee\u5f55", bold: true, size: 30, color: c(P.table.headerBg), font: FONT })],
        }),
        new TableOfContents("目录", { hyperlink: true, headingStyleRange: "1-1" }),
        new Paragraph({ children: [new TextRun({ text: "", size: 10 }), new PageBreak()] }),

        h1("一、这是什么"),
        body("RimCrow 是一款 RimWorld(\u8fb9\u7f18\u4e16\u754c)\u6a21\u7ec4\u7ba1\u7406\u5668,用于扫描、排序、备份和整理游戏模组。现在它内置了 AI 助手接口(MCP Server),你不需要在软件里点来点去——直接用自然语言指挥 AI,AI 就能读取你的模组数据并替你执行操作,比如扫描模组、自动排序、保存加载顺序、给模组分组、查日志排错。"),
        body("所有操作都和桌面软件实时一致:AI 读取的是同一份数据库和游戏配置,写入的改动会立刻反映到 RimWorld 的模组配置里。"),

        h1("二、安装与配置(让 AI 认识 RimCrow)"),
        body("MCP 服务是一个独立的小程序。要让 AI 助手\u201c意识到\u201d它能操作 RimCrow,需要把这个小程序注册到你的 AI 客户端里。注册一次即可,以后 AI 每次启动都会自动连上。"),
        h2("2.1 确认服务程序存在"),
        bullet("源码版(本分支推荐,也是唯一实际验证的方式):在仓库根目录完成依赖安装后,服务入口是 backend/mcp_server.py,用 python -m backend.mcp_server 启动。下文 <项目根> 指你本机的仓库根目录绝对路径。"),
        bullet("自行构建的打包版(本分支不随附官方包,也未验证冻结产物):如果你自建产物中包含 rimcrow-mcp.exe(例如位于 <安装目录>\\rimcrow-mcp.exe),可按相同方式注册;若没有该文件请改用源码版。上游发布包不包含 MCP Server。"),
        h2("2.2 在 AI 客户端里注册"),
        body("打开 AI 客户端的\u201c设置 \u2192 MCP / 模型上下文协议 / 扩展\u201d页面,添加一个\u201c命令行(stdio)\u201d类型的服务器:"),
        makeTable(
          ["配置项", "源码版(本分支推荐)", "自行构建的打包版(若有,未验证)"],
          [
            ["名称", "RimCrow", "RimCrow"],
            ["类型", "stdio / command", "stdio / command"],
            ["命令", "<项目根>\\.venv\\Scripts\\python.exe(或 uv run python)", "<安装目录>\\rimcrow-mcp.exe"],
            ["参数", "-m backend.mcp_server", "(留空)"],
            ["工作目录", "<项目根>(替换为本机绝对路径)", "<安装目录>"],
          ]
        ),
        body("支持直接粘贴 JSON 的客户端,格式如下(源码版示例,请把 C:\\\\work\\\\RimCrow 替换为你的 <项目根>):"),
        codeBlock("{ \"mcp\": { \"servers\": { \"rimcrow\": { \"type\": \"stdio\",\n  \"command\": \"C:\\\\work\\\\RimCrow\\\\.venv\\\\Scripts\\\\python.exe\",\n  \"args\": [\"-m\", \"backend.mcp_server\"],\n  \"cwd\": \"C:\\\\work\\\\RimCrow\", \"timeoutMs\": 60000 } } } }"),
        body("要点:命令必须是绝对路径;cwd 必须是仓库根目录;源码版与自行构建的打包版不要混用(数据目录跟随服务程序所在位置)。"),
        h2("2.3 重启并验证"),
        bullet("保存配置后重启 AI 客户端(或新开对话)——MCP 工具在会话启动时加载,不重启看不到。"),
        bullet("验证:AI 工具列表出现 mcp__rimcrow__ 开头的 22 个工具,或直接问 AI\u201c你能操作 RimCrow 吗?\u201d"),
        bullet("失败排查:检查命令路径与 cwd 是否正确、客户端是否重启、服务程序能否独立运行(源码版在仓库根目录执行 uv run python -m backend.mcp_server --dry-run 会打印工具列表;自行构建的 rimcrow-mcp.exe --dry-run 同理)。"),

        h1("三、你能做什么"),
        makeTable(
          ["能力", "说明", "示例指令"],
          [
            ["查看模组", "读取全部模组、激活列表、档案信息", "\u201c看看我装了什么模组\u201d"],
            ["扫描更新", "后台扫描模组目录,刷新数据", "\u201c扫一遍模组\u201d"],
            ["自动排序", "按依赖关系自动排列加载顺序(试算,不直接保存)", "\u201c把模组按依赖排个序\u201d"],
            ["保存顺序", "把排序结果写入游戏配置 ModsConfig.xml", "\u201c就用这个顺序,保存\u201d"],
            ["分组管理", "创建/改名/删除分组,把模组归组", "\u201c把汉化包都放到\u2018汉化\u2019组\u201d"],
            ["改模组数据", "给模组加备注、标签、别名、颜色", "\u201c给 X 模组加个备注\u201d"],
            ["查日志", "分页读取系统日志,定位报错", "\u201c游戏报错了,查下日志\u201d"],
            ["切换档案", "在多个游戏档案之间切换", "\u201c切到另一个档案\u201d"],
            ["备份查看", "查看已有备份(另存由软件维护)", "\u201c看下有哪些备份\u201d"],
          ]
        ),
        body("共 22 个工具,涵盖上述能力。所有工具按\u201c只读 / 写 / 高风险\u201d分级,AI 在执行高风险操作(保存顺序、切档案、删分组)前会先征求你的确认。"),

        h1("四、快速开始(三步)"),
        h2("第 1 步:确认环境"),
        bullet("RimCrow 已安装(桌面版或打包版均可),且已配置 MCP Server。"),
        bullet("你的 AI 助手支持 MCP 工具调用,并已连接 RimCrow 的 MCP 服务(工具名以 mcp__rimcrow__ 开头)。"),
        bullet("如果 AI 里看不到 RimCrow 工具:重启 AI 客户端(或新开对话),让 MCP 服务重新连接。"),
        h2("第 2 步:把使用说明发给 AI"),
        bullet("把随附的《AI使用说明》(doc/AI使用说明.md)内容发给 AI 助手,它会自动学会怎么用这些工具。"),
        bullet("如果你的 AI 不支持直接粘贴,也可以直接对 AI 说\u201c你能操作 RimCrow 吗\u201d,它会从工具说明里自己摸索。"),
        h2("第 3 步:用大白话指挥它"),
        body("直接说你想干什么就行,不需要懂任何命令。例如:\u201c帮我扫一遍模组\u201d\u201c整理一个中世纪整合包,不要魔法\u201d\u201c看看游戏日志里有什么报错\u201d。"),

        h1("五、常用指令示例"),
        makeTable(
          ["你想做的事", "直接对 AI 说"],
          [
            ["查看模组概况", "看看我 RimWorld 装了什么模组,有多少个"],
            ["扫描模组", "扫一遍模组,有新变化告诉我"],
            ["自动排序", "帮我把激活的模组按依赖排个序"],
            ["整理整合包", "整理一个中世纪整合包,不要魔法类模组"],
            ["分组", "把中世纪相关的模组分到一个组里"],
            ["查日志", "游戏最近老报错,帮我查下日志找原因"],
            ["加备注", "给 X 模组加个备注:这是个必备框架"],
          ]
        ),
        body("提示:AI 执行会修改你游戏配置的操作前(保存加载顺序、切换档案、删除分组),一定会先跟你确认。你也可以要求它\u201c先只给我看方案,别保存\u201d。"),

        h1("六、常见问题"),
        h2("1. AI 里看不到 RimCrow 工具"),
        body("工具列表在会话启动时加载。重启 AI 客户端或新开一个对话;仍不行,检查 MCP 服务配置是否正确(见配套《AI使用说明》)。"),
        h2("2. 提示\u201c锁定模式\u201d或\u201c管理器未初始化\u201d"),
        body("说明当前游戏档案还没配置好游戏路径。先在 RimCrow 桌面软件里配置游戏安装路径和用户数据路径,再让 AI 重试;或者让 AI 用\u201c切换档案\u201d功能刷新。"),
        h2("3. 我改了数据,AI 那边还是旧的"),
        body("让 AI 重新读取一次(比如重新 list_mods);如果是档案配置变化,让 AI 先切换档案再读取。"),
        h2("4. 担心 AI 误操作"),
        body("高风险操作(保存顺序、切档案、删分组)AI 会先确认。你还可以只让它\u201c先给方案\u201d,确认满意后再执行。"),

        h1("附录:AI 使用说明在哪"),
        body("面向 AI 的完整操作手册位于 RimCrow 项目目录:doc/AI使用说明.md。里面包含全部 22 个工具的参数说明、调用约定、推荐工作流和注意事项,内容自包含——直接整份发给 AI 即可使用。"),
        body("本文档与《AI使用说明》配套:本文档面向人,AI 说明面向 AI。"),
      ],
    },
  ],
});

Packer.toBuffer(doc).then((buf) => {
  const outPath = path.join(__dirname, "..", "用户使用说明.docx");
  fs.writeFileSync(outPath, buf);
  console.log("生成完成: doc/用户使用说明.docx");
});

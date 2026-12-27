/*
 * phigros-core.js —— 浏览器端 Phigros 存档解析 / 分析 / 推荐 核心逻辑
 *
 * 与 Python 版本（phigros_analyzer/）使用同一套公式与文案：
 *   存档 zip（AES-256-CBC 加密条目）→ 解密 → 解压 → gameRecord 二进制 → 成绩条目
 *   → RKS / B19 → 六维画像、优势与短板 → 练习推荐
 *
 * 同时兼容浏览器（window.PhigrosCore）与 Node.js（module.exports），便于测试。
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.PhigrosCore = factory();
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // ---------------------------------------------------------------------
  // 常量
  // ---------------------------------------------------------------------
  var PHIGROS_KEY_B64 = "6Jaa0qVAJZuXkZCLiOa/Ax5tIZVu+taKUN1V1nqwkks=";
  var PHIGROS_IV_B64 = "Kk/wisgNYwcAV8WVGMgyUw==";
  var DIFF_LABELS = ["EZ", "HD", "IN", "AT"];
  var BAND_DEFS = [
    ["≤10", 0.0, 10.0], ["10–12", 10.0, 12.0], ["12–13", 12.0, 13.0], ["13–14", 13.0, 14.0],
    ["14–15", 14.0, 15.0], ["15–16", 15.0, 16.0], ["16+", 16.0, 99.0]
  ];
  var CATEGORY_NAMES = {
    near_phi: "收歌·冲φ",
    push_played: "推分·已玩谱面",
    pool_fill: "补池·同水平新曲",
    fix_weak: "补齐·低于自身水平",
    advance: "越级·高难挑战"
  };
  var WEAK_BONUS = {
    precision: { near_phi: 0.004, push_played: 0.003 },
    fc_phi: { near_phi: 0.006, push_played: 0.002 },
    breadth: { pool_fill: 0.005, advance: 0.002 },
    consistency: { fix_weak: 0.005 },
    peak: { push_played: 0.002, advance: 0.003 },
    push: { advance: 0.005, pool_fill: 0.001 }
  };
  var BASE_BONUS = { near_phi: 0.003, push_played: 0.001, pool_fill: 0.0015, fix_weak: 0.0, advance: 0.0 };
  var PERSONA_RULES = [
    [["precision", "fc_phi"], "准度收歌型", "准确率与收歌能力都很扎实，适合稳扎稳打地扩大战果。"],
    [["breadth", "fc_phi"], "广度收歌型", "打的歌多、收得也稳，曲池深厚，继续保持就能自然涨分。"],
    [["breadth", "precision"], "均衡探索型", "既有一定的准确率，也愿意多打新曲，属于发展均衡的玩家。"],
    [["peak", "precision"], "绝活爆发型", "有一手准确的拿手曲，上限突出，可以带动整体成绩。"],
    [["push", "precision"], "高难推进型", "敢打高难谱面且准度在线，正在不断抬高自己的难度上限。"],
    [["consistency", "fc_phi"], "稳健收歌型", "发挥稳定、上手就能收歌，下限很高。"],
    [["consistency", "precision"], "稳定准度型", "状态稳定、准确率扎实，属于发挥型玩家。"],
    [["breadth"], "广度探索型", "曲池很宽，愿意尝试大量谱面，下一步可以挑重点曲子精进。"],
    [["push"], "高难突破型", "愿意挑战高难谱面，正在拓展难度上限。"],
    [["peak"], "绝活爆发型", "有突出的拿手谱面，上限高于平均水平。"],
    [["fc_phi"], "收歌稳健型", "擅长把上手的谱面收成 FC/φ。"],
    [["precision"], "准度见长型", "准确率是你的强项。"],
    [["consistency"], "稳定发挥型", "同难度下发挥稳定，下限高。"]
  ];

  // ---------------------------------------------------------------------
  // 基础工具
  // ---------------------------------------------------------------------
  function clamp(v, lo, hi) {
    if (lo === undefined) lo = 0.0;
    if (hi === undefined) hi = 100.0;
    return Math.max(lo, Math.min(hi, v));
  }
  function mean(arr) {
    if (!arr.length) return 0.0;
    var s = 0;
    for (var i = 0; i < arr.length; i++) s += arr[i];
    return s / arr.length;
  }
  function toFixedSafe(v, n) { return Number(v).toFixed(n); }

  function b64ToBytes(b64) {
    var bin = atob(b64);
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  // ---------------------------------------------------------------------
  // AES-256-CBC 解密（WebCrypto）
  // ---------------------------------------------------------------------
  var _keyPromise = null;
  function getKey() {
    if (!_keyPromise) {
      _keyPromise = crypto.subtle.importKey("raw", b64ToBytes(PHIGROS_KEY_B64), { name: "AES-CBC" }, false, ["decrypt"]);
    }
    return _keyPromise;
  }
  async function decryptEntry(raw) {
    if (raw.length < 2) throw new Error("存档条目太短");
    var version = raw[0];
    var key = await getKey();
    var plain;
    try {
      plain = await crypto.subtle.decrypt({ name: "AES-CBC", iv: b64ToBytes(PHIGROS_IV_B64) }, key, raw.subarray(1));
    } catch (e) {
      throw new Error("存档解密失败（数据损坏或不是 Phigros 备份）");
    }
    return { version: version, plain: new Uint8Array(plain) };
  }

  // ---------------------------------------------------------------------
  // ZIP 读取（只支持 stored / deflate，够读取游戏存档）
  // ---------------------------------------------------------------------
  async function inflateRaw(data) {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("当前浏览器不支持解压（请使用较新的 Chrome / Edge / Safari 16.4+）");
    }
    var ds = new DecompressionStream("deflate-raw");
    var stream = new Blob([data]).stream().pipeThrough(ds);
    var buf = await new Response(stream).arrayBuffer();
    return new Uint8Array(buf);
  }

  async function unzip(bytes) {
    var dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    var eocd = -1;
    var minPos = Math.max(0, bytes.length - 22 - 65535);
    for (var i = bytes.length - 22; i >= minPos; i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error("不是有效的 zip 文件");
    var count = dv.getUint16(eocd + 10, true);
    var off = dv.getUint32(eocd + 16, true);
    var decoder = new TextDecoder("utf-8");
    var out = {};
    for (var n = 0; n < count; n++) {
      if (dv.getUint32(off, true) !== 0x02014b50) throw new Error("zip 目录损坏");
      var method = dv.getUint16(off + 10, true);
      var csize = dv.getUint32(off + 20, true);
      var nameLen = dv.getUint16(off + 28, true);
      var extraLen = dv.getUint16(off + 30, true);
      var commentLen = dv.getUint16(off + 32, true);
      var localOff = dv.getUint32(off + 42, true);
      var name = decoder.decode(bytes.subarray(off + 46, off + 46 + nameLen));
      off += 46 + nameLen + extraLen + commentLen;
      if (dv.getUint32(localOff, true) !== 0x04034b50) throw new Error("zip 本地文件头损坏");
      var lNameLen = dv.getUint16(localOff + 26, true);
      var lExtraLen = dv.getUint16(localOff + 28, true);
      var dataStart = localOff + 30 + lNameLen + lExtraLen;
      var comp = bytes.subarray(dataStart, dataStart + csize);
      if (method === 0) out[name] = comp.slice();
      else if (method === 8) out[name] = await inflateRaw(comp);
      else throw new Error("不支持的 zip 压缩方式：" + method);
    }
    return out;
  }
  function findEntry(names, target) {
    for (var i = 0; i < names.length; i++) {
      var n = names[i];
      if (n === target || n.slice(n.lastIndexOf("/") + 1) === target) return n;
    }
    return null;
  }

  // ---------------------------------------------------------------------
  // gameRecord 二进制解析
  // ---------------------------------------------------------------------
  function BinaryReader(bytes) {
    this.b = bytes;
    this.pos = 0;
  }
  BinaryReader.prototype = {
    read: function (n) {
      if (this.pos + n > this.b.length) throw new Error("gameRecord 数据提前结束");
      var out = this.b.subarray(this.pos, this.pos + n);
      this.pos += n;
      return out;
    },
    byte: function () { return this.read(1)[0]; },
    uint32: function () {
      var v = this.read(4);
      return (v[0] | (v[1] << 8) | (v[2] << 16) | (v[3] << 24)) >>> 0;
    },
    float32: function () {
      var v = this.read(4);
      var dv = new DataView(v.buffer, v.byteOffset, 4);
      return dv.getFloat32(0, true);
    },
    varshort: function () {
      var first = this.byte();
      if (first & 0x80) {
        var second = this.byte();
        return (first & 0x7F) + (second << 7);
      }
      return first;
    },
    string: function () {
      var len = this.varshort();
      if (!len) return "";
      return new TextDecoder("utf-8").decode(this.read(len));
    }
  };

  function stripSuffix(key) {
    return String(key).trim().replace(/\.\d+$/, "");
  }

  function parseGameRecord(plain) {
    var reader = new BinaryReader(plain);
    var count = reader.varshort();
    if (count > 20000) throw new Error("gameRecord 记录数异常");
    var records = [];
    for (var n = 0; n < count; n++) {
      var key = reader.string();
      var bodyLen = reader.byte();
      var bodyStart = reader.pos;
      var bodyEnd = Math.min(plain.length, bodyStart + bodyLen);
      var existMask = reader.byte();
      var fcMask = reader.byte();
      var levels = [null, null, null, null];
      for (var d = 0; d < 4; d++) {
        if (!(existMask & (1 << d))) continue;
        if (reader.pos + 8 > bodyEnd) { levels = [null, null, null, null]; break; }
        var score = reader.uint32();
        var acc = reader.float32();
        levels[d] = { score: score, acc: acc };
      }
      reader.pos = bodyEnd;
      records.push({ key: key, songId: stripSuffix(key), levels: levels, fcMask: fcMask, existMask: existMask });
    }
    return records;
  }

  // 解析整个云存档 zip 字节 → { records, user, versions }
  async function parseSaveZip(zipBytes) {
    var files = await unzip(zipBytes);
    var names = Object.keys(files);
    var recordName = findEntry(names, "gameRecord");
    if (!recordName) throw new Error("zip 里没有 gameRecord 条目，这不像是 Phigros 的备份存档");
    var rec = await decryptEntry(files[recordName]);
    var records = parseGameRecord(rec.plain);
    var user = null;
    var userName = findEntry(names, "user");
    if (userName) {
      try {
        var u = await decryptEntry(files[userName]);
        var r = new BinaryReader(u.plain);
        var flags = r.byte();
        user = { showPlayerId: !!(flags & 1), selfIntro: r.string(), avatar: r.string(), background: r.string() };
      } catch (e) { user = null; }
    }
    return { records: records, user: user };
  }

  // ---------------------------------------------------------------------
  // 曲目数据库
  // ---------------------------------------------------------------------
  function buildDb(raw) {
    var songs = raw.songs || [];
    var byId = {};
    var charts = [];
    var packageCounts = {};
    for (var i = 0; i < songs.length; i++) {
      var s = songs[i];
      s.difficulty = s.difficulty || {};
      byId[s.id] = s;
      var n = 0;
      for (var j = 0; j < DIFF_LABELS.length; j++) {
        var label = DIFF_LABELS[j];
        var c = s.difficulty[label];
        if (c !== null && c !== undefined && c !== "" && Number(c) > 0) {
          var cf = Number(c);
          charts.push({ song: s, diff: label, constant: cf });
          n++;
        }
      }
      if (n) packageCounts[s.package || "未归类"] = (packageCounts[s.package || "未归类"] || 0) + n;
    }
    return { songs: songs, byId: byId, charts: charts, packageCounts: packageCounts };
  }
  function songConstant(song, diff) {
    if (!song || !song.difficulty) return null;
    var v = song.difficulty[diff];
    return v === null || v === undefined || v === "" ? null : Number(v);
  }

  // ---------------------------------------------------------------------
  // 评分基础公式
  // ---------------------------------------------------------------------
  function chartRks(constant, acc) {
    if (constant === null || constant === undefined || acc === null || acc === undefined) return 0.0;
    if (acc < 70.0) return 0.0;
    acc = Math.min(100.0, Number(acc));
    var t = (acc - 55.0) / 45.0;
    return Number(constant) * t * t;
  }
  function ratingLabel(score, isPhi) {
    if (isPhi) return "φ";
    if (score === null || score === undefined) return "-";
    if (score >= 960000) return "V";
    if (score >= 920000) return "S";
    if (score >= 880000) return "A";
    if (score >= 820000) return "B";
    if (score >= 700000) return "C";
    return "F";
  }
  function scoreFromAccuracy(acc) {
    var a = clamp(Number(acc), 0, 100) / 100.0;
    return Math.round(900000.0 * a + 100000.0 * a * a);
  }
  function accuracyForEff(eff) {
    eff = clamp(eff, 0, 1);
    return Math.min(100.0, 55.0 + 45.0 * Math.sqrt(eff));
  }

  // ---------------------------------------------------------------------
  // 把存档记录变成成绩条目
  // ---------------------------------------------------------------------
  function entriesFromRecords(records, db) {
    var entries = [];
    for (var i = 0; i < records.length; i++) {
      var rec = records[i];
      for (var d = 0; d < 4; d++) {
        var lv = rec.levels[d];
        if (!lv) continue;
        if (lv.score <= 0 && lv.acc <= 0) continue;
        var diff = DIFF_LABELS[d];
        var song = db.byId[rec.songId] || null;
        var acc = clamp(Number(lv.acc), 0, 100);
        var score = Number(lv.score) || 0;
        var isPhi = score >= 1000000 || acc >= 99.9995;
        if (isPhi) { acc = 100.0; score = 1000000; }
        var fc = isPhi || !!(rec.fcMask & (1 << d));
        var constant = songConstant(song, diff);
        var rks = constant === null ? 0.0 : chartRks(constant, acc);
        entries.push({
          songId: song ? song.id : rec.songId,
          title: song ? song.title : rec.songId,
          composer: song ? (song.composer || "") : "",
          packageName: song ? (song.package || "未归类") : "未知曲目",
          diff: diff,
          constant: constant,
          score: score,
          acc: acc,
          fc: fc,
          isPhi: isPhi,
          rks: rks,
          eff: constant ? rks / constant : null,
          known: !!song,
          rating: ratingLabel(score, isPhi)
        });
      }
    }
    entries.sort(function (a, b) {
      if (b.rks !== a.rks) return b.rks - a.rks;
      if ((b.constant || 0) !== (a.constant || 0)) return (b.constant || 0) - (a.constant || 0);
      return a.title < b.title ? -1 : (a.title > b.title ? 1 : 0);
    });
    return entries;
  }

  // ---------------------------------------------------------------------
  // RKS / B19
  // ---------------------------------------------------------------------
  function computeB19(entries) {
    var rated = [];
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (e.constant !== null && e.constant !== undefined && e.acc >= 70.0) rated.push(e);
    }
    rated.sort(function (a, b) {
      if (b.rks !== a.rks) return b.rks - a.rks;
      if ((b.constant || 0) !== (a.constant || 0)) return (b.constant || 0) - (a.constant || 0);
      return a.title < b.title ? -1 : (a.title > b.title ? 1 : 0);
    });
    var best19 = rated.slice(0, 19);
    var bestPhi = null;
    for (var j = 0; j < rated.length; j++) {
      if (!rated[j].isPhi) continue;
      if (!bestPhi || rated[j].rks > bestPhi.rks ||
          (rated[j].rks === bestPhi.rks && (rated[j].constant || 0) > (bestPhi.constant || 0))) {
        bestPhi = rated[j];
      }
    }
    var sum = 0;
    for (var k = 0; k < best19.length; k++) sum += best19[k].rks;
    var phiRks = bestPhi ? bestPhi.rks : 0.0;
    return {
      rks: (sum + phiRks) / 20.0,
      best19: best19,
      bestPhi: bestPhi,
      cutoff: best19.length >= 19 ? best19[18].rks : 0.0,
      phiRks: phiRks,
      best19Sum: sum
    };
  }

  function linfit(xs, ys) {
    var n = xs.length;
    var mx = 0, my = 0, i;
    for (i = 0; i < n; i++) { mx += xs[i]; my += ys[i]; }
    mx /= n; my /= n;
    var sxx = 0, sxy = 0;
    for (i = 0; i < n; i++) {
      sxx += (xs[i] - mx) * (xs[i] - mx);
      sxy += (xs[i] - mx) * (ys[i] - my);
    }
    if (sxx === 0) return [my, 0.0];
    var b = sxy / sxx;
    return [my - b * mx, b];
  }

  function bandOf(c) {
    for (var i = 0; i < BAND_DEFS.length; i++) {
      if (c <= BAND_DEFS[i][2]) return i;
    }
    return BAND_DEFS.length - 1;
  }

  // ---------------------------------------------------------------------
  // 六维画像
  // ---------------------------------------------------------------------
  function computeDimensions(entries, b19, db) {
    var R = b19.rks;
    var rated = [];
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (e.constant !== null && e.constant !== undefined && e.acc >= 70.0) rated.push(e);
    }
    if (!rated.length) return [];
    rated.sort(function (a, b) {
      if (b.rks !== a.rks) return b.rks - a.rks;
      if ((b.constant || 0) !== (a.constant || 0)) return (b.constant || 0) - (a.constant || 0);
      return a.title < b.title ? -1 : (a.title > b.title ? 1 : 0);
    });
    var dims = [];
    var top, p, accP, score, zone, fcCount, phiCount, fcRate;
    var playedInPool, coverage, poolSize;

    // 1. 准度
    top = rated.slice(0, 20);
    p = mean(top.map(function (e) { return e.eff || 0; }));
    accP = accuracyForEff(p);
    score = clamp((p - 0.84) / 0.14 * 100.0);
    dims.push({
      key: "precision", name: "准度", score: score,
      raw: "前 " + top.length + " 曲平均达成率 " + toFixedSafe(p * 100, 1) + "%（约合准确率 " + toFixedSafe(accP, 2) + "%）",
      strength: "前 " + top.length + " 曲平均达成率 " + toFixedSafe(p * 100, 1) + "%（约合准确率 " + toFixedSafe(accP, 2) + "%），主力难度上的准确率很扎实，离 FC、φ 都不远，继续推难度有底气。",
      weakness: "前 " + top.length + " 曲平均达成率只有 " + toFixedSafe(p * 100, 1) + "%（约合准确率 " + toFixedSafe(accP, 2) + "%），准确率是当前的主要瓶颈：同定数下准确率每提高 1%，单曲 RKS 大约能涨 0.2~0.4。",
      tip: "先别急着加难度：挑定数在当前 RKS 附近的谱面，把目标定为达成率稳定 92%（约 98.5%）以上。"
    });

    // 2. 收歌力
    zone = rated.filter(function (e) { return (e.constant || 0) >= R - 1.0 && (e.constant || 0) <= R + 1.0; });
    if (zone.length < 5) zone = rated.filter(function (e) { return (e.constant || 0) >= R - 2.0 && (e.constant || 0) <= R + 1.5; });
    if (zone.length < 3) zone = rated;
    fcCount = zone.filter(function (e) { return e.fc || e.isPhi; }).length;
    phiCount = zone.filter(function (e) { return e.isPhi; }).length;
    fcRate = zone.length ? fcCount / zone.length : 0.0;
    score = clamp((fcRate - 0.15) / 0.70 * 100.0);
    dims.push({
      key: "fc_phi", name: "收歌力", score: score,
      raw: "主力区间 " + zone.length + " 个谱面中 FC/φ 占 " + toFixedSafe(fcRate * 100, 0) + "%（FC " + fcCount + "，其中 φ " + phiCount + "）",
      strength: "主力难度区间（约 " + toFixedSafe(Math.max(0.0, R - 1), 1) + " ~ " + toFixedSafe(R + 1, 1) + "）里 FC/φ 比例达到 " + toFixedSafe(fcRate * 100, 0) + "%，上手过的谱面能稳稳收下，收歌能力是拿分的基本盘。",
      weakness: "主力难度区间里 FC/φ 比例只有 " + toFixedSafe(fcRate * 100, 0) + "%，不少谱面准确率已经接近 FC 却迟迟没收，这里是短期内最容易涨 RKS 的地方。",
      tip: "把达成率 98.5% 以上但还没 FC 的谱面单独列一个歌单，每天开打前当热身逐个收掉。"
    });

    // 3. 广度
    poolSize = 0;
    playedInPool = {};
    for (var ci = 0; ci < db.charts.length; ci++) {
      if (db.charts[ci].constant >= R - 1.0) poolSize++;
    }
    for (var ri = 0; ri < rated.length; ri++) {
      var re = rated[ri];
      if ((re.constant || 0) >= R - 1.0) playedInPool[re.songId + "|" + re.diff] = true;
    }
    var playedPoolCount = Object.keys(playedInPool).length;
    coverage = poolSize ? playedPoolCount / poolSize : 0.0;
    score = clamp(Math.pow(coverage / 0.45, 0.6) * 100.0);
    dims.push({
      key: "breadth", name: "广度", score: score,
      raw: "可上分曲池（定数 ≥ " + toFixedSafe(R - 1, 1) + "）已游玩 " + playedPoolCount + "/" + poolSize + "（" + toFixedSafe(coverage * 100, 0) + "%）",
      strength: "定数 " + toFixedSafe(R - 1, 1) + " 以上的可上分曲池已经游玩了 " + toFixedSafe(coverage * 100, 0) + "%，可选的上分曲很多，不愁没歌打。",
      weakness: "定数 " + toFixedSafe(R - 1, 1) + " 以上的谱面只游玩了 " + toFixedSafe(coverage * 100, 0) + "%（" + playedPoolCount + "/" + poolSize + "），曲池偏窄：很多定数正合适、还没碰过的曲子都是现成的分数。",
      tip: "从「未游玩的可上分曲池」里按定数从低到高挑歌，先保证每首都打出一次有效成绩。"
    });

    // 4. 稳定性
    var inRange = [];
    for (var fi = 0; fi < rated.length; fi++) {
      var fe = rated[fi];
      if ((fe.constant || 0) >= R - 2.0 && (fe.constant || 0) <= R + 1.0) inRange.push([fe.constant || 0, fe.eff || 0]);
    }
    var fitData = inRange.filter(function (it) { return accuracyForEff(it[1]) >= 85.0; });
    if (fitData.length < 6) fitData = inRange;
    if (fitData.length < 3) fitData = rated.map(function (e) { return [e.constant || 0, e.eff || 0]; });
    var sigma = 0.0;
    if (fitData.length >= 3) {
      var xs = fitData.map(function (it) { return it[0]; });
      var ys = fitData.map(function (it) { return it[1]; });
      var ab = linfit(xs, ys);
      var ss = 0;
      for (var fi2 = 0; fi2 < fitData.length; fi2++) {
        var res = fitData[fi2][1] - (ab[0] + ab[1] * fitData[fi2][0]);
        ss += res * res;
      }
      sigma = Math.sqrt(ss / fitData.length);
    }
    score = clamp((0.050 - sigma) / 0.040 * 100.0);
    dims.push({
      key: "consistency", name: "稳定性", score: score,
      raw: "主力区间 " + fitData.length + " 个谱面的达成率波动 σ = " + toFixedSafe(sigma * 100, 1) + "%（越小越稳）",
      strength: "相近定数的谱面发挥很稳定（波动只有 " + toFixedSafe(sigma * 100, 1) + "%），水平下限高，比赛或状态不好时也不容易翻车。",
      weakness: "相近定数的谱面起伏偏大（波动 " + toFixedSafe(sigma * 100, 1) + "%），有的超常发挥、有的明显失手，说明会打的歌和不会打的歌差距很大。",
      tip: "把明显低于自己平均水平（见练习推荐里的「补齐短板」）的谱面重新练一遍，抬高下限。"
    });

    // 5. 上限
    var topEntry = rated[0];
    var gap = topEntry.rks - R;
    score = clamp(gap / 0.80 * 100.0);
    var gapStr = (gap >= 0 ? "+" : "") + toFixedSafe(gap, 2);
    dims.push({
      key: "peak", name: "上限", score: score,
      raw: "最强单曲 " + topEntry.title + " [" + topEntry.diff + "] 单曲 RKS " + toFixedSafe(topEntry.rks, 2) + "，比总 RKS 高 " + gapStr,
      strength: "有拿得出手的绝活谱面——《" + topEntry.title + "》[" + topEntry.diff + "] 单曲 RKS " + toFixedSafe(topEntry.rks, 2) + "，比总 RKS 还高 " + toFixedSafe(gap, 2) + "，说明你的上限不止现在的水平。",
      weakness: "最强单曲（" + topEntry.title + " [" + topEntry.diff + "]）只比总 RKS 高 " + toFixedSafe(gap, 2) + "，缺少能一枝独秀的「绝活」——B19 里成绩比较平均。",
      tip: "找一首自己喜欢的、定数略高于当前水平的曲子集中练，把它磨成能带动整体 RKS 的招牌曲。"
    });

    // 6. 越级力
    var above = rated.filter(function (e) { return (e.constant || 0) > R + 0.4; });
    var effAbove = 0.0, accAbove = 0.0, nAbove = 0;
    if (above.length) {
      effAbove = mean(above.map(function (e) { return e.eff || 0; }));
      accAbove = accuracyForEff(effAbove);
      nAbove = above.length;
    }
    score = above.length ? clamp((effAbove - 0.60) / 0.28 * 100.0) : 0.0;
    dims.push({
      key: "push", name: "越级力", score: score,
      raw: above.length
        ? "高于当前 RKS 0.5 以上的 " + nAbove + " 个谱面，平均达成率 " + toFixedSafe(effAbove * 100, 0) + "%（约合准确率 " + toFixedSafe(accAbove, 1) + "%）"
        : "几乎没有挑战高于当前 RKS 0.5 以上的谱面",
      strength: "高于当前 RKS 的 " + nAbove + " 个谱面平均达成率仍有 " + toFixedSafe(effAbove * 100, 0) + "%（约合准确率 " + toFixedSafe(accAbove, 1) + "%），越级打歌也能稳住，高难适应力强。",
      weakness: !above.length
        ? "几乎没有去碰高于当前 RKS 0.5 以上的谱面，一直待在舒适区里。"
        : "高于当前 RKS 的 " + nAbove + " 个谱面平均达成率只有 " + toFixedSafe(effAbove * 100, 0) + "%（约合准确率 " + toFixedSafe(accAbove, 1) + "%），越级时会明显吃力。",
      tip: "每周挑 1~2 首定数比当前 RKS 高 0.5~1.0 的曲子「越级」练习，目标先把准确率打到 88% 以上。"
    });
    return dims;
  }

  // ---------------------------------------------------------------------
  // 分段 / 曲包统计
  // ---------------------------------------------------------------------
  function computeBands(entries, db) {
    var rated = entries.filter(function (e) { return e.constant !== null && e.constant !== undefined && e.acc >= 70.0; });
    var totals = BAND_DEFS.map(function () { return 0; });
    for (var i = 0; i < db.charts.length; i++) totals[bandOf(db.charts[i].constant)]++;
    var groups = BAND_DEFS.map(function () { return []; });
    for (var j = 0; j < rated.length; j++) groups[bandOf(rated[j].constant || 0)].push(rated[j]);
    return BAND_DEFS.map(function (def, idx) {
      var g = groups[idx];
      return {
        label: def[0], total: totals[idx], played: g.length,
        fc: g.filter(function (e) { return e.fc || e.isPhi; }).length,
        phi: g.filter(function (e) { return e.isPhi; }).length,
        avg_acc: g.length ? mean(g.map(function (e) { return e.acc; })) : 0.0,
        avg_eff: g.length ? mean(g.map(function (e) { return e.eff || 0; })) : null,
        best_rks: g.length ? Math.max.apply(null, g.map(function (e) { return e.rks; })) : 0.0
      };
    });
  }

  function computePackages(entries, db, rks) {
    var totals = db.packageCounts;
    var groups = {};
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (e.known && e.constant !== null && e.constant !== undefined && e.acc >= 70.0) {
        (groups[e.packageName] = groups[e.packageName] || []).push(e);
      }
    }
    var stats = Object.keys(groups).map(function (name) {
      var g = groups[name];
      var avgRks = mean(g.map(function (e) { return e.rks; }));
      return {
        name: name, played: g.length, total: totals[name] || g.length,
        avg_rks: avgRks,
        avg_eff: mean(g.map(function (e) { return e.eff || 0; })),
        avg_acc: mean(g.map(function (e) { return e.acc; })),
        avg_const: mean(g.map(function (e) { return e.constant || 0; })),
        fc: g.filter(function (e) { return e.fc || e.isPhi; }).length,
        phi: g.filter(function (e) { return e.isPhi; }).length,
        best_rks: Math.max.apply(null, g.map(function (e) { return e.rks; })),
        delta: avgRks - rks
      };
    });
    stats.sort(function (a, b) {
      if (b.avg_rks !== a.avg_rks) return b.avg_rks - a.avg_rks;
      if (b.played !== a.played) return b.played - a.played;
      return a.name < b.name ? -1 : (a.name > b.name ? 1 : 0);
    });
    return stats;
  }

  // ---------------------------------------------------------------------
  // 练习推荐
  // ---------------------------------------------------------------------
  function fitCurve(entries, rks) {
    var rated = entries.filter(function (e) { return e.constant !== null && e.constant !== undefined && e.acc >= 70.0; });
    var data = rated.filter(function (e) { return (e.constant || 0) >= rks - 3.0; }).map(function (e) { return [e.constant, e.eff || 0]; });
    if (data.length < 6) data = rated.map(function (e) { return [e.constant, e.eff || 0]; });
    var slope, intercept, sigma;
    if (data.length >= 3) {
      var ab = linfit(data.map(function (d) { return d[0]; }), data.map(function (d) { return d[1]; }));
      intercept = ab[0]; slope = ab[1];
      if (slope > 0) {
        slope = 0.0;
        intercept = mean(data.map(function (d) { return d[1]; }));
      }
      var ss = 0;
      for (var i = 0; i < data.length; i++) {
        var res = data[i][1] - (intercept + slope * data[i][0]);
        ss += res * res;
      }
      sigma = Math.sqrt(ss / data.length);
      return {
        slope: slope, intercept: intercept, sigma: sigma, n: data.length, fallback: false,
        predict: function (c) { return Math.max(0.15, Math.min(0.985, intercept + slope * c)); },
        uplift: Math.max(0.03, Math.min(0.075, 0.75 * sigma + 0.025))
      };
    }
    var anchor = rks > 0 ? rks : 8.0;
    var fl = 0.90 + 0.045 * anchor;
    return {
      slope: -0.045, intercept: fl, sigma: 0.05, n: data.length, fallback: true,
      predict: function (c) { return Math.max(0.15, Math.min(0.985, fl - 0.045 * c)); },
      uplift: Math.max(0.03, Math.min(0.075, 0.75 * 0.05 + 0.025))
    };
  }

  function overrideEntry(song, diff, c, acc, fc) {
    acc = Math.round(Math.min(100.0, Math.max(0.0, acc)) * 100) / 100;
    var isPhi = acc >= 100.0;
    var score = isPhi ? 1000000 : scoreFromAccuracy(acc);
    var rks = chartRks(c, acc);
    return {
      songId: song.id, title: song.title, composer: song.composer || "", packageName: song.package || "未归类",
      diff: diff, constant: c, score: score, acc: acc, fc: !!(fc || isPhi), isPhi: isPhi, rks: rks,
      eff: rks / c, known: true, rating: ratingLabel(score, isPhi)
    };
  }

  function simulateGain(entries, baseRks, override) {
    var next = [];
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (e.songId === override.songId && e.diff === override.diff) continue;
      next.push(e);
    }
    next.push(override);
    var newRks = computeB19(next).rks;
    return Math.max(0.0, newRks - baseRks);
  }

  function recommendAll(analysis, db) {
    var entries = analysis.entries;
    var b19 = analysis.b19;
    var R = b19.rks;
    if (R <= 0 || !b19.best19.length) return [];
    var model = fitCurve(entries, R);
    var uplift = model.uplift;
    var current = {};
    for (var i = 0; i < entries.length; i++) current[entries[i].songId + "|" + entries[i].diff] = entries[i];

    var bonusFor = {};
    Object.keys(BASE_BONUS).forEach(function (k) { bonusFor[k] = BASE_BONUS[k]; });
    analysis.weaknesses.forEach(function (d) {
      var b = WEAK_BONUS[d.key] || {};
      Object.keys(b).forEach(function (cat) { bonusFor[cat] = (bonusFor[cat] || 0) + b[cat]; });
    });

    var out = {};
    function add(rec) {
      var key = rec.songId + "|" + rec.diff;
      var old = out[key];
      if (!old || rec.gain > old.gain || (rec.gain === old.gain && rec.priority > old.priority)) out[key] = rec;
    }
    function baseOf(song, diff, c, entry, played) {
      return {
        songId: song.id, title: song.title, composer: song.composer || "", packageName: song.package || "未归类",
        diff: diff, constant: c,
        current_acc: entry ? entry.acc : null, current_score: entry ? entry.score : null,
        current_rating: entry ? entry.rating : "未游玩",
        current_rks: played ? entry.rks : 0.0
      };
    }
    function mk(category, base, targetAcc, targetLabel, targetRks, gain, reason) {
      var rec = base;
      rec.category = category;
      rec.categoryName = CATEGORY_NAMES[category];
      rec.target_acc = targetAcc; rec.target_label = targetLabel; rec.target_rks = targetRks;
      rec.gain = gain; rec.reason = reason;
      rec.priority = gain + (bonusFor[category] || 0.0);
      return rec;
    }

    for (var ci = 0; ci < db.charts.length; ci++) {
      var chart = db.charts[ci];
      var song = chart.song, diff = chart.diff, c = chart.constant;
      var entry = current[song.id + "|" + diff] || null;
      var played = !!(entry && entry.acc >= 70.0);
      var isPhi = !!(entry && entry.isPhi);
      var curEff = played ? (entry.eff || 0) : null;
      var base = baseOf(song, diff, c, entry, played);
      var upliftFactor = Math.max(0.30, 1.0 - 0.35 * Math.max(0.0, c - R));
      var targetEff, targetAcc, gain, reason, rec, normEff, normAcc;

      // 1. 收歌·冲 φ
      if (played && !isPhi && curEff >= 0.945) {
        var ov = overrideEntry(song, diff, c, 100.0, true);
        gain = simulateGain(entries, R, ov);
        var fcNote = entry && entry.fc ? "" : "，且尚未 FC";
        reason = "达成率 " + toFixedSafe(curEff * 100, 1) + "%（准确率 " + toFixedSafe(entry.acc, 2) + "%）" + fcNote +
          "，距 φ 只差 " + toFixedSafe(100.0 - entry.acc, 2) + "%";
        reason += gain > 0 ? "；收下 φ 可 +" + toFixedSafe(gain, 3) + " RKS" : "；收下可稳固曲池，但暂时挤不进 B19";
        add(mk("near_phi", base, 100.0, "推至 φ（100%）", c, gain, reason));
      }

      // 2. 推分·已玩谱面
      if (played && !isPhi && curEff < 0.945 && c <= R + 1.0) {
        targetEff = Math.min(0.999, model.predict(c) + uplift * upliftFactor);
        if (targetEff >= curEff + 0.015) {
          targetAcc = accuracyForEff(targetEff);
          ov = overrideEntry(song, diff, c, targetAcc, entry.fc);
          gain = simulateGain(entries, R, ov);
          normAcc = accuracyForEff(model.predict(c));
          var gapAcc = normAcc - entry.acc;
          if (gapAcc > 2.0) {
            reason = "当前准确率 " + toFixedSafe(entry.acc, 2) + "%，比你的同定数平均水平（约 " + toFixedSafe(normAcc, 1) + "%）低 " +
              toFixedSafe(gapAcc, 1) + "%；打回 " + toFixedSafe(targetAcc, 1) + "% 预计 +" + toFixedSafe(gain, 3) + " RKS";
          } else {
            reason = "当前准确率 " + toFixedSafe(entry.acc, 2) + "%；发挥好一些可到 " + toFixedSafe(targetAcc, 1) + "%，预计 +" +
              toFixedSafe(gain, 3) + " RKS";
          }
          add(mk("push_played", base, targetAcc, "推至 " + toFixedSafe(targetAcc, 1) + "%", c * targetEff, gain, reason));
        }
      }

      // 3. 补齐·低于自身水平
      if (played && !isPhi) {
        var pred = model.predict(c);
        if (curEff <= pred - 0.05 && c >= R - 2.0 && c <= R + 0.6) {
          targetEff = Math.min(0.985, Math.max(pred, curEff + 0.02));
          targetAcc = accuracyForEff(targetEff);
          ov = overrideEntry(song, diff, c, targetAcc, entry.fc);
          gain = simulateGain(entries, R, ov);
          var predAcc = accuracyForEff(pred);
          reason = "准确率 " + toFixedSafe(entry.acc, 2) + "%，比你的同定数平均水平（约 " + toFixedSafe(predAcc, 1) + "%）低 " +
            toFixedSafe(predAcc - entry.acc, 1) + "%，属于明显偏科/苦手谱面";
          if (gain > 0) reason += "；打回平均可 +" + toFixedSafe(gain, 3) + " RKS";
          add(mk("fix_weak", base, targetAcc, "回到个人平均水平 " + toFixedSafe(targetAcc, 1) + "%", c * targetEff, gain, reason));
        }
      }

      // 4/5. 未游玩：补池 / 越级
      if (!played) {
        if (c >= R - 1.0 && c <= R + 0.8) {
          targetEff = Math.min(0.985, model.predict(c) + uplift * upliftFactor);
          targetAcc = accuracyForEff(targetEff);
          if (targetAcc >= 80.0) {
            ov = overrideEntry(song, diff, c, targetAcc, false);
            gain = simulateGain(entries, R, ov);
            reason = "尚未游玩；按你的水平预计可打出约 " + toFixedSafe(targetAcc, 1) + "%，单曲 RKS 约 " + toFixedSafe(c * targetEff, 2);
            if (gain > 0) reason += "，若能发挥到 " + toFixedSafe(targetAcc, 1) + "% 可 +" + toFixedSafe(gain, 3) + " RKS";
            else reason += "（略低于 B19 门槛，适合当作热身/收歌）";
            add(mk("pool_fill", base, targetAcc, "首通目标 " + toFixedSafe(targetAcc, 1) + "%", c * targetEff, gain, reason));
          }
        } else if (c > R + 0.8 && c <= R + 1.8) {
          normEff = Math.min(0.985, model.predict(c));
          normAcc = accuracyForEff(normEff);
          if (normAcc >= 70.0) {
            ov = overrideEntry(song, diff, c, normAcc, false);
            gain = simulateGain(entries, R, ov);
            var sign = (c - R >= 0 ? "+" : "") + toFixedSafe(c - R, 1);
            reason = "越级挑战（定数高于当前 RKS " + sign + "）；按你的水平预计能打到约 " + toFixedSafe(normAcc, 1) + "%";
            if (gain > 0) reason += "，达到可 +" + toFixedSafe(gain, 3) + " RKS";
            add(mk("advance", base, normAcc, "越级练习，目标 " + toFixedSafe(normAcc, 1) + "%", c * normEff, gain, reason));
          }
        }
      }
    }

    var recs = Object.keys(out).map(function (k) { return out[k]; });
    recs.sort(function (a, b) {
      if (b.priority !== a.priority) return b.priority - a.priority;
      if (b.gain !== a.gain) return b.gain - a.gain;
      if (b.constant !== a.constant) return b.constant - a.constant;
      return a.title < b.title ? -1 : (a.title > b.title ? 1 : 0);
    });
    for (var r = 0; r < recs.length; r++) recs[r].rank = r + 1;
    return recs;
  }

  // ---------------------------------------------------------------------
  // 主入口：分析 + 推荐 → 与服务器 _build_summary 相同结构的摘要
  // ---------------------------------------------------------------------
  function analyzeEntries(entries, db, playerName) {
    var b19 = computeB19(entries);
    var rated = entries.filter(function (e) { return e.constant !== null && e.constant !== undefined && e.acc >= 70.0; });
    var R = b19.rks;
    var dims = computeDimensions(entries, b19, db);
    var ordered = dims.slice().sort(function (a, b) { return b.score - a.score; });
    var strengths = ordered.slice(0, 2);
    var weaknesses = ordered.slice(-2).reverse();
    var persona = "均衡发展型", personaDesc = "各项能力较为均衡，按推荐逐步积累即可。";
    var strongKeys = {};
    ordered.slice(0, 2).forEach(function (d) { strongKeys[d.key] = true; });
    for (var i = 0; i < PERSONA_RULES.length; i++) {
      var rule = PERSONA_RULES[i];
      if (rule[0].every(function (k) { return strongKeys[k]; })) {
        persona = rule[1]; personaDesc = rule[2]; break;
      }
    }
    var knownSongs = {};
    entries.forEach(function (e) { if (e.known) knownSongs[e.songId] = true; });
    var counts = {
      records: entries.length,
      known: entries.filter(function (e) { return e.known; }).length,
      played: rated.length,
      attempted: entries.filter(function (e) { return e.acc < 70.0; }).length,
      fc: entries.filter(function (e) { return (e.fc || e.isPhi) && e.acc >= 70.0; }).length,
      phi: entries.filter(function (e) { return e.isPhi && e.constant !== null && e.constant !== undefined; }).length,
      songs: Object.keys(knownSongs).length,
      charts_total: db.charts.length,
      songs_total: db.songs.length,
      max_constant: entries.length ? Math.max.apply(null, entries.map(function (e) { return e.constant || 0; })) : 0.0,
      max_constant_85: entries.length ? Math.max.apply(null, entries.map(function (e) { return e.acc >= 85.0 ? (e.constant || 0) : 0.0; })) : 0.0
    };
    var bands = computeBands(entries, db);
    var packages = computePackages(entries, db, R);
    var analysis = {
      entries: entries, db: db, b19: b19, dimensions: dims, strengths: strengths,
      weaknesses: weaknesses, persona: persona, personaDesc: personaDesc, counts: counts,
      bands: bands, packages: packages
    };
    var recs = recommendAll(analysis, db);
    analysis.recommendations = recs;

    var now = new Date();
    function p2(n) { return (n < 10 ? "0" : "") + n; }
    var generatedAt = now.getFullYear() + "-" + p2(now.getMonth() + 1) + "-" + p2(now.getDate()) + " " + p2(now.getHours()) + ":" + p2(now.getMinutes());

    var summary = {
      player_name: playerName || "Phigros 玩家",
      generated_at: generatedAt,
      source: "浏览器端 TapTap 授权导入（网页直接分析）",
      rks: Math.round(b19.rks * 1000) / 1000,
      played: counts.played, fc: counts.fc, phi: counts.phi, songs: counts.songs,
      persona: persona, persona_desc: personaDesc,
      strengths: strengths.map(function (d) { return { name: d.name, score: Math.round(d.score), text: d.strength }; }),
      weaknesses: weaknesses.map(function (d) { return { name: d.name, score: Math.round(d.score), text: d.weakness }; }),
      top_recs: recs.slice(0, 5).map(function (r) {
        return {
          rank: r.rank, title: r.title, diff: r.diff, constant: toFixedSafe(r.constant, 1),
          category: r.categoryName,
          current: r.current_acc === null ? "未游玩" : toFixedSafe(r.current_acc, 2) + "%",
          target: r.target_label, gain: Math.round(r.gain * 1000) / 1000
        };
      }),
      dimensions: dims.map(function (d) { return { key: d.key, name: d.name, score: Math.round(d.score), raw: d.raw }; }),
      b19: b19.best19.map(function (e, idx) {
        return {
          rank: idx + 1, title: e.title, diff: e.diff, constant: e.constant, acc: Math.round(e.acc * 100) / 100,
          score: e.score, rating: e.rating, rks: Math.round(e.rks * 1000) / 1000, is_phi: e.isPhi
        };
      })
    };
    return { analysis: analysis, summary: summary, recommendations: recs };
  }

  // ---------------------------------------------------------------------
  // 导出 CSV / Markdown
  // ---------------------------------------------------------------------
  var CSV_HEADERS = ["排名", "类别", "曲名", "曲师", "难度", "定数", "当前准确率(%)", "当前分数", "当前评级",
    "当前单曲RKS", "目标准确率(%)", "目标说明", "目标单曲RKS", "预计RKS提升", "推荐理由", "攻略链接"];
  function csvCell(v) {
    var s = v === null || v === undefined ? "" : String(v);
    if (/[",\n\r]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  }
  function recsToCsv(recs) {
    var lines = [CSV_HEADERS.map(csvCell).join(",")];
    for (var i = 0; i < recs.length; i++) {
      var r = recs[i];
      lines.push([
        r.rank, r.categoryName, r.title, r.composer, r.diff, toFixedSafe(r.constant, 1),
        r.current_acc === null ? "" : toFixedSafe(r.current_acc, 2),
        r.current_score === null || r.current_score === undefined ? "" : r.current_score,
        r.current_rating,
        r.current_rks ? toFixedSafe(r.current_rks, 3) : "",
        toFixedSafe(r.target_acc, 2), r.target_label, toFixedSafe(r.target_rks, 3),
        toFixedSafe(r.gain, 4), r.reason, ""
      ].map(csvCell).join(","));
    }
    return "\ufeff" + lines.join("\n") + "\n";
  }
  function recsToMarkdown(recs, summary, topN) {
    topN = topN || 10;
    var out = [];
    out.push("# Phigros 练习推荐 · " + (summary.player_name || ""));
    out.push("");
    out.push("- 生成时间：" + (summary.generated_at || ""));
    out.push("- 当前 RKS：**" + toFixedSafe(summary.rks, 3) + "**");
    if (summary.weaknesses && summary.weaknesses.length) {
      out.push("- 当前短板：" + summary.weaknesses.map(function (d) { return d.name + "（" + d.score + " 分）"; }).join("、"));
    }
    out.push("");
    out.push("## 今日推荐 Top " + Math.min(topN, recs.length));
    out.push("");
    out.push("| 排名 | 类别 | 曲名 | 难度 | 定数 | 当前 | 目标 | 预计 RKS 提升 | 推荐理由 |");
    out.push("| ---: | --- | --- | --- | ---: | --- | --- | ---: | --- |");
    recs.slice(0, topN).forEach(function (r) {
      var cur = r.current_acc === null ? "未游玩" : toFixedSafe(r.current_acc, 2) + "% " + r.current_rating;
      var gain = r.gain > 0 ? "+" + toFixedSafe(r.gain, 3) : "—";
      out.push("| " + r.rank + " | " + r.categoryName + " | " + r.title + " | " + r.diff + " | " + toFixedSafe(r.constant, 1) +
        " | " + cur + " | " + r.target_label + " | " + gain + " | " + r.reason + " |");
    });
    out.push("");
    out.push("## 分类统计");
    out.push("");
    Object.keys(CATEGORY_NAMES).forEach(function (cat) {
      var n = recs.filter(function (r) { return r.category === cat; }).length;
      if (n) out.push("- " + CATEGORY_NAMES[cat] + "：" + n + " 首");
    });
    out.push("");
    out.push("> 预计 RKS 提升是根据你自己的成绩曲线估算的练习方向参考，并非保证。");
    out.push("");
    return out.join("\n");
  }

  // ---------------------------------------------------------------------
  // MD5（LeanCloud 的 X-LC-Sign 需要；WebCrypto 不提供 MD5）
  // ---------------------------------------------------------------------
  function md5(input) {
    var bytes = typeof input === "string" ? new TextEncoder().encode(input) : input;
    var s = [7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
             5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
             4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
             6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21];
    var K = [];
    for (var ki = 0; ki < 64; ki++) K.push(Math.floor(Math.abs(Math.sin(ki + 1)) * 4294967296) | 0);
    var len = bytes.length;
    var padZero = (56 - ((len + 1) % 64) + 64) % 64;
    var total = len + 1 + padZero + 8;
    var data = new Uint8Array(total);
    data.set(bytes);
    data[len] = 0x80;
    var bitLen = len * 8;
    var lo = bitLen % 4294967296 >>> 0;
    var hi = Math.floor(bitLen / 4294967296) >>> 0;
    data[total - 8] = lo & 255;
    data[total - 7] = (lo >>> 8) & 255;
    data[total - 6] = (lo >>> 16) & 255;
    data[total - 5] = (lo >>> 24) & 255;
    data[total - 4] = hi & 255;
    data[total - 3] = (hi >>> 8) & 255;
    data[total - 2] = (hi >>> 16) & 255;
    data[total - 1] = (hi >>> 24) & 255;
    var a0 = 0x67452301, b0 = 0xefcdab89, c0 = 0x98badcfe, d0 = 0x10325476;
    var M = new Int32Array(16);
    for (var off = 0; off < total; off += 64) {
      for (var j = 0; j < 16; j++) {
        M[j] = data[off + j * 4] | (data[off + j * 4 + 1] << 8) | (data[off + j * 4 + 2] << 16) | (data[off + j * 4 + 3] << 24);
      }
      var A = a0, B = b0, C = c0, D = d0;
      for (var k = 0; k < 64; k++) {
        var F, g;
        if (k < 16) { F = (B & C) | (~B & D); g = k; }
        else if (k < 32) { F = (D & B) | (~D & C); g = (5 * k + 1) % 16; }
        else if (k < 48) { F = B ^ C ^ D; g = (3 * k + 5) % 16; }
        else { F = C ^ (B | ~D); g = (7 * k) % 16; }
        F = (F + A + K[k] + M[g]) | 0;
        A = D; D = C; C = B;
        var x = (F << s[k]) | (F >>> (32 - s[k]));
        B = (B + x) | 0;
      }
      a0 = (a0 + A) | 0; b0 = (b0 + B) | 0; c0 = (c0 + C) | 0; d0 = (d0 + D) | 0;
    }
    function word(w) { return [w & 255, (w >>> 8) & 255, (w >>> 16) & 255, (w >>> 24) & 255]; }
    return word(a0).concat(word(b0), word(c0), word(d0)).map(function (b) {
      return (b < 16 ? "0" : "") + b.toString(16);
    }).join("");
  }

  // 一步到位：zip 字节 + 曲库 → 摘要
  async function analyzeSaveZip(zipBytes, db, playerName) {
    var save = await parseSaveZip(zipBytes);
    var entries = entriesFromRecords(save.records, db);
    var res = analyzeEntries(entries, db, playerName);
    res.records = entries;
    return res;
  }

  return {
    DIFF_LABELS: DIFF_LABELS,
    CATEGORY_NAMES: CATEGORY_NAMES,
    decryptEntry: decryptEntry,
    unzip: unzip,
    parseGameRecord: parseGameRecord,
    parseSaveZip: parseSaveZip,
    buildDb: buildDb,
    entriesFromRecords: entriesFromRecords,
    computeB19: computeB19,
    analyzeEntries: analyzeEntries,
    analyzeSaveZip: analyzeSaveZip,
    recommendAll: recommendAll,
    recsToCsv: recsToCsv,
    recsToMarkdown: recsToMarkdown,
    accuracyForEff: accuracyForEff,
    chartRks: chartRks,
    scoreFromAccuracy: scoreFromAccuracy,
    md5: md5
  };
});

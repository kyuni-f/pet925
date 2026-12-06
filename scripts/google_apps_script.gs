/**
 * pet925 Google スプレッドシート双方向連携スクリプト（Google Apps Script）
 *
 * 詳しい導入手順はリポジトリの docs/GOOGLE_SHEETS_SETUP.md を参照してください。
 *
 * スクリプトプロパティ（プロジェクトの設定 → スクリプトプロパティ）に設定する項目:
 *   SYNC_TOKEN   : GitHub Secrets の GOOGLE_SHEET_SYNC_TOKEN と一致させる合言葉
 *   GITHUB_TOKEN : GitHub Fine-grained PAT（対象リポジトリの Contents: Read and write）
 *   GITHUB_REPO  : 例 kyuni-f/pet925
 *   GITHUB_BRANCH: 省略時は main
 */

const SHEET_AUTO = 'products_auto';
const SHEET_EXISTING = 'products_existing';
const SHEET_CONTROL = '操作パネル';

const AUTO_HEADERS = [
  'status', 'name', 'brand', 'tags', 'desc', 'size', 'jan',
  'img', 'amz', 'rak', 'yah', 'a8', 'label', 'promo',
  'amz_p', 'rak_p', 'yah_p', 'exclude_tags'
];

const STATUS_CHOICES = ['draft', 'ok', 'hold', 'skip'];
const CONTROL_PUSH_CELL = 'B4';
const CONTROL_PULL_CELL = 'B5';
const CONTROL_STATUS_CELL = 'B7';

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('pet925')
    .addItem('変更をサイト（GitHub）へ反映する', 'pushAutoToGitHub')
    .addItem('GitHubから最新データを読み込む', 'pullFromGitHub')
    .addSeparator()
    .addItem('シート書式・操作パネルを整える', 'setupSheetsLayout')
    .addToUi();
}

/**
 * スマホアプリ対応: インストール型 onEdit トリガーに登録する関数。
 * 「操作パネル」シートのチェックボックス ON で GitHub 同期を実行する。
 */
function handleMobileControlEdit(e) {
  if (!e || !e.range) return;
  const sheet = e.range.getSheet();
  if (sheet.getName() !== SHEET_CONTROL) return;

  const a1 = e.range.getA1Notation();
  if (a1 !== CONTROL_PUSH_CELL && a1 !== CONTROL_PULL_CELL) return;
  if (e.range.getValue() !== true) return;

  e.range.setValue(false);
  const statusCell = sheet.getRange(CONTROL_STATUS_CELL);
  statusCell.setValue('実行中... (' + formatNow_() + ')');
  SpreadsheetApp.flush();

  try {
    if (a1 === CONTROL_PUSH_CELL) {
      const msg = pushAutoToGitHub_(true);
      statusCell.setValue('反映完了: ' + msg + ' (' + formatNow_() + ')');
    } else {
      const msg = pullFromGitHub_(true);
      statusCell.setValue('取得完了: ' + msg + ' (' + formatNow_() + ')');
    }
  } catch (err) {
    statusCell.setValue('エラー: ' + err.message + ' (' + formatNow_() + ')');
  }
}

/**
 * GitHub Actions（sync_google_sheet.py）からの Webhook 受信口。
 */
function doPost(e) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(25000)) {
    return jsonResponse_({ ok: false, error: '別の同期処理が実行中です。数秒後に再試行してください。' });
  }

  try {
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : '{}';
    const body = JSON.parse(raw);
    const props = PropertiesService.getScriptProperties();
    const expectedToken = (props.getProperty('SYNC_TOKEN') || '').trim();
    const providedToken = String(body.token || '').trim();

    if (!expectedToken || !providedToken || providedToken !== expectedToken) {
      return jsonResponse_({ ok: false, error: '認証トークンが一致しません。' });
    }

    const action = String(body.action || 'sync_from_github');
    if (action === 'export_auto') {
      const exported = exportAutoSheet_();
      return jsonResponse_({ ok: true, header: exported.header, rows: exported.rows });
    }

    if (action === 'sync_from_github') {
      const strategy = String(body.strategy || 'merge_auto');
      const autoHeader = Array.isArray(body.products_auto_header) && body.products_auto_header.length
        ? body.products_auto_header
        : AUTO_HEADERS;
      const autoRows = Array.isArray(body.products_auto_rows) ? body.products_auto_rows : [];
      const mainHeader = Array.isArray(body.products_header) ? body.products_header : [];
      const mainRows = Array.isArray(body.products_rows) ? body.products_rows : [];

      const autoCount = writeAutoSheetFromGitHub_(autoHeader, autoRows, strategy);
      let existingCount = 0;
      if (mainHeader.length) {
        existingCount = writeTableToSheet_(getOrCreateSheet_(SHEET_EXISTING), mainHeader, mainRows, false);
      }
      ensureControlSheet_();
      updateControlStatus_('GitHubから自動同期しました (auto: ' + autoCount + '件, existing: ' + existingCount + '件)');

      return jsonResponse_({
        ok: true,
        strategy: strategy,
        auto_rows: autoCount,
        existing_rows: existingCount
      });
    }

    return jsonResponse_({ ok: false, error: '未対応の action: ' + action });
  } catch (err) {
    return jsonResponse_({ ok: false, error: err.message || String(err) });
  } finally {
    lock.releaseLock();
  }
}

function setupSheetsLayout() {
  const autoSheet = getOrCreateSheet_(SHEET_AUTO);
  if (autoSheet.getLastRow() === 0) {
    writeTableToSheet_(autoSheet, AUTO_HEADERS, [], true);
  } else {
    applyAutoSheetStyling_(autoSheet, Math.max(autoSheet.getLastRow(), 2));
  }
  const existingSheet = getOrCreateSheet_(SHEET_EXISTING);
  existingSheet.setFrozenRows(1);
  ensureControlSheet_();
  SpreadsheetApp.getUi().alert('シートの書式と操作パネルを整えました。');
}

function pushAutoToGitHub() {
  pushAutoToGitHub_(false);
}

function pullFromGitHub() {
  pullFromGitHub_(false);
}

function pushAutoToGitHub_(silent) {
  const cfg = getGitHubConfig_();
  const exported = exportAutoSheet_();
  if (!exported.header.length) {
    throw new Error(SHEET_AUTO + ' シートが空です。');
  }

  const csvBody = '\uFEFF' + serializeCsv_([exported.header].concat(exported.rows));
  const path = 'data/products_auto.csv';
  const current = githubGetFile_(cfg, path);
  const sha = current ? current.sha : undefined;

  githubPutFile_(
    cfg,
    path,
    csvBody,
    'chore: update products_auto.csv from Google Sheets',
    sha
  );

  const okCount = exported.rows.filter(function(r) {
    return isApprovedStatus_(r[0]);
  }).length;
  const msg = '全' + exported.rows.length + '件（公開対象 ok: ' + okCount + '件）をGitHubへ反映しました';
  updateControlStatus_(msg);

  if (!silent) {
    SpreadsheetApp.getUi().alert(
      msg + '。\n数十秒後に ok 行が自動で products.csv へ統合・公開され、products_auto から移動します。'
    );
  }
  return msg;
}

function pullFromGitHub_(silent) {
  const cfg = getGitHubConfig_();

  const autoFile = githubGetFile_(cfg, 'data/products_auto.csv');
  let autoCount = 0;
  if (autoFile && autoFile.text) {
    const parsedAuto = parseCsvText_(autoFile.text);
    const header = parsedAuto.length ? parsedAuto[0] : AUTO_HEADERS;
    const rows = parsedAuto.length > 1 ? parsedAuto.slice(1) : [];
    autoCount = writeTableToSheet_(getOrCreateSheet_(SHEET_AUTO), header, rows, true);
  }

  const mainFile = githubGetFile_(cfg, 'data/products.csv');
  let existingCount = 0;
  if (mainFile && mainFile.text) {
    const parsedMain = parseCsvText_(mainFile.text);
    if (parsedMain.length) {
      existingCount = writeTableToSheet_(
        getOrCreateSheet_(SHEET_EXISTING),
        parsedMain[0],
        parsedMain.slice(1),
        false
      );
    }
  }

  ensureControlSheet_();
  const msg = 'products_auto ' + autoCount + '件 / 既存 ' + existingCount + '件を読み込みました';
  updateControlStatus_(msg);

  if (!silent) {
    SpreadsheetApp.getUi().alert(msg);
  }
  return msg;
}

function writeAutoSheetFromGitHub_(header, incomingRows, strategy) {
  const sheet = getOrCreateSheet_(SHEET_AUTO);
  if (strategy !== 'merge_auto' || sheet.getLastRow() <= 1) {
    return writeTableToSheet_(sheet, header, incomingRows, true);
  }

  const current = exportAutoSheet_();
  const currentHeader = current.header.length ? current.header : header;
  const janIdxCur = currentHeader.indexOf('jan');
  const janIdxIn = header.indexOf('jan');

  if (janIdxCur < 0 || janIdxIn < 0) {
    return writeTableToSheet_(sheet, header, incomingRows, true);
  }

  const existingJans = {};
  current.rows.forEach(function(r) {
    const jan = normalizeJan_(r[janIdxCur]);
    if (jan) existingJans[jan] = true;
  });

  const newRowsToPrepend = [];
  incomingRows.forEach(function(inRow) {
    const jan = normalizeJan_(inRow[janIdxIn]);
    if (jan && existingJans[jan]) {
      return;
    }
    const mapped = currentHeader.map(function(col) {
      const idx = header.indexOf(col);
      return idx >= 0 && idx < inRow.length ? String(inRow[idx] || '') : '';
    });
    newRowsToPrepend.push(mapped);
  });

  const mergedRows = newRowsToPrepend.concat(current.rows);
  return writeTableToSheet_(sheet, currentHeader, mergedRows, true);
}

function exportAutoSheet_() {
  const sheet = getOrCreateSheet_(SHEET_AUTO);
  const lastRow = sheet.getLastRow();
  const lastCol = Math.max(sheet.getLastColumn(), AUTO_HEADERS.length);
  if (lastRow === 0) {
    return { header: AUTO_HEADERS.slice(), rows: [] };
  }

  const values = sheet.getRange(1, 1, lastRow, lastCol).getDisplayValues();
  const header = values[0].map(function(c) { return String(c || '').trim(); });
  const rows = [];
  for (let i = 1; i < values.length; i++) {
    const row = values[i];
    const hasAny = row.some(function(cell) { return String(cell || '').trim() !== ''; });
    if (hasAny) {
      rows.push(row);
    }
  }
  return { header: header, rows: rows };
}

function writeTableToSheet_(sheet, header, rows, isAutoSheet) {
  const width = header.length;
  const cleanRows = rows.map(function(r) {
    const out = [];
    for (let c = 0; c < width; c++) {
      out.push(c < r.length && r[c] !== null && r[c] !== undefined ? String(r[c]) : '');
    }
    return out;
  });

  const allValues = [header].concat(cleanRows);
  sheet.clearContents();
  sheet.clearFormats();

  // 先頭0のJANコードが数値変換で欠落しないよう、書込み前に全セルをテキスト書式にする
  const targetRange = sheet.getRange(1, 1, allValues.length, width);
  targetRange.setNumberFormat('@');
  targetRange.setValues(allValues);

  sheet.setFrozenRows(1);
  sheet.getRange(1, 1, 1, width)
    .setFontWeight('bold')
    .setBackground('#f1f5f9');

  if (isAutoSheet) {
    applyAutoSheetStyling_(sheet, Math.max(allValues.length, 2));
  }
  return cleanRows.length;
}

function applyAutoSheetStyling_(sheet, lastRow) {
  const statusCol = 1;
  const maxRows = Math.max(lastRow + 20, 50);
  const statusRange = sheet.getRange(2, statusCol, maxRows - 1, 1);

  const rule = SpreadsheetApp.newDataValidation()
    .requireValueInList(STATUS_CHOICES, true)
    .setAllowInvalid(true)
    .build();
  statusRange.setDataValidation(rule);

  const fullRange = sheet.getRange(2, 1, maxRows - 1, AUTO_HEADERS.length);
  const rules = [
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=LOWER(TRIM($A2))="draft"')
      .setBackground('#fef9c3')
      .setRanges([fullRange])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=OR(LOWER(TRIM($A2))="ok",LOWER(TRIM($A2))="publish",TRIM($A2)="公開",TRIM($A2)="承認")')
      .setBackground('#dcfce7')
      .setRanges([fullRange])
      .build(),
    SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=OR(LOWER(TRIM($A2))="hold",LOWER(TRIM($A2))="skip")')
      .setBackground('#f1f5f9')
      .setRanges([fullRange])
      .build()
  ];
  sheet.setConditionalFormatRules(rules);

  const janIdx = AUTO_HEADERS.indexOf('jan') + 1;
  if (janIdx > 0) {
    sheet.getRange(2, janIdx, maxRows - 1, 1).setNumberFormat('@');
  }
}

function ensureControlSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sheet = ss.getSheetByName(SHEET_CONTROL);
  if (!sheet) {
    sheet = ss.insertSheet(SHEET_CONTROL);
  }
  if (String(sheet.getRange('A1').getValue() || '').trim() !== 'pet925 操作パネル（スマホ・PC共通）') {
    sheet.clear();
    sheet.getRange('A1:C1').merge().setValue('pet925 操作パネル（スマホ・PC共通）')
      .setFontSize(13).setFontWeight('bold').setBackground('#e2e8f0');
    sheet.getRange('A3:C3').setValues([['操作', '実行', '説明']])
      .setFontWeight('bold').setBackground('#f8fafc');
    sheet.getRange('A4:C5').setValues([
      ['変更をサイト（GitHub）へ反映する', false, 'products_auto の編集（ok に変更した行）をサイトへ公開します'],
      ['GitHubから最新データを読み込む', false, 'PCやGitHub画面で更新された最新データを読み込みます']
    ]);
    sheet.getRange('B4:B5').insertCheckboxes();
    sheet.getRange('A7').setValue('最終実行ログ').setFontWeight('bold');
    sheet.getRange('B7').setValue('待機中');
    sheet.getRange('A9:C9').merge().setValue(
      '※スマホからチェックボックスで実行するには、Apps Script の「トリガー」で handleMobileControlEdit（編集時）を1件登録してください。'
    ).setFontColor('#64748b').setWrap(true);
    sheet.setColumnWidth(1, 240);
    sheet.setColumnWidth(2, 120);
    sheet.setColumnWidth(3, 420);
  }
  return sheet;
}

function updateControlStatus_(message) {
  const sheet = ensureControlSheet_();
  sheet.getRange(CONTROL_STATUS_CELL).setValue(message + ' (' + formatNow_() + ')');
}

function getOrCreateSheet_(name) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return ss.getSheetByName(name) || ss.insertSheet(name);
}

function getGitHubConfig_() {
  const props = PropertiesService.getScriptProperties();
  const token = (props.getProperty('GITHUB_TOKEN') || '').trim();
  const repo = (props.getProperty('GITHUB_REPO') || '').trim();
  const branch = (props.getProperty('GITHUB_BRANCH') || 'main').trim();
  if (!token || !repo) {
    throw new Error('スクリプトプロパティに GITHUB_TOKEN と GITHUB_REPO を設定してください。');
  }
  return { token: token, repo: repo, branch: branch };
}

function githubGetFile_(cfg, path) {
  const url = 'https://api.github.com/repos/' + cfg.repo + '/contents/' + path + '?ref=' + encodeURIComponent(cfg.branch);
  const resp = UrlFetchApp.fetch(url, {
    method: 'get',
    muteHttpExceptions: true,
    headers: {
      Authorization: 'Bearer ' + cfg.token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    }
  });
  const code = resp.getResponseCode();
  if (code === 404) return null;
  if (code < 200 || code >= 300) {
    throw new Error('GitHub読込エラー (' + path + '): HTTP ' + code);
  }
  const data = JSON.parse(resp.getContentText());
  const cleanedB64 = String(data.content || '').replace(/\s+/g, '');
  const text = Utilities.newBlob(Utilities.base64Decode(cleanedB64)).getDataAsString('UTF-8');
  return { sha: data.sha, text: text };
}

function githubPutFile_(cfg, path, contentText, message, sha) {
  const url = 'https://api.github.com/repos/' + cfg.repo + '/contents/' + path;
  const payload = {
    message: message,
    content: Utilities.base64Encode(Utilities.newBlob(contentText, 'text/csv', 'products_auto.csv').getBytes()),
    branch: cfg.branch
  };
  if (sha) {
    payload.sha = sha;
  }
  const resp = UrlFetchApp.fetch(url, {
    method: 'put',
    contentType: 'application/json',
    muteHttpExceptions: true,
    headers: {
      Authorization: 'Bearer ' + cfg.token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    },
    payload: JSON.stringify(payload)
  });
  const code = resp.getResponseCode();
  if (code < 200 || code >= 300) {
    throw new Error('GitHub書込エラー (' + path + '): HTTP ' + code + ' ' + resp.getContentText().slice(0, 200));
  }
  return JSON.parse(resp.getContentText());
}

function parseCsvText_(text) {
  const cleaned = String(text || '').replace(/^\uFEFF/, '').trim();
  if (!cleaned) return [];
  return Utilities.parseCsv(cleaned);
}

function serializeCsv_(rows) {
  return rows.map(function(row) {
    return row.map(function(cell) {
      const s = String(cell === null || cell === undefined ? '' : cell);
      if (/[",\r\n]/.test(s)) {
        return '"' + s.replace(/"/g, '""') + '"';
      }
      return s;
    }).join(',');
  }).join('\n') + '\n';
}

function normalizeJan_(val) {
  return String(val || '').replace(/[^0-9]/g, '').trim();
}

function isApprovedStatus_(val) {
  const s = String(val || '').trim().toLowerCase();
  return ['ok', 'publish', 'published', 'approved', '公開', '承認', '○', '〇'].indexOf(s) >= 0;
}

function formatNow_() {
  return Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy/MM/dd HH:mm:ss');
}

function jsonResponse_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

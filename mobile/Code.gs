// 통화녹음 요약 - 휴대폰 앱 (Google Apps Script)
// PC 프로그램이 구글 드라이브에 올린 "통화요약_data.json" 을 읽어서 보여주고,
// 📌 중요 보관을 누르면 같은 폴더의 "보관목록.json" 에 기록합니다. (PC 프로그램이 읽어서 원본을 보관)
const FILE_NAME = '통화요약_data.json';
const KEEP_NAME = '보관목록.json';

function latestFile_(name) {
  let latest = null;
  const files = DriveApp.getFilesByName(name);
  while (files.hasNext()) {
    const f = files.next();
    if (f.isTrashed()) continue;
    if (!latest || f.getLastUpdated() > latest.getLastUpdated()) latest = f;
  }
  return latest;
}

function readKeep_() {
  const f = latestFile_(KEEP_NAME);
  if (!f) return [];
  try {
    const d = JSON.parse(f.getBlob().getDataAsString('UTF-8'));
    return Array.isArray(d) ? d : (d.ids || []);
  } catch (e) { return []; }
}

function doGet() {
  const latest = latestFile_(FILE_NAME);
  let data = '{"calls":[]}', updated = '아직 데이터 없음';
  if (latest) {
    data = latest.getBlob().getDataAsString('UTF-8');
    try { updated = JSON.parse(data).updated || ''; } catch (e) {}
  }
  const t = HtmlService.createTemplateFromFile('index');
  t.data = data;
  t.updated = updated;
  t.keep = JSON.stringify(readKeep_()).replace(/<\//g, '<\\/');
  return t.evaluate()
    .setTitle('통화 요약')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

// 📌 버튼: id 를 보관목록에 추가(on=true)하거나 뺌(on=false). 최신 목록을 돌려줌
function toggleKeep(id, on) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const ids = new Set(readKeep_());
    if (on) ids.add(id); else ids.delete(id);
    const list = Array.from(ids);
    const body = JSON.stringify({ updated: Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm'), ids: list });
    let f = latestFile_(KEEP_NAME);
    if (f) {
      f.setContent(body);
    } else {
      const dataFile = latestFile_(FILE_NAME);
      const folder = dataFile ? dataFile.getParents().next() : DriveApp.getRootFolder();
      folder.createFile(KEEP_NAME, body, 'application/json');
    }
    return list;
  } finally {
    lock.releaseLock();
  }
}

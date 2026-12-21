const $ = (selector) => document.querySelector(selector);
let currentQuote = null;
let workingData = null;
let busy = false;
let recognizing = false;
let manualEntryOpen = false;

const labels = {
  customer_name: '客户名称', delivery_requirement: '交货要求', customer_total_price: '客户填写总金额',
  product_name: '产品名称', specification: '规格', material: '材质', quantity: '数量', unit: '单位',
  unit_price: '单价', surface_treatment: '表面处理'
};
const itemFields = ['product_name', 'specification', 'material', 'quantity', 'unit', 'unit_price', 'customer_total_price', 'surface_treatment'];
const numeric = new Set(['quantity', 'unit_price', 'customer_total_price']);

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}

function dateLabel(value) {
  if (!value) return '—';
  return new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false});
}

function notice(message, error=false) {
  const box = $('#notice');
  box.textContent = message;
  box.classList.toggle('error', error);
  box.hidden = false;
  window.clearTimeout(notice.timer);
  notice.timer = window.setTimeout(() => { box.hidden = true; }, 9000);
}

async function api(path, options={}) {
  const isForm = typeof FormData !== 'undefined' && options.body instanceof FormData;
  const response = await fetch(path, {headers:isForm ? {} : {'Content-Type':'application/json'}, ...options});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    const message = typeof detail === 'string' ? detail :
      detail?.blockers?.join('；') || detail?.message ||
      (Array.isArray(detail) ? detail.map((x) => `${x.loc?.join('.')}: ${x.msg}`).join('；') : '') ||
      `请求失败（HTTP ${response.status}）`;
    throw new Error(message);
  }
  return data;
}

function setBusy(value) {
  busy = value;
  for (const button of ['#createBtn','#saveBtn','#confirmBtn','#addItemBtn','#cloneBtn','#retryBtn','#manualBtn','#uploadBtn']) {
    $(button).disabled = value;
  }
  $('#uploadFile').disabled = value;
}

function view(name) {
  const history = name === 'history';
  $('#newView').hidden = history;
  $('#historyView').hidden = !history;
  $('#navNew').classList.toggle('active', !history);
  $('#navHistory').classList.toggle('active', history);
  $('#pageTitle').textContent = history ? '历史记录' : currentQuote ? `报价审核 #${currentQuote.id}` : '新建报价审核';
  $('#pageSubtitle').textContent = history ? '查看已经保存的草稿和确认记录。' : '粘贴客户需求，识别后逐项复核。';
}

function fieldHtml(scope, index, name, value, evidence, disabled) {
  const id = `${scope}-${index}-${name}`;
  const type = numeric.has(name) ? 'number' : 'text';
  const step = name === 'quantity' ? '0.0001' : '0.01';
  const aiValue = scope === 'top' ? currentQuote?.ai_result?.[name] : currentQuote?.ai_result?.items?.[index]?.[name];
  const source = aiValue != null && String(aiValue) === String(value) ? evidence?.[name] : null;
  const label = scope === 'item' && name === 'customer_total_price' ? '客户填写明细金额' : labels[name];
  return `<label class="field"><span class="field-label">${label}</span><input id="${id}" data-scope="${scope}" data-index="${index}" data-field="${name}" type="${type}" ${type==='number' ? `step="${step}"` : ''} value="${escapeHtml(value)}" ${disabled ? 'disabled' : ''}><span class="evidence">${source ? `原文：${escapeHtml(source)}` : '—'}</span></label>`;
}

function renderEditor() {
  if (!workingData) return;
  const disabled = currentQuote.status === '已确认';
  const top = ['customer_name','delivery_requirement','customer_total_price']
    .map((name) => fieldHtml('top', 0, name, workingData[name], workingData.evidence, disabled)).join('');
  const items = (workingData.items || []).map((item, index) => `
    <div class="item-block">
      <div class="item-heading"><span>产品明细 ${index+1}</span>${disabled ? '' : `<button class="remove-item" data-remove="${index}" type="button">删除明细</button>`}</div>
      <div class="field-grid">${itemFields.map((name) => fieldHtml('item', index, name, item[name], item.evidence, disabled)).join('')}</div>
    </div>`).join('');
  $('#editor').innerHTML = `<div class="field-grid">${top}</div><hr class="section-line">${items}`;
  $('#addItemBtn').hidden = disabled;
  $('#saveBtn').hidden = disabled;
  $('#confirmBtn').hidden = disabled;
  $('#cloneBtn').hidden = !disabled;
  $('#ackWrap').hidden = disabled;
}

function amount(value) { if (value == null) return '—'; const number = Number(value); return `${number < 0 ? '-' : ''}¥${Math.abs(number).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2})}`; }

function renderReview() {
  const result = currentQuote.review_result;
  const metrics = [
    ['客户填写总金额', amount(result.customer_total_price)],
    ['程序计算金额', result.calculated_total == null ? '无法完整计算' : amount(result.calculated_total)],
    ['差额（客户－程序）', result.difference == null ? '—' : amount(result.difference)]
  ];
  const problems = [
    ...result.blockers.map((x) => `<li class="block">⚠ ${escapeHtml(x)}</li>`),
    ...result.warnings.map((x) => `<li class="warn">○ ${escapeHtml(x)}</li>`),
    ...(currentQuote.extraction_warnings || []).map((x) => `<li class="warn">○ ${escapeHtml(x)}</li>`)
  ];
  if (!problems.length) problems.push(`<li class="good">✓ ${currentQuote.status === '已确认' ? '审核已确认，金额检查通过。' : '当前数据通过审核检查，可以确认保存。'}</li>`);
  $('#reviewPanel').innerHTML = `
    <div class="review-metrics">${metrics.map(([label,value],i) => `<div class="metric ${i===2&&result.anomalies.length?'error':''}"><span>${label}</span><strong>${escapeHtml(value)}</strong></div>`).join('')}</div>
    <div class="item-totals">${result.item_amounts.map((x,i) => `明细 ${i+1}：${x == null ? '无法计算' : amount(x)}`).join('　　')}</div>
    <ul class="review-list">${problems.join('')}</ul>`;
  $('#ackWrap').hidden = currentQuote.status === '已确认' || result.warnings.length === 0;
}

function renderRecord() {
  $('#emptyState').hidden = true;
  $('#recordArea').hidden = false;
  $('#rawText').value = currentQuote.raw_text;
  $('#rawText').readOnly = true;
  $('#createBtn').hidden = true;
  $('#uploadControls').hidden = true;
  $('#recordHeading').textContent = `报价记录 #${currentQuote.id}`;
  $('#recordMeta').textContent = `创建于 ${dateLabel(currentQuote.created_at)}${currentQuote.source_quote_id ? ` · 来源 #${currentQuote.source_quote_id}` : ''}`;
  $('#statusBadge').textContent = currentQuote.status === '已确认' ? '已确认' : recognizing ? '识别中' : currentQuote.extraction_status === 'failed' ? '识别失败' : currentQuote.status;
  $('#statusBadge').classList.toggle('confirmed', currentQuote.status === '已确认');
  const panel = $('#extractionPanel');
  const confirmed = currentQuote.status === '已确认';
  panel.hidden = confirmed;
  if (!confirmed) {
    $('#extractionTitle').textContent = recognizing ? 'AI 正在识别客户需求…' :
      currentQuote.extraction_status === 'failed' ? 'AI 识别失败' :
      currentQuote.extraction_status === 'succeeded' ? 'AI 识别已完成' : '尚未进行 AI 识别';
    $('#extractionMessage').textContent = recognizing ? '原文已保存，正在等待 MiniMax 返回结果。' :
      currentQuote.extraction_error ? `${currentQuote.extraction_error}。可以重试，也可以选择手动录入。` :
      currentQuote.extraction_status === 'succeeded' ? '识别字段已填入下方，请逐项核对、修改或补充后确认保存。' :
      '先识别客户需求，再核对自动填入的字段。';
    $('#retryBtn').hidden = recognizing;
    $('#manualBtn').hidden = recognizing || currentQuote.extraction_status === 'succeeded' || manualEntryOpen;
  }
  $('#reviewWorkspace').hidden = recognizing || !(confirmed || currentQuote.ai_result || currentQuote.source_quote_id || currentQuote.has_manual_changes || manualEntryOpen);
  workingData = structuredClone(currentQuote.final_result || currentQuote.draft_result);
  renderEditor();
  renderReview();
  view('new');
}

function newView() {
  currentQuote = null;
  workingData = null;
  recognizing = false;
  manualEntryOpen = false;
  $('#rawText').value = '';
  $('#rawText').readOnly = false;
  $('#createBtn').hidden = false;
  $('#uploadControls').hidden = false;
  $('#uploadFile').value = '';
  $('#uploadInfo').textContent = '支持 TXT、MD、PDF、XLSX；单文件不超过 5 MB。原件不会保存。';
  $('#emptyState').hidden = false;
  $('#recordArea').hidden = true;
  $('#notice').hidden = true;
  view('new');
}

function inputValue(element) {
  const value = element?.value?.trim() ?? '';
  return value === '' ? null : value;
}

function collectEditor() {
  const result = structuredClone(workingData);
  for (const element of $('#editor').querySelectorAll('[data-field]')) {
    const name = element.dataset.field;
    const index = Number(element.dataset.index);
    const target = element.dataset.scope === 'top' ? result : result.items[index];
    const value = inputValue(element);
    target[name] = value;
    const original = element.dataset.scope === 'top' ? currentQuote.ai_result?.[name] : currentQuote.ai_result?.items?.[index]?.[name];
    if (original == null || String(original) !== String(value)) delete target.evidence?.[name];
  }
  return result;
}

async function uploadFileContent() {
  if (busy || currentQuote) return;
  const file = $('#uploadFile').files?.[0];
  if (!file) return notice('请先选择一个文件。', true);
  if (file.size > 5 * 1024 * 1024) return notice('文件不能超过 5 MB。', true);
  const form = new FormData();
  form.append('file', file);
  setBusy(true);
  try {
    const extracted = await api('/api/files/extract', {method:'POST', body:form});
    $('#rawText').value = extracted.text;
    const warnings = extracted.warnings || [];
    $('#uploadInfo').textContent = `已提取 ${extracted.filename}。${warnings.length ? warnings.join('；') : '请检查下方内容，确认后再创建并识别。'}`;
    notice(warnings.length ? '文件已提取，但部分内容需要人工核对。' : '文件内容已提取，请检查后点击“创建并识别”。');
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

async function createAndExtract() {
  if (busy) return;
  const raw = $('#rawText').value.trim();
  if (!raw) return notice('请先粘贴客户原始需求。', true);
  setBusy(true);
  try {
    currentQuote = await api('/api/quotes', {method:'POST', body:JSON.stringify({raw_text:raw})});
    manualEntryOpen = false;
    recognizing = true;
    renderRecord();
    await runExtraction(false);
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

async function runExtraction(replaceDraft) {
  recognizing = true;
  renderRecord();
  try {
    currentQuote = await api(`/api/quotes/${currentQuote.id}/extract`, {method:'POST', body:JSON.stringify({replace_draft:replaceDraft})});
    manualEntryOpen = false;
    notice('识别完成。请核对来源证据和金额，再确认保存。');
  } catch (error) {
    currentQuote = await api(`/api/quotes/${currentQuote.id}`);
    notice(`识别失败：${error.message}`, true);
  } finally {
    recognizing = false;
    renderRecord();
  }
}

async function retryExtraction() {
  if (busy || !currentQuote) return;
  const unsaved = !$('#reviewWorkspace').hidden && JSON.stringify(collectEditor()) !== JSON.stringify(currentQuote.draft_result);
  const replacing = currentQuote.has_manual_changes || unsaved;
  if (replacing && !window.confirm('重新识别成功后会覆盖当前人工草稿。是否继续？')) return;
  setBusy(true);
  try {
    if (unsaved) await saveDraft(false);
    await runExtraction(replacing);
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

async function saveDraft(showMessage=true) {
  if (!currentQuote || currentQuote.status === '已确认') return;
  const payload = collectEditor();
  currentQuote = await api(`/api/quotes/${currentQuote.id}/draft`, {method:'PUT', body:JSON.stringify(payload)});
  renderRecord();
  if (showMessage) notice('草稿已保存，金额和异常已重新计算。');
}

async function confirm() {
  if (busy || !currentQuote) return;
  const acknowledged = $('#ackWarnings').checked;
  setBusy(true);
  try {
    await saveDraft(false);
    currentQuote = await api(`/api/quotes/${currentQuote.id}/confirm`, {method:'POST', body:JSON.stringify({acknowledge_warnings:acknowledged})});
    renderRecord();
    notice('审核已确认并保存。');
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

async function history() {
  view('history');
  try {
    const quotes = await api('/api/quotes');
    $('#historyList').innerHTML = quotes.length ? quotes.map((quote) => `<div class="history-entry"><button class="history-row" data-open="${quote.id}" type="button"><span><strong>${escapeHtml(quote.customer_name || '待补充客户名称')}</strong><small>记录 #${quote.id} · ${dateLabel(quote.created_at)}</small></span><span class="history-status ${quote.status==='已确认'?'done':''}">${escapeHtml(quote.status === '已确认' ? '已确认' : quote.extraction_status === 'failed' ? '识别失败' : quote.status)}</span><span>${quote.anomaly_count ? `⚠ ${quote.anomaly_count} 项异常` : '无金额异常'}</span><span>${quote.calculated_total == null ? '无法计算' : amount(quote.calculated_total)}</span></button><button class="history-delete" data-delete="${quote.id}" data-status="${escapeHtml(quote.status)}" type="button" aria-label="删除报价记录 #${quote.id}">删除</button></div>`).join('') : '<div class="history-empty">还没有报价记录。</div>';
    return true;
  } catch (error) { notice(error.message, true); return false; }
}

async function deleteHistoryQuote(button) {
  if (busy) return;
  const quoteId = Number(button.dataset.delete);
  const status = button.dataset.status;
  if (!window.confirm(`确定永久删除报价记录 #${quoteId}（${status}）吗？删除后无法恢复。`)) return;
  setBusy(true);
  try {
    await api(`/api/quotes/${quoteId}`, {method:'DELETE'});
    button.closest('.history-entry').remove();
    if (currentQuote?.id === quoteId) newView();
    if (await history()) notice(`报价记录 #${quoteId} 已删除。`);
  } catch (error) { notice(error.message, true); }
  finally { setBusy(false); }
}

$('#createBtn').addEventListener('click', createAndExtract);
$('#uploadBtn').addEventListener('click', uploadFileContent);
$('#retryBtn').addEventListener('click', retryExtraction);
$('#manualBtn').addEventListener('click', () => { manualEntryOpen = true; renderRecord(); $('#editor input').focus(); });
$('#saveBtn').addEventListener('click', async () => { if (busy) return; setBusy(true); try { await saveDraft(); } catch (error) { notice(error.message, true); } finally { setBusy(false); } });
$('#confirmBtn').addEventListener('click', confirm);
$('#addItemBtn').addEventListener('click', () => { workingData = collectEditor(); workingData.items.push({product_name:null,specification:null,material:null,quantity:null,unit:null,unit_price:null,customer_total_price:null,surface_treatment:null,evidence:{}}); renderEditor(); });
$('#editor').addEventListener('click', (event) => { const index = event.target.dataset.remove; if (index == null) return; workingData = collectEditor(); workingData.items.splice(Number(index),1); renderEditor(); });
$('#editor').addEventListener('input', (event) => {
  const input = event.target;
  if (!input.dataset.field) return;
  const index = Number(input.dataset.index);
  const original = input.dataset.scope === 'top' ? currentQuote.ai_result?.[input.dataset.field] : currentQuote.ai_result?.items?.[index]?.[input.dataset.field];
  const evidence = input.parentElement.querySelector('.evidence');
  if (original != null && String(original) !== input.value.trim()) evidence.textContent = '人工修改，待保存重算';
});
$('#cloneBtn').addEventListener('click', async () => { if (busy) return; setBusy(true); try { currentQuote = await api(`/api/quotes/${currentQuote.id}/clone`, {method:'POST'}); renderRecord(); notice('已复制为新草稿，可以继续修改。'); } catch (error) { notice(error.message, true); } finally { setBusy(false); } });
$('#navNew').addEventListener('click', newView);
$('#navHistory').addEventListener('click', history);
$('#refreshBtn').addEventListener('click', history);
$('#historyList').addEventListener('click', async (event) => {
  const deleteButton = event.target.closest('[data-delete]');
  if (deleteButton) return deleteHistoryQuote(deleteButton);
  const row = event.target.closest('[data-open]');
  if (!row || busy) return;
  try { currentQuote = await api(`/api/quotes/${row.dataset.open}`); manualEntryOpen = false; renderRecord(); }
  catch (error) { notice(error.message, true); }
});

newView();

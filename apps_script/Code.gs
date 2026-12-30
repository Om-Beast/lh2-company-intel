/**
 * Optional instant trigger: when a row is added or edited in the Sheet, ask the API to run.
 *
 * Setup (once): Extensions → Apps Script → paste this file → Project Settings →
 * Script properties: APP_URL = https://<your-app>.onrender.com, API_KEY = <same as the server>.
 * Then run installTrigger() once and accept the permissions.
 *
 * The key here can only start a run (the API debounces to one run per 90 s),
 * so sharing the Sheet with editors does not expose the database or the LLM keys.
 */
function installTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('onSheetChange').forSpreadsheet(SpreadsheetApp.getActive()).onChange().create();
  ScriptApp.newTrigger('onSheetEdit').forSpreadsheet(SpreadsheetApp.getActive()).onEdit().create();
}

function onSheetEdit(e) {
  // Ignore the pipeline's own writes: only react to the input columns (company, website).
  var header = e.range.getSheet().getRange(1, e.range.getColumn()).getValue().toString().toLowerCase();
  if (header !== 'company' && header !== 'website') return;
  callApi_();
}

function onSheetChange(e) {
  if (e.changeType === 'INSERT_ROW' || e.changeType === 'OTHER') callApi_();
}

function callApi_() {
  var p = PropertiesService.getScriptProperties();
  var url = p.getProperty('APP_URL'), key = p.getProperty('API_KEY');
  if (!url || !key) return;
  // The free host may be asleep; the scheduled run is the safety net if this times out.
  UrlFetchApp.fetch(url.replace(/\/$/, '') + '/api/hooks/sheet', {
    method: 'post', headers: { 'X-API-Key': key }, muteHttpExceptions: true
  });
}

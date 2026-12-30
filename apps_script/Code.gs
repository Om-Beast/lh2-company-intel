/**
 * Optional instant trigger: when a row is added or edited in the Sheet, ask the API to run.
 *
 * Setup (once): Extensions → Apps Script → paste this file → Project Settings →
 * Script properties: APP_URL = https://<your-app>.onrender.com, API_KEY = <same as the server>.
 * Then run installTrigger() once and accept the permissions.
 *
 * The key here can only start a run. It cannot read the database or the LLM keys, which matters because
 * anyone who can edit the Sheet can also open this script.
 */
function installTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('onSheetEdit').forSpreadsheet(SpreadsheetApp.getActive()).onEdit().create();
}

function onSheetEdit(e) {
  // Only react to the two input columns, and show at once that the row was seen.
  var sheet = e.range.getSheet(), last = sheet.getLastColumn();
  var headers = sheet.getRange(1, 1, 1, last).getValues()[0].map(function (h) { return String(h).toLowerCase(); });
  var first = e.range.getRow();
  if (first + e.range.getNumRows() - 1 < 2) return;
  var touched = headers.slice(e.range.getColumn() - 1, e.range.getLastColumn());
  if (touched.indexOf('company') < 0 && touched.indexOf('website') < 0) return;
  var company = headers.indexOf('company') + 1, status = headers.indexOf('status') + 1;
  for (var r = Math.max(first, 2); r <= e.range.getLastRow(); r++) {
    if (status && sheet.getRange(r, company).getValue()) sheet.getRange(r, status).setValue('queued');
  }
  callApi_();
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

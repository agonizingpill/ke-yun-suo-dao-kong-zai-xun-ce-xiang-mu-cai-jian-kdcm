import {cardHead, label, note, seriesOptions} from '../components/board.js';
import {formData, handle, inlineError} from '../form.js';
import {esc} from '../format.js';
import {client, member} from '../session.js';
import {shifts} from '../types.js';

function ruleCell(switchRow, measure) {
  const rule = switchRow.rules.find(row => row.measure_id === measure.id);
  if (!rule) return '<span class="label rejected">缺规则</span>';
  const body = rule.offset ? `${rule.factor} × 读数 ${rule.offset > 0 ? '+' : '−'} ${Math.abs(rule.offset)}` : `${rule.factor} × 读数`;
  return `<span title="换算到 ${esc(measure.unit)}">${esc(body)}</span>`;
}

function switchTable(table, measures) {
  return `<div class="ledger"><table class="manifest"><thead><tr><th scope="col">拍摄班次</th>
    <th scope="col">量程</th>${measures.map(measure => `<th scope="col">${esc(measure.code)}</th>`).join('')}</tr></thead>
    <tbody>
      <tr><th scope="row">首班之前</th><td>基准量程</td>${measures.map(() => '<td>原读数</td>').join('')}</tr>
      ${table.switches.map(switchRow => `<tr><th scope="row">${esc(switchRow.starts_on)} ${esc(shifts[switchRow.starts_shift])}</th>
        <td>${esc(switchRow.label)}</td>${measures.map(measure => `<td>${ruleCell(switchRow, measure)}</td>`).join('')}</tr>`).join('')}
    </tbody></table></div>`;
}

function fillForm(table, measures) {
  const missing = table.switches.reduce((total, switchRow) => total +
    measures.filter(measure => !switchRow.rules.some(rule => rule.measure_id === measure.id)).length, 0);
  return `<form id="rule-form" class="entry trial-entry">
    <h2>补齐换算规则${missing ? ` · 还缺 ${missing} 条` : ''}</h2>
    <label>生效班次<select name="switch_id">${table.switches.map(switchRow =>
      `<option value="${switchRow.id}">${esc(switchRow.label)} · ${esc(switchRow.starts_on)} ${esc(shifts[switchRow.starts_shift])}</option>`).join('')}</select></label>
    <label>观察项目<select name="measure_id">${measures.map(measure =>
      `<option value="${measure.id}">${esc(measure.code)} · ${esc(measure.label)} (${esc(measure.unit)})</option>`).join('')}</select></label>
    <label>倍率（新读数 × 倍率）<input name="factor" type="number" step="any" min="0.0001" value="1" required></label>
    <label>偏移（加到换算结果上）<input name="offset" type="number" step="any" value="0"></label>
    <button type="submit">保存规则</button>${inlineError}</form>`;
}

function tableCard(table, measures, role) {
  return `<article class="rank-sheet" data-table="${table.id}">
    <header><div><p class="code">${esc(table.version)}</p><h2>${esc(table.label)}</h2></div>
      ${table.active ? label('现行','issued') : label('草稿','returned')}</header>
    <p class="sub">${esc(table.created_by)} 起草 · ${table.switches.length} 个生效拍摄班次</p>
    ${table.switches.length ? switchTable(table, measures) : note('尚未录入生效拍摄班次。')}
    ${table.active ? note('已整批启用。班长在目录页面可切换版本。') : note('草稿；班长在目录页面整批启用后才生效。')}
    ${(role === 'technician' || role === 'supervisor') && table.active && table.switches.length ? fillForm(table, measures) : ''}
  </article>`;
}

export async function rangesPage(root, ctx) {
  const catalog = await client().catalog();
  const chosen = Number(ctx.query.get('series')) || catalog.series.find(row => row.code === 'Y7')?.id || catalog.series[0]?.id;
  const [tables, panels] = await Promise.all([client().ranges(chosen), client().panels()]);
  const role = member().role;
  const measures = catalog.measures.filter(row => !row.locked);
  const held = panels.filter(row => row.state === 'held' && row.series_id === chosen);
  const active = tables.find(row => row.active);
  root.innerHTML = `${cardHead('量程换算', '工作站的量程可以换，读数按拍摄班次换算回同一单位。迟到补登仍按拍摄班次识别量程。')}
    <label class="filter">车型<select id="series-pick">${seriesOptions(catalog.series, chosen)}</select></label>
    ${held.length ? `<div class="strip" role="status">${held.length} 个候选因缺换算规则挂起：${held.map(row => esc(row.reference)).join('、')}。补齐后自动重新排队。</div>` : ''}
    <p class="sub">现行换算表：${active ? `${esc(active.version)} · ${esc(active.label)}` : '未启用，按基准量程收原读数'}</p>
    <div class="ranking-layout two">
      <div>${tables.map(table => tableCard(table, measures, role)).join('') || note('还没有换算表。')}</div>
      ${role === 'technician' ? `<aside class="entry"><h2>起草换算表</h2><form id="table-form">
        <label>名称<input name="label" minlength="2" placeholder="七号换表 · 缩距" required></label>
        <fieldset><legend>生效拍摄班次</legend>
          <label>量程名称<input name="switch_label" minlength="2" value="量程 B" required></label>
          <label>起始日期<input name="starts_on" type="date" value="2026-11-20" required></label>
          <label>起始班次<select name="starts_shift"><option value="dawn">早班</option><option value="dusk">晚班</option></select></label>
        </fieldset>
        <p class="sub">先起草；班长在目录页面整批启用后才会生效。启用失败时旧版继续有效。</p>
        <button type="submit">保存草稿</button>${inlineError}</form></aside>` : ''}
    </div>`;
  root.querySelector('#series-pick').onchange = event => { location.hash = `ranges?series=${event.target.value}`; };
  handle(root.querySelector('#table-form'), async form => {
    const fields = formData(form);
    const row = await client().draftRangeTable({series_id: chosen, label: fields.label, switches: [{
      label: fields.switch_label, starts_on: fields.starts_on, starts_shift: fields.starts_shift}]});
    ctx.refresh(`草稿 ${row.version} 已保存，等待班长整批启用。`);
  });
  handle(root.querySelector('#rule-form'), async form => {
    const table = tables.find(row => row.active);
    const fields = formData(form, ['switch_id', 'measure_id', 'factor', 'offset']);
    const result = await client().fillRangeRule(table.id, fields);
    const resumed = result.resumed_panel_ids.length;
    ctx.refresh(`规则已保存${resumed ? `，${resumed} 个挂起候选已自动重跑` : ''}。`);
  });
}

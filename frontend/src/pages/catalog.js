import {cardHead, label, note} from '../components/board.js';
import {handle, inlineError} from '../form.js';
import {esc} from '../format.js';
import {client, member} from '../session.js';
import {shifts} from '../types.js';

function activationPanel(tables, series) {
  const drafts = tables.filter(row => !row.active && row.switches.length);
  const active = tables.filter(row => row.active);
  const byId = new Map(series.map(row => [row.id, row]));
  return `<section class="entry trial-entry" aria-label="换算表整批启用">
    <h2>量程换算表</h2>
    <p class="sub">班长在目录页面整批启用一张换算表。切换失败时旧版继续有效；已开跑的拟合沿用起跑时的版本。</p>
    ${active.length ? `<ul class="sub">${active.map(row => `<li>${esc(byId.get(row.series_id)?.code)} · 现行 ${esc(row.version)} ${esc(row.label)}</li>`).join('')}</ul>` : note('当前各车型均按基准量程收原读数。')}
    ${drafts.length ? drafts.map(row => `<form data-activate="${row.id}" class="activate-row">
      <div><strong>${esc(byId.get(row.series_id)?.code)} · ${esc(row.version)}</strong> ${esc(row.label)}
        <small>${row.switches.map(item => `${esc(item.starts_on)} ${esc(shifts[item.starts_shift])}`).join('、')}</small></div>
      <button type="submit">整批启用</button>${inlineError}</form>`).join('') : ''}
  </section>`;
}

export async function catalogPage(root, ctx) {
  const {measures, series} = await client().catalog();
  const role = member().role;
  const tables = await client().ranges();
  root.innerHTML = `${cardHead('巡测项目', '班组用这份目录区分固定登记和镜头回看自选项。')}
    <div class="side-by-side">
      <section class="ledger" aria-label="巡测项目目录">
      <table class="manifest"><thead><tr><th scope="col">编号</th><th scope="col">观察项目</th><th scope="col">记录来源</th><th scope="col">目录规则</th></tr></thead>
       <tbody>${measures.map(row => `<tr><td class="code">${esc(row.code)}</td><th scope="row">${esc(row.label)}<small> · ${esc(row.unit)}</small></th>
         <td>${esc(row.source)}</td><td>${row.locked ? label('锁定','locked') : label('自选','omitted')}</td></tr>`).join('')}</tbody></table></section>
      <aside class="series-rail"><h2>车型板</h2>
      ${series.map(row => `<article class="cabin"><p class="code">${esc(row.code)}</p><h3>${esc(row.label)}</h3>
        ${row.current_panel_id ? `<a href="#panel?id=${row.current_panel_id}">查现行影子版</a>` : note('等待样本')}
        <p><a href="#ranges?series=${row.id}">量程换算表</a></p></article>`).join('')}
      </aside>
    </div>
    ${role === 'supervisor' ? activationPanel(tables, series) : ''}`;
  for (const form of root.querySelectorAll('[data-activate]')) {
    handle(form, async () => {
      const result = await client().activateRangeTable(form.dataset.activate);
      const resumed = result.resumed_panel_ids.length;
      ctx.refresh(`已整批启用 ${result.table.version}${resumed ? `，${resumed} 个挂起候选已自动重跑` : ''}。`);
    });
  }
}

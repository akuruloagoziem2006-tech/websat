const LABELS = { overall: "All levels", high: "High", medium: "Medium", low: "Low" };

async function loadScorecard() {
  const box = document.getElementById("scorecard");
  try {
    const r = await call(OP.SCORECARD, 0);
    const n = r.u16();
    const rows = [];
    for (let i = 0; i < n; i++) {
      const name = r.str();
      const confirmed = r.u32();
      const contradicted = r.u32();
      const inconclusive = r.u32();
      const open = r.u32();
      rows.push({ name, confirmed, contradicted, inconclusive, open });
    }
    box.className = "scorecard-wrap";
    box.replaceChildren(buildScorecard(rows));
  } catch (e) {
    box.className = "error";
    box.textContent = `Could not load the scorecard: ${e.message}.`;
  }
}

function buildScorecard(rows) {
  const frag = document.createDocumentFragment();
  frag.append(el("h2", "", "Scorecard"));

  const table = el("table", "scorecard");
  table.append(el("caption", "", "Verdicts by confidence level"));

  const thead = el("thead");
  const headRow = el("tr");
  for (const label of ["Confidence", "Confirmed", "Contradicted", "Inconclusive", "Open", "Accuracy"]) {
    const th = el("th", "", label);
    th.setAttribute("scope", "col");
    headRow.append(th);
  }
  thead.append(headRow);
  table.append(thead);

  const tbody = el("tbody");
  let decidedTotal = 0;
  for (const row of rows) {
    const decided = row.confirmed + row.contradicted;
    if (row.name === "overall") decidedTotal = decided;
    const th = el("th", "", LABELS[row.name] || row.name);
    th.setAttribute("scope", "row");
    const accuracy = decided
      ? `${Math.round((100 * row.confirmed) / decided)}% of ${decided}`
      : "None decided";
    const tr = el("tr");
    tr.append(
      th,
      el("td", "", String(row.confirmed)),
      el("td", "", String(row.contradicted)),
      el("td", "", String(row.inconclusive)),
      el("td", "", String(row.open)),
      el("td", "", accuracy),
    );
    tbody.append(tr);
  }
  table.append(tbody);

  const scroll = el("div", "table-scroll");
  scroll.append(table);
  frag.append(scroll);

  const note = decidedTotal < 20
    ? `Provisional: ${decidedTotal} decided predictions so far. Accuracy needs about 20 decided predictions before it means much.`
    : `Based on ${decidedTotal} decided predictions. Accuracy counts only confirmed and contradicted predictions.`;
  frag.append(el("p", "scorecard-note", note));
  return frag;
}

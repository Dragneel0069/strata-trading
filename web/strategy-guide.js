const byId = (id) => document.getElementById(id);
const buttons = [...document.querySelectorAll('.filter')];
const rows = [...document.querySelectorAll('.idea')];
const input = byId('query'),
  select = byId('feed');
let group = buttons[0];
function filter(button = group) {
  group = button;
  const term = input.value.toLowerCase().trim().split(/\s+/);
  buttons.forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
  let count = 0;
  for (const row of rows) {
    const inGroup =
      button === buttons[0] ||
      (button === buttons[1] ? row.dataset.first === '1' : row.dataset.group === group.textContent);
    const text = row.textContent.toLowerCase();
    row.hidden = !(
      inGroup &&
      (!select.value || row.dataset.feed === select.value) &&
      term.every((x) => text.includes(x))
    );
    if (!row.hidden) count++;
  }
  byId('count').textContent = count + ' of ' + rows.length + ' ideas';
  byId('empty').hidden = count > 0;
  byId('save').disabled = !count;
}
buttons.forEach((button) => button.addEventListener('click', () => filter(button)));
input.oninput = select.onchange = () => filter();
byId('reset').onclick = () => {
  input.value = select.value = '';
  filter(buttons[0]);
};
byId('save').onclick = () => {
  const all = [
    [
      'ID',
      'Strategy',
      'Category',
      'Signal data',
      'Question',
      'Entry test',
      'Exit or invalidation',
      'What to check',
      'Sources',
      'Status',
    ],
  ];
  for (const row of rows.filter((r) => !r.hidden)) {
    const field = (s) => row.querySelector(s).textContent;
    all.push([
      field('.no'),
      field('b'),
      row.dataset.group,
      row.dataset.feed,
      field('small'),
      ...[...row.querySelectorAll('p')].map((p) => p.textContent),
      [...row.querySelectorAll('a')].map((a) => a.href).join(' '),
      'Research proposal only',
    ]);
  }
  const body = all
    .map((fields) => fields.map((s) => '"' + s.replaceAll('"', '""') + '"').join(','))
    .join('\r\n');
  const link = document.createElement('a');
  link.download = 'Strata-NIFTY-research.csv';
  link.href = URL.createObjectURL(new Blob(['\ufeff' + body], { type: 'text/csv;charset=utf-8' }));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
};
function navigate() {
  const target = byId(location.hash.slice(1));
  if (target?.matches('.idea')) {
    byId('reset').click();
    target.open = true;
    target.scrollIntoView();
  }
}
let collapsed = [];
window.addEventListener('beforeprint', () => {
  collapsed = [...document.querySelectorAll('details:not([open])')];
  collapsed.forEach((d) => (d.open = true));
});
window.addEventListener('afterprint', () => collapsed.forEach((d) => (d.open = false)));
window.addEventListener('hashchange', navigate);
filter();
navigate();

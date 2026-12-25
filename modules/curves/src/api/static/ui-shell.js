// Представление сводки не меняет расчёт и не подменяет выбранный источник.
(() => {
  const setText = (id, value) => {
    const node = document.getElementById(id);
    if (node) node.textContent = value;
  };
  function updateSummary() {
    const codes = Object.keys(series);
    const tenors = Object.values(series).flat().map(p => Number(p.tenor_years)).filter(Number.isFinite);
    const sourceDate = snapshot?.trade_date;
    setText('summary-date', sourceDate ? sourceDate.split('-').reverse().join('.') : '—');
    setText('summary-horizon', tenors.length ? `${Math.max(...tenors).toLocaleString('ru-RU')} лет` : '—');
    setText('summary-scenarios', codes.length ? String(codes.filter(code => code !== 'base').length).padStart(2, '0') : '—');
    setText('summary-source', snapshot ? 'MOEX ISS' : '—');
    setText('summary-version', snapshot ? `Сохранённый снимок #${snapshot.id}` : 'Ожидание данных');
  }
  document.addEventListener('curve-context-changed', updateSummary);
  updateSummary();
})();

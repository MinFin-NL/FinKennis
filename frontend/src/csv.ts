/** Tekst die met een van deze tekens begint, voert Excel uit als formule. De tekst komt uit
 * documenten van anderen; een apostrof ervoor maakt er gewone tekst van. */
const FORMULE = /^[\s]*[=+\-@]/;

function cel(waarde: string): string {
  const veilig = FORMULE.test(waarde) ? `'${waarde}` : waarde;
  return `"${veilig.replaceAll('"', '""')}"`;
}

/** Downloadt rijen als CSV die Nederlandse Excel direct goed opent (puntkomma, UTF-8 met BOM). */
export function downloadCsv(naam: string, rijen: string[][]) {
  const tekst = '\ufeff' + rijen.map((r) => r.map(cel).join(';')).join('\r\n');
  const url = URL.createObjectURL(new Blob([tekst], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `${naam.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'inventarisatie'}.csv`;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

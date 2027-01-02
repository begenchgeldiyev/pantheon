function parseRow(line:string) {
  const cells:string[] = [];
  let cell = '', padding = '';
  const leading = line.startsWith('|');
  let trailing = false;
  for (let i=leading ? 1 : 0; i<line.length; i++) {
    if (line[i] === '\\' && i+1 < line.length) {
      if (line[i+1] !== '|') cell += '\\';
      cell += line[++i];
    } else if (line[i] === '|') {
      if (i === line.length-1) trailing = true;
      else if (!padding) {
        // Only the first internal, unescaped delimiter sets the row style.
        padding = (/\s/.test(line[i-1]) ? ' ' : '') + '|' + (/\s/.test(line[i+1]) ? ' ' : '');
      }
      cells.push(cell.trim());
      cell = '';
    } else cell += line[i];
  }
  if (cell) cells.push(cell.trim());
  return {cells,leading,trailing,padding};
}

function proseLines(lines:string[]) {
  let fence = '';
  return lines.map(line=>{
    const trimmed = line.trim();
    // A backtick fence cannot have another backtick in its info string.
    const marker = /^(`{3,}(?=[^`]*$)|~{3,})/.exec(trimmed)?.[0];
    if (fence) {
      if (marker?.startsWith(fence) && marker === trimmed) fence = '';
      return false;
    }
    if (marker) fence = marker;
    return !marker;
  });
}

function formatTables(text:string,limit:number) {
  if (!text.includes('|')) return text;
  const lines = text.split('\n');
  const prose = proseLines(lines);
  const rows = lines.map((line,i)=>parseRow(prose[i] ? line.trim() : ''));

  function startsTable(i:number,adjacent=false) {
    const width = rows[i].cells.length;
    // Inside a table, short runs of dashes can be placeholder values.
    const alignment = adjacent ? /^:?-{3,}:?$/ : /^:?-+:?$/;
    return width >= 2 && rows[i+1]?.cells.length === width && rows[i+1].cells.every(cell=>alignment.test(cell)) &&
      rows[i+2]?.cells.length === width;
  }

  function tableEnd(start:number) {
    const first = rows[start+2]; // Header and alignment can each use different pipes and spacing.
    const framed = first.leading && first.trailing;
    let end = start+3;
    for (let i=end; rows[i]?.cells.length === first.cells.length && !startsTable(i,true); i++) {
      // A later matching row confirms intervening rows. Leave a trailing
      // change of style alone, since it may be prose with ordinary pipes.
      const row = rows[i];
      const matches = !framed && row.padding === first.padding;
      if (row.leading || row.trailing || row.cells.includes('') || matches) end = i+1;
    }
    return end;
  }

  // A single character per divider and no alignment row always fit the
  // original part. Stop expanding repeated labels as soon as they overflow.
  const compact:string[] = [];
  const formatted:string[] = [];
  let size = 0;
  function append(line:string,short=line) {
    compact.push(short);
    size += line.length + (formatted.length ? 1 : 0);
    if (size <= limit) formatted.push(line);
  }
  for (let i=0; i<lines.length;) {
    if (!startsTable(i)) {
      append(lines[i++]);
      continue;
    }
    if (compact.at(-1)?.trim()) append('');
    const headers = rows[i].cells;
    const end = tableEnd(i);
    const pairs = headers.length === 2;
    if (pairs) append(headers.join(' — '),headers.join('·'));
    else compact.push(headers.join('·'));
    i += 2;
    let first = true;
    do {
      const row = rows[i++].cells;
      const short = row.join('·');
      if (pairs) append(row.join(' — '),short);
      else if (size <= limit) {
        const fields = row.map((value,j)=>headers[j]+': '+value);
        append((first ? '' : '\n')+fields.join('\n'),short);
      } else compact.push(short);
      first = false;
    } while (i < end);
    if (lines[i]?.trim()) append('');
  }
  return (size <= limit ? formatted : compact).join('\n');
}

export type Bold = {type:'bold';offset:number;length:number};

export function formatReply(source:string,limit:number) {
  const table = formatTables(source,limit);
  const entities:Bold[] = [];
  if (!table.includes('**')) return {text:table,entities};

  // Match literal code and URLs first. Only paired, single-line ** spans
  // produce entities. Telegram uses UTF-16 offsets, as does JS String.length.
  const inline = /(`+).*?\1|https?:\/\/\S+|(?<![\\*])\*\*(?!\s)([^*`\n]+?)(?<![\\\s])\*\*(?!\*)/gi;
  const lines = table.split('\n');
  const prose = proseLines(lines);
  let text = '';
  for (const [i,line] of lines.entries()) {
    if (i) text += '\n';
    let start = 0;
    if (prose[i]) for (const match of line.matchAll(inline)) {
      const label = match[2];
      if (!label) continue;
      text += line.slice(start,match.index);
      entities.push({type:'bold',offset:text.length,length:label.length});
      text += label;
      start = match.index + match[0].length;
    }
    text += line.slice(start);
  }
  return {text,entities};
}
